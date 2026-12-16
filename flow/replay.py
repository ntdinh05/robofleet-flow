"""Read a recorded run: what was happening at a moment, what went wrong, and chart data.

Reads the bag's SQLite file directly. That works while it is still being
written and after a power cut, and allows jumping to any moment.
"""
import bisect
import json
import math
import re
import sqlite3
import statistics
import struct
import threading
import time
from array import array
from pathlib import Path

from flow.geo import metres, valid
from flow.live import HIDDEN_TOPICS, MAX_PREVIEW_BYTES, RobotLog, pad_state

WINDOW = 5.0        # seconds to average rates over, like the live view
MAX_POINTS = 1500   # per chart line
BEACON, ROBOT = '/gps/beacon/fix', '/gps/robot/fix'
ASKED, SENT = '/cmd_vel_mux', '/cmd_vel_safe'
# These come and go in normal use, so their silence says nothing.
IRREGULAR = re.compile(r'cmd_vel|goal|plan|path|status|command|_action|rosout|tf_static|/map')

# (node log line, what to show, level). None hides a line another event already covers.
WARN, BAD, INFO = 'warn', 'bad', 'info'
KNOWN_LINES = [(re.compile(pattern), text, level) for pattern, text, level in [
    (r'^E-?stop', None, INFO), (r'^E-STOP', None, INFO),
    (r'^Mission manager ready in (\w+) mode', r'Started in \1 mode', INFO),
    (r'^Mode: (\w+) -> (\w+)', r'Mode changed: \1 → \2', INFO),
    (r'^Starting follow goal', 'Started driving to the beacon', INFO),
    (r'^Starting home goal', 'Started driving home', INFO),
    (r'^Stopping goal \(follow target stale\)', 'Goal cancelled: no fresh beacon position', WARN),
    (r'^Stopping goal \((.*)\)', r'Goal cancelled: \1', WARN),
    (r'^Goal ended with status 6', 'Navigation gave up on the goal and will retry', WARN),
    (r'^Nav2 rejected the goal', 'Navigation refused the goal', BAD),
    (r'^No /cmd_vel for', 'Motors stopped: speed commands stopped arriving', WARN),
    (r'^(\w+) ODrive lost', r'Motor controller lost: \1', BAD),
    (r'^No recent reading from (.*): blocking forward motion',
     r'Obstacle brake on: no reading from \1', WARN),
]]


