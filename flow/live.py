"""Watch a running ROS graph without taking part in it.

The listener runs as a child process per ROS domain and prints one JSON
snapshot a second. It only subscribes, always best-effort, so it can't slow a
publisher down or send a command. It runs at low priority and only while a
browser is looking.
"""
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from flow.geo import metres, valid


class LivePool:
    """Starts one listener per domain on first use and stops it when nobody needs it."""

    def __init__(self, linger=10):
        self.linger = linger
        self.lock = threading.Lock()
        self.entries = {}

    def acquire(self, domain):
        with self.lock:
            entry = self.entries.get(domain)
            if entry is None or entry['process'].poll() is not None:
                users = entry['users'] if entry else 0
                entry = self.entries[domain] = self._start(domain)
                entry['users'] = users
            entry['users'] += 1

    def release(self, domain):
        with self.lock:
            self.entries[domain]['users'] -= 1
        if self.linger:
            timer = threading.Timer(self.linger, self._stop_if_unused, [domain])
            timer.daemon = True
            timer.start()
        else:
            self._stop_if_unused(domain)

    def snapshot(self, domain):
        """Latest snapshot, or None while starting or if the listener went quiet."""
        entry = self.entries.get(domain)
        if not entry or entry['snapshot'] is None or time.monotonic() - entry['at'] > 10:
            return None
        return entry['snapshot']

    def pad(self, domain):
        """Controller and e-stop right now, or None rather than anything out of date."""
        entry = self.entries.get(domain)
        if not entry or entry['pad'] is None or time.monotonic() - entry['pad_at'] > 2:
            return None
        return entry['pad']

    def process(self, domain):
        return self.entries[domain]['process']

    def _start(self, domain):
        # Same discovery setting as the robot's service and scripts/sim.sh.
        env = {'ROS_LOCALHOST_ONLY': '1', **os.environ, 'ROS_DOMAIN_ID': str(domain)}
        process = subprocess.Popen(
            [sys.executable, '-B', '-m', 'flow.live'], env=env, text=True,
            cwd=Path(__file__).resolve().parent.parent,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        entry = {'process': process, 'snapshot': None, 'at': 0.0, 'users': 0,
                 'pad': None, 'pad_at': 0.0}
        threading.Thread(target=self._read, args=(entry,), daemon=True).start()
        return entry

    @staticmethod
    def _read(entry):
        for line in entry['process'].stdout:
            if line.startswith('{"pad"'):
                entry['pad'], entry['pad_at'] = json.loads(line)['pad'], time.monotonic()
            elif line.startswith('{'):
                entry['snapshot'], entry['at'] = json.loads(line), time.monotonic()
        entry['process'].wait()

    def _stop_if_unused(self, domain):
        with self.lock:
            entry = self.entries.get(domain)
            if entry and entry['users'] <= 0:
                del self.entries[domain]
                entry['process'].stdin.close()  # the listener exits when its stdin closes


# ---------------------------------------------------------------- in the child process

PERIOD = 1.0
WINDOW = 5                 # snapshots to average rates over
MAX_PREVIEW_BYTES = 20000  # larger messages (maps) are counted but not decoded
HIDDEN_TOPICS = ('/rosout', '/parameter_events')
UNWATCHED_TYPES = ('sensor_msgs/msg/Image', 'sensor_msgs/msg/CompressedImage',
                   'sensor_msgs/msg/PointCloud2')
HIDDEN_NODES = ('_', 'transform_listener_impl', 'rosbag2_recorder')
STANDARD_SERVICES = ('rcl_interfaces/', 'lifecycle_msgs/', 'type_description_interfaces/')


PAD_PERIOD = 0.1
PAD_FRESH = 1.0  # seconds after which a controller or e-stop message no longer counts


def plain(x):
    return round(x, 2) if math.isfinite(x) else 0.0


def twist(m):
    return [plain(m.linear.x), plain(m.angular.z)]


def reach(m):
    """Distance in metres, or 'clear' when the sensor hears no echo."""
    if math.isnan(m.range):
        return None
    return 'clear' if math.isinf(m.range) else round(m.range, 2)


def position(m):
    return [m.latitude, m.longitude] if valid(m) else None


PAD_TOPICS = {
    '/joy': ('joy', lambda m: {'axes': [plain(a) for a in m.axes], 'buttons': list(m.buttons)}),
    '/e_stop': ('stopped', lambda m: m.data),
    '/cmd_vel_joy': ('asked', twist),    # from the controller
    '/cmd_vel': ('nav', twist),          # from navigation
    '/cmd_vel_mux': ('chosen', twist),   # whichever of them won
    '/cmd_vel_safe': ('sent', twist),    # after the obstacle brake
    '/range/left_ultrasonic': ('left', reach),
    '/range/center_ultrasonic': ('center', reach),
    '/range/right_ultrasonic': ('right', reach),
    '/gps/robot/fix': ('robot', position),
    '/gps/beacon/fix': ('beacon', position),
}


def pad_state(latest):
    """What the controller, sensors and motors are doing. Old values count as no value.

    latest(topic) gives (age in seconds, message) or None.
    """
    state = {}
    for topic, (key, read) in PAD_TOPICS.items():
        found = latest(topic)
        fresh = found and found[0] <= (3.0 if topic.startswith('/gps') else PAD_FRESH)
        state[key] = read(found[1]) if fresh else None
    state['range'] = {side: state.pop(side) for side in ('left', 'center', 'right')}
    robot, beacon = state.pop('robot'), state.pop('beacon')
    state['distance'] = (round(math.hypot(*metres(*robot, *beacon)), 1)
                         if robot and beacon else None)
    return state


class RobotLog:
    """What only the robot's log says: the speed setting, motor faults and warnings."""

    def __init__(self):
        self.setting, self.fault, self.warnings = [None, None], None, []

    def add(self, line, at=''):
        text = line.msg.strip()
        if line.name == 'ps4_teleop':
            for i, pattern in enumerate((r'[Ll]inear(?:=| +speed -> )([\d.]+)',
                                         r'[Aa]ngular(?:=| +speed -> )([\d.]+)')):
                found = re.search(pattern, text)
                if found:
                    self.setting = [*self.setting]
                    self.setting[i] = float(found[1])
        elif line.name == 'diff_drive_controller':
            lost = re.match(r'(\w+) ODrive lost|Not arming after a lost ODrive', text)
            if lost:
                self.fault = (f'{lost[1]} motor controller lost' if lost[1]
                              else self.fault or 'A motor controller was lost')
            elif 'fault cleared' in text or 'motors enabled' in text:
                self.fault = None
        # The e-stop has its own place on the page.
        if line.level >= 30 and not re.match(r'E-?stop', text, re.IGNORECASE):
            same = next((w for w in self.warnings
                         if (w['node'], w['text']) == (line.name, text[:160])), None)
            entry = {'node': line.name, 'text': text[:160], 'bad': line.level >= 40, 'time': at,
                     'count': same['count'] + 1 if same else 1}
            self.warnings = [entry, *(w for w in self.warnings if w is not same)][:5]

    def drove(self, asked, axes):
        """Work the setting out from a controller command, for when its log line was missed."""
        speed, turn = asked
        self.setting = [*self.setting]
        if abs(speed) > 0.01:
            self.setting[0] = abs(speed)
        if len(axes) > 2 and abs(axes[2]) > 0.3 and abs(turn) > 0.01:
            self.setting[1] = round(abs(turn / axes[2]) * 2) / 2  # it moves in steps of 0.5

    def state(self):
        return {'setting': self.setting, 'fault': self.fault, 'warnings': self.warnings}


class Presses:
    """Remembers the latest presses, so a quick tap between two updates still shows."""

    def __init__(self):
        self.count, self.held, self.recent = 0, None, []

    def update(self, axes, buttons):
        held = {i for i, b in enumerate(buttons) if b}
        x, y = axes[6:8] if len(axes) >= 8 else (0.0, 0.0)
        held |= {name for name, on in (('up', y > 0.5), ('down', y < -0.5),
                                       ('left', x > 0.5), ('right', x < -0.5)) if on}
        if self.held is not None:
            for key in sorted(held - self.held, key=str):
                self.count += 1
                self.recent = [*self.recent, [self.count, key]][-5:]
        self.held = held


def endpoints(node, name, namespace):
    """Everything one running node sends, receives, offers and calls."""
    from rclpy.action import (get_action_client_names_and_types_by_node,
                              get_action_server_names_and_types_by_node)
    found = []

    def add(kind, pairs):
        for topic, types in pairs:
            if '/_action/' in topic or topic in HIDDEN_TOPICS:
                continue
            if types[0].startswith(STANDARD_SERVICES):
                continue
            found.append({'kind': kind, 'topic': topic, 'type': types[0]})

    add('pub', node.get_publisher_names_and_types_by_node(name, namespace))
    add('sub', node.get_subscriber_names_and_types_by_node(name, namespace))
    add('srv', node.get_service_names_and_types_by_node(name, namespace))
    add('cli', node.get_client_names_and_types_by_node(name, namespace))
    add('act_srv', get_action_server_names_and_types_by_node(node, name, namespace))
    add('act_cli', get_action_client_names_and_types_by_node(node, name, namespace))
    return found


def running_nodes(node):
    """{full name: endpoints} for every node except viewers, recorders and TF helpers."""
    nodes = {}
    for name, namespace in node.get_node_names_and_namespaces():
        if name.startswith(HIDDEN_NODES):
            continue
        try:
            nodes[namespace.rstrip('/') + '/' + name] = endpoints(node, name, namespace)
        except Exception:  # the node left between the two calls
            continue
    return nodes


class Listener:

    def __init__(self):
        import rclpy
        self.node = rclpy.create_node(
            '_flow_viewer', enable_rosout=False, start_parameter_services=False)
        self.subs, self.counts, self.history = {}, {}, {}
        self.last, self.values = {}, {}
        self.pad, self.pad_at, self.presses = None, 0.0, Presses()
        self.log, self.decodes = RobotLog(), {}
        self.watch_log()
        self.node.create_timer(PERIOD, self.tick)
        self.node.create_timer(PAD_PERIOD, self.tick_pad)

    def watch_log(self):
        """The log keeps its last few seconds for late listeners, but only if asked reliably."""
        from rcl_interfaces.msg import Log
        from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
        self.node.create_subscription(
            Log, '/rosout', lambda line: self.log.add(line, time.strftime('%H:%M:%S')),
            QoSProfile(depth=100, reliability=ReliabilityPolicy.RELIABLE,
                       durability=DurabilityPolicy.TRANSIENT_LOCAL))

    def watch(self):
        from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
        from rosidl_runtime_py.utilities import get_message
        qos = QoSProfile(depth=10, reliability=ReliabilityPolicy.BEST_EFFORT,
                         durability=DurabilityPolicy.VOLATILE)
        present = {}
        for topic, types in self.node.get_topic_names_and_types(no_demangle=False):
            if topic in HIDDEN_TOPICS or types[0] in UNWATCHED_TYPES:
                continue
            if '/_action/' in topic and not topic.endswith('/feedback'):
                continue
            present[topic] = types[0]
        for topic, type_ in present.items():
            if topic in self.subs or not self.node.count_publishers(topic):
                continue
            self.subs[topic] = None
            try:
                message = get_message(type_)
            except (AttributeError, ModuleNotFoundError, ValueError):
                continue  # message package isn't installed here
            self.counts[topic] = [0, 0]
            self.subs[topic] = self.node.create_subscription(
                message, topic, lambda data, t=topic, m=message: self.received(t, m, data),
                qos, raw=True)
        for topic in [t for t in self.subs if t not in present]:
            if self.subs[topic] is not None:
                self.node.destroy_subscription(self.subs[topic])
            for table in (self.subs, self.counts, self.history, self.last, self.values):
                table.pop(topic, None)

    def received(self, topic, message, data):
        count = self.counts[topic]
        count[0] += 1
        count[1] += len(data)
        self.last[topic] = (time.monotonic(), message, data)
        if topic == '/joy':
            joy = self.decoded(topic, message, data)
            self.presses.update(joy.axes, joy.buttons)

    def decoded(self, topic, message, data):
        """Decode a message, reusing the last result while its content stays the same.

        Most repeat many times a second. The controller's only differ in their time stamp.
        """
        from rclpy.serialization import deserialize_message
        content = data[12:] if topic == '/joy' else data
        known = self.decodes.get(topic)
        if known is None or known[0] != content:
            known = self.decodes[topic] = (content, deserialize_message(data, message))
        return known[1]

    def stats(self):
        from rclpy.serialization import deserialize_message
        from rosidl_runtime_py import message_to_yaml
        now, result = time.monotonic(), {}
        for topic, (count, size) in self.counts.items():
            history = self.history.setdefault(topic, [])
            history.append((now, count, size))
            del history[:-WINDOW - 1]
            t0, c0, s0 = history[0]
            span = now - t0
            at, message, data = self.last.get(topic, (None, None, None))
            if data is not None and self.values.get(topic, (None,))[0] != at:
                text = f'({len(data)} bytes, not shown)'
                if len(data) <= MAX_PREVIEW_BYTES:
                    text = message_to_yaml(deserialize_message(data, message), truncate_length=6)
                self.values[topic] = (at, text[:1500])
            result[topic.replace('/_action/feedback', '')] = {
                'hz': round((count - c0) / span, 1) if span else 0.0,
                'bps': round((size - s0) / span) if span else 0,
                'age': round(now - at, 1) if at else None,
                'value': self.values[topic][1] if at else None}
        return result

    def tick_pad(self):
        """Report the controller as soon as it changes, and often enough to prove we're alive."""
        now = time.monotonic()

        def latest(topic):
            at, message, data = self.last.get(topic, (None, None, None))
            return (now - at, self.decoded(topic, message, data)) if at else None

        pad = pad_state(latest)
        if pad['joy'] and pad['asked']:
            self.log.drove(pad['asked'], pad['joy']['axes'])
        pad.update(self.log.state(), pressed=self.presses.recent)
        if pad != self.pad or now - self.pad_at > 0.5:
            self.pad, self.pad_at = pad, now
            print(json.dumps({'pad': pad}), flush=True)

    def tick(self):
        nodes = running_nodes(self.node)
        self.watch()
        own = self.node.get_publisher_names_and_types_by_node(
            self.node.get_name(), self.node.get_namespace())
        print(json.dumps({'nodes': nodes, 'topics': self.stats(),
                          'own_publishers': [t for t, _ in own]}, allow_nan=False), flush=True)


def main():
    import rclpy
    os.nice(10)
    rclpy.init()
    listener = Listener()

    def exit_with_parent():
        sys.stdin.read()
        os._exit(0)

    threading.Thread(target=exit_with_parent, daemon=True).start()
    rclpy.spin(listener.node)


if __name__ == '__main__':
    main()