class Run:

    def __init__(self, folder):
        self.folder = Path(folder)
        self.meta = json.loads((self.folder / 'meta.json').read_text())
        self.start = self.meta['start']
        self.lock = threading.RLock()
        self.db, self.last_id = None, 0
        self.topics = {}   # name -> {type, ts (ns), ids, sizes (running total)}
        self.by_id, self.messages, self.log_lines = {}, {}, []
        self.refresh()

    # ------------------------------------------------------------ reading

    def refresh(self):
        """Pick up anything recorded since the last look."""
        with self.lock:
            self.graph = []
            for line in (self.folder / 'graph.jsonl').read_text().splitlines():
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue  # last line cut short by a power loss
                self.graph.append((max(0.0, entry['t'] - self.start), entry['nodes']))
            files = sorted((self.folder / 'bag').glob('*.db3'))
            if self.db is None and files:
                self.db = sqlite3.connect(f'file:{files[0]}?mode=ro', uri=True,
                                          check_same_thread=False)
            if self.db is None:
                return
            try:
                for id_, name, type_ in self.db.execute('SELECT id, name, type FROM topics'):
                    if id_ not in self.by_id:
                        self.by_id[id_] = self.topics[name] = {
                            'type': type_, 'ts': array('q'), 'ids': array('q'),
                            'sizes': array('q', [0])}
                for id_, topic, stamp, size in self.db.execute(
                        'SELECT id, topic_id, timestamp, length(data) FROM messages '
                        'WHERE id > ? ORDER BY id', (self.last_id,)):
                    entry = self.by_id[topic]
                    entry['ts'].append(stamp)
                    entry['ids'].append(id_)
                    entry['sizes'].append(entry['sizes'][-1] + size)
                    self.last_id = id_
            except sqlite3.OperationalError:
                pass  # the recorder has only just created the file

    def duration(self):
        last = max((t['ts'][-1] for t in self.topics.values() if t['ts']), default=None)
        return max(0.0, last / 1e9 - self.start) if last else 0.0

    def times(self, topic):
        """Seconds since the start of every message on a topic."""
        entry = self.topics.get(topic)
        return [t / 1e9 - self.start for t in entry['ts']] if entry else []

    def raw(self, topic, picks=None):
        """[(seconds, bytes)] of a topic, all of it or only the picked positions."""
        entry = self.topics.get(topic)
        if not entry or not entry['ids']:
            return []
        picks = range(len(entry['ids'])) if picks is None else picks
        rows = []
        for i in range(0, len(picks), 500):
            ids = [entry['ids'][k] for k in picks[i:i + 500]]
            marks = ','.join('?' * len(ids))
            found = dict(self.db.execute(
                f'SELECT id, data FROM messages WHERE id IN ({marks})', ids))
            rows += [(entry['ts'][k] / 1e9 - self.start, found[entry['ids'][k]])
                     for k in picks[i:i + 500]]
        return rows

    def decode(self, topic, data):
        from rclpy.serialization import deserialize_message
        from rosidl_runtime_py.utilities import get_message
        type_ = self.topics[topic]['type']
        if type_ not in self.messages:
            self.messages[type_] = get_message(type_)
        return deserialize_message(data, self.messages[type_])

    def decoded(self, topic, picks=None):
        return [(t, self.decode(topic, data)) for t, data in self.raw(topic, picks)]

    def thin(self, topic):
        count = len(self.topics[topic]['ids']) if topic in self.topics else 0
        step = max(1, math.ceil(count / MAX_POINTS))
        return range(0, count, step)

    # ------------------------------------------------------------ one moment

    def nodes_at(self, t):
        i = bisect.bisect_right([g[0] for g in self.graph], t)
        return self.graph[max(0, i - 1)][1] if self.graph else {}

    def snapshot(self, t):
        """The same shape as a live snapshot, for t seconds into the run."""
        from rosidl_runtime_py import message_to_yaml
        with self.lock:
            now, result = int((self.start + t) * 1e9), {}
            span = min(WINDOW, max(t, 1.0))
            for name, entry in self.topics.items():
                if name in HIDDEN_TOPICS or (
                        '/_action/' in name and not name.endswith('/feedback')):
                    continue
                i = bisect.bisect_right(entry['ts'], now)
                j = bisect.bisect_right(entry['ts'], now - int(span * 1e9))
                stats = {'hz': round((i - j) / span, 1), 'age': None, 'value': None,
                         'bps': round((entry['sizes'][i] - entry['sizes'][j]) / span)}
                if i:
                    stats['age'] = round((now - entry['ts'][i - 1]) / 1e9, 1)
                    size = entry['sizes'][i] - entry['sizes'][i - 1]
                    stats['value'] = f'({size} bytes, not shown)'
                    if size <= MAX_PREVIEW_BYTES:
                        try:
                            [(_, data)] = self.raw(name, [i - 1])
                            stats['value'] = message_to_yaml(
                                self.decode(name, data), truncate_length=6)[:1500]
                        except (AttributeError, ModuleNotFoundError, ValueError):
                            stats['value'] = '(message type not installed here)'
                result[name.replace('/_action/feedback', '')] = stats
            return {'nodes': self.nodes_at(t), 'topics': result}

    def pad(self, t):
        """The controller and e-stop at t, in the same shape as live."""
        def latest(topic):
            entry = self.topics.get(topic)
            i = bisect.bisect_right(entry['ts'], int((self.start + t) * 1e9)) if entry else 0
            if not i:
                return None
            [(at, message)] = self.decoded(topic, [i - 1])
            return t - at, message

        with self.lock:
            log, count = RobotLog(), len(self.topics.get('/rosout', {'ids': ()})['ids'])
            if len(self.log_lines) != count:
                self.log_lines = self.decoded('/rosout')
            for at, line in self.log_lines:
                if at <= t:
                    log.add(line, time.strftime('%H:%M:%S', time.localtime(self.start + at)))
            return {**pad_state(latest), **log.state()}

    # ------------------------------------------------------------ events

    def events(self):
        """What a person would want to know happened, in order."""
        with self.lock:
            found = [*self._node_events(), *self._stop_events(), *self._fix_events(),
                     *self._silence_events(), *self._brake_events(), *self._log_events()]
        for e in found:
            e.pop('until', None)
            e['t'] = round(max(0.0, e['t']), 2)
        return sorted(found, key=lambda e: e['t'])

    def _node_events(self):
        for (_, before), (t, after) in zip(self.graph, self.graph[1:]):
            yield from (event(t, f'Node started: {n}', INFO) for n in after if n not in before)
            yield from (event(t, f'Node stopped: {n}', WARN) for n in before if n not in after)

    def _stop_events(self):
        previous = None
        for t, data in self.raw('/e_stop'):
            stopped = data[4] != 0  # std_msgs/Bool after the 4-byte CDR header
            if stopped != previous:
                yield event(t, 'E-stop engaged' if stopped else 'E-stop released',
                            WARN if stopped else INFO)
            previous = stopped

    def _fix_events(self):
        for topic, name in ((BEACON, 'Beacon'), (ROBOT, 'Robot')):
            had = True
            for t, fix in self.decoded(topic):
                has = fix.status.status >= 0
                if has != had:
                    yield event(t, f'{name} has a GPS fix again' if has
                                else f'{name} has no GPS fix', INFO if has else WARN)
                had = has

    def _silence_events(self):
        end = self.duration()
        for topic in self.topics:
            times = self.times(topic)
            if len(times) < 20 or (topic != BEACON and IRREGULAR.search(topic)):
                continue
            usual = statistics.median(b - a for a, b in zip(times, times[1:]))
            if usual >= 1.0:
                continue
            limit = max(2.0, 10 * usual)
            lost, back = ((f'{topic} went silent', f'{topic} is back') if topic != BEACON
                          else ('Beacon signal lost', 'Beacon signal is back'))
            for a, b in zip(times, [*times[1:], None]):
                if (end if b is None else b) - a <= limit or self._sender_left(topic, a, limit):
                    continue
                yield event(a + usual, lost, WARN)
                if b is not None:
                    yield event(b, back, INFO)

    def _sender_left(self, topic, t, limit):
        """Whether the node sending a topic stopped then; that is its own event."""
        for (_, before), (at, after) in zip(self.graph, self.graph[1:]):
            if t - 3 <= at <= t + limit + 3 and any(
                    n not in after and any(e['kind'] == 'pub' and e['topic'] == topic for e in eps)
                    for n, eps in before.items()):
                return True
        return False

    def _brake_events(self):
        asked = self.raw(ASKED)
        times, since, shown = [t for t, _ in asked], None, False
        for t, data in self.raw(SENT):
            i = bisect.bisect_right(times, t) - 1
            blocked = (i >= 0 and t - times[i] < 0.5 and forward(asked[i][1]) > 0.02
                       and abs(forward(data)) < 0.001)
            if blocked:
                since = t if since is None else since
                if not shown and t - since >= 0.3:
                    shown = True
                    yield event(since, 'Obstacle brake is blocking forward motion', WARN)
            else:
                if shown:
                    yield event(t, 'Obstacle brake released', INFO)
                since, shown = None, False

    def _log_events(self):
        recent = {}
        for t, line in self.decoded('/rosout'):
            stamp = line.stamp.sec
            if stamp and stamp < self.start - 15:
                continue  # nodes resend old lines to anyone who starts listening
            known = next(((p.match(line.msg), text, level) for p, text, level in KNOWN_LINES
                          if p.match(line.msg)), None)
            if known:
                match, text, level = known
                if text is None:
                    continue
                text = match.expand(text)
            elif line.level >= 30:
                text = f'{line.name}: {line.msg.strip()[:300]}'
                level = BAD if line.level >= 40 else WARN
            else:
                continue
            key = re.sub(r'\d+', '#', text)
            last = recent.get(key)
            if last and t - last['until'] < 30 and level != INFO:
                last['count'] += 1
                last['until'] = t
                continue
            recent[key] = {**event(t, text, level), 'until': t}
            yield recent[key]

    # ------------------------------------------------------------ charts

    def series(self):
        """Lines for the charts, as [seconds, value] or [seconds, east, north] in metres."""
        with self.lock:
            fixes = {name: [(t, f.latitude, f.longitude)
                            for t, f in self.decoded(topic, self.thin(topic)) if valid(f)]
                     for name, topic in (('Robot', ROBOT), ('Beacon', BEACON))}
            origin = next((f[0][1:] for f in (fixes['Robot'], fixes['Beacon']) if f), None)
            tracks = {name: [[round(t, 2), *metres(*origin, lat, lon)] for t, lat, lon in points]
                      for name, points in fixes.items() if points}
            speed = {name: [[round(t, 2), round(forward(d), 3)]
                            for t, d in self.raw(topic, self.thin(topic))]
                     for name, topic in (('Asked for', ASKED), ('Sent to motors', SENT))
                     if topic in self.topics}
            # The motors ignore commands while the e-stop is on.
            stops = self.raw('/e_stop')
            times = [t for t, _ in stops]
            for point in speed.get('Sent to motors', []):
                i = bisect.bisect_right(times, point[0]) - 1
                if i >= 0 and stops[i][1][4]:
                    point[1] = 0.0
            distance = {
                'GPS': gaps(tracks.get('Beacon', []), tracks.get('Robot', [])),
                "Robot's own estimate": gaps(
                    [[t, m.pose.position.x, m.pose.position.y] for t, m in
                     self.decoded('/beacon/map_pose', self.thin('/beacon/map_pose'))],
                    [[t, m.pose.pose.position.x, m.pose.pose.position.y] for t, m in
                     self.decoded('/odometry/global', self.thin('/odometry/global'))])}
            return {'distance': {k: v for k, v in distance.items() if v}, 'speed': speed,
                    'tracks': tracks}


def event(t, text, level):
    return {'t': t, 'text': text, 'level': level, 'count': 1}


def forward(data):
    """linear.x of a serialized Twist, without decoding the whole message."""
    return struct.unpack_from('<d' if data[1] else '>d', data, 4)[0]


def gaps(targets, robots):
    """Distance from each target position to the robot's latest position, if recent."""
    times, result = [r[0] for r in robots], []
    for t, x, y in targets:
        i = bisect.bisect_right(times, t) - 1
        if i >= 0 and t - times[i] < 3:
            result.append([round(t, 2), round(math.hypot(x - robots[i][1], y - robots[i][2]), 2)])
    return result


def list_runs(folder):
    """Every run in the folder, newest first, without opening the recordings."""
    runs = []
    for meta in Path(folder).glob('*/meta.json'):
        try:
            info = json.loads(meta.read_text())
        except (OSError, ValueError):
            continue
        size = sum(f.stat().st_size for f in meta.parent.glob('bag/*'))
        runs.append({'id': meta.parent.name, 'bytes': size, **info})
    return sorted(runs, key=lambda r: r['id'], reverse=True)
