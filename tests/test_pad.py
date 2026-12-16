"""The controller panel: what the page is told, live and in a replay."""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from geometry_msgs.msg import Twist
from sensor_msgs.msg import Joy
from std_msgs.msg import Bool, String

from flow.live import LivePool
from flow.replay import Run
from runs import every, make_run
from test_live import DOMAIN, wait_for

ROBOT = Path.home() / 'robofleet_ws/src/bring_up/bring_up'
PAD_JS = Path(__file__).resolve().parent.parent / 'web/pad.js'
FAKE = """
import rclpy
from rclpy.node import Node
from sensor_msgs.msg import Joy
from std_msgs.msg import Bool
rclpy.init(); n = Node('fake_pad')
j = n.create_publisher(Joy, 'joy', 10); e = n.create_publisher(Bool, 'e_stop', 10)
n.create_timer(0.05, lambda: (j.publish(Joy(axes=[0.5], buttons=[0, 1])), e.publish(Bool(data=True))))
rclpy.spin(n)
"""


def joy(*pressed):
    return Joy(axes=[0.0] * 8, buttons=[int(i in pressed) for i in range(14)])


def drive(x, turn=0.0):
    m = Twist()
    m.linear.x, m.angular.z = x, turn
    return m


def test_live_pad_shows_presses_and_goes_blank_when_the_signal_stops():
    env = {**os.environ, 'ROS_DOMAIN_ID': str(DOMAIN), 'ROS_LOCALHOST_ONLY': '1'}
    node = subprocess.Popen([sys.executable, '-c', FAKE], env=env)
    pool = LivePool(linger=0)
    pool.acquire(DOMAIN)
    try:
        pad = wait_for(lambda: (pool.pad(DOMAIN) or {}).get('joy') and pool.pad(DOMAIN))
        assert pad['joy'] == {'axes': [0.5], 'buttons': [0, 1]}
        assert pad['stopped'] is True
        assert pad['asked'] is None
        node.kill()
        wait_for(lambda: pool.pad(DOMAIN)['stopped'] is None and pool.pad(DOMAIN)['joy'] is None, 5)
    finally:
        node.kill()
        node.wait()
        pool.release(DOMAIN)


def test_pad_is_unknown_when_the_listener_is_silent():
    pool = LivePool()
    assert pool.pad(5) is None
    pool.entries[5] = {'pad': {'stopped': False}, 'pad_at': -100.0}
    assert pool.pad(5) is None


def test_replay_shows_the_pad_at_that_moment(tmp_path):
    run = Run(make_run(
        tmp_path / 'r', every(0.05, 0, 10, '/joy', lambda t: joy(5) if t < 5 else joy(1))
        + every(0.05, 0, 10, '/e_stop', lambda t: Bool(data=t >= 5))
        + every(0.05, 0, 4, '/cmd_vel_joy', lambda t: drive(0.5, 0.25))
        + every(1, 0, 20, '/other', lambda t: String())))
    pad = run.pad(3)
    assert pad['joy']['buttons'][5] == 1 and pad['stopped'] is False
    assert pad['asked'] == [0.5, 0.25]
    assert run.pad(6)['stopped'] is True and run.pad(6)['asked'] is None
    assert all(run.pad(15)[k] is None for k in ('joy', 'stopped', 'asked', 'sent', 'distance'))


@pytest.mark.skipif(not ROBOT.is_dir(), reason='needs the robot workspace')
def test_buttons_on_the_page_match_the_robot_code():
    teleop, e_stop = (ROBOT / 'ps4_teleop.py').read_text(), (ROBOT / 'e_stop.py').read_text()
    page = PAD_JS.read_text()

    def page_index(name):
        return int(re.search(rf'\b{name}: (\d+)', page)[1])

    for name, code in {'r1': 'BTN_R1', 'r2': 'AXIS_R2', 'l2': 'AXIS_L2', 'steer': 'AXIS_STEER',
                       'dpadY': 'AXIS_DPAD_Y', 'dpadX': 'AXIS_DPAD_X'}.items():
        assert page_index(name) == int(re.search(rf'{code}\s*= (\d+)', teleop)[1]), name
    for name, code in {'cross': 'stop_button', 'options': 'reset_button'}.items():
        assert page_index(name) == int(re.search(rf"'{code}', (\d+)", e_stop)[1]), name


def test_every_press_is_kept_even_when_shorter_than_a_screen_update():
    from flow.live import Presses
    p, idle = Presses(), [0.0] * 8
    p.update(idle, [0] * 14)
    p.update(idle, [int(i == 1) for i in range(14)])
    p.update(idle, [0] * 14)
    p.update([0.0] * 7 + [1.0], [0] * 14)
    p.update([0.0] * 7 + [1.0], [0] * 14)  # still held: not a second press
    assert p.recent == [[1, 1], [2, 'up']]


def test_buttons_already_held_at_the_start_are_not_new_presses():
    from flow.live import Presses
    p = Presses()
    p.update([0.0] * 8, [1] * 14)
    assert p.recent == []


def log(node, text, level=20):
    from rcl_interfaces.msg import Log
    return Log(level=level, name=node, msg=text)


def test_speed_setting_is_read_from_the_teleop_log():
    from flow.live import RobotLog
    r = RobotLog()
    assert r.setting == [None, None]
    r.add(log('ps4_teleop', 'Teleop ready  |  linear=0.50 m/s  angular=0.50 rad/s  publishing to x'))
    assert r.setting == [0.5, 0.5]
    r.add(log('ps4_teleop', 'Linear  speed -> 1.00 m/s'))
    r.add(log('ps4_teleop', 'Angular speed -> 1.50 rad/s'))
    assert r.setting == [1.0, 1.5]


def test_speed_setting_is_learned_from_driving():
    from flow.live import RobotLog
    r = RobotLog()
    r.drove([-1.0, 0.0], [0.0] * 8)
    assert r.setting == [1.0, None]
    r.drove([0.0, 0.75], [0.0, 0.0, 0.5, 1.0, 1.0, 0.0, 0.0, 0.0])
    assert r.setting == [1.0, 1.5]


def test_a_lost_motor_is_a_fault_until_cleared():
    from flow.live import RobotLog
    r = RobotLog()
    r.add(log('diff_drive_controller', 'FL ODrive lost: idling the others', 40))
    assert r.fault == 'FL motor controller lost'
    r.add(log('diff_drive_controller', 'E-stop: motors idled', 30))
    assert r.fault
    r.add(log('diff_drive_controller', 'Lost-ODrive fault cleared: press Options to arm'))
    assert r.fault is None


def test_warnings_are_kept_newest_first_and_repeats_counted():
    from flow.live import RobotLog
    r = RobotLog()
    for _ in range(3):
        r.add(log('sensor', 'Arduino init failed', 30), '10:00:00')
    r.add(log('chatty', 'all fine'), '10:00:01')
    r.add(log('e_stop', 'E-STOP ENGAGED', 30), '10:00:02')  # the badge already says so
    r.add(log('lidar', 'no scan', 40), '10:00:03')
    assert [(w['node'], w['count'], w['time']) for w in r.warnings] == [
        ('lidar', 1, '10:00:03'), ('sensor', 3, '10:00:00')]


def test_pad_has_sensors_distance_and_speeds(tmp_path):
    from sensor_msgs.msg import NavSatFix, Range
    run = Run(make_run(
        tmp_path / 'r', every(0.1, 0, 10, '/range/left_ultrasonic', lambda t: Range(range=0.4))
        + every(0.1, 0, 10, '/range/center_ultrasonic', lambda t: Range(range=float('inf')))
        + every(0.1, 0, 10, '/cmd_vel_mux', lambda t: drive(0.5))
        + every(0.1, 0, 10, '/cmd_vel', lambda t: drive(0.5))
        + every(0.5, 0, 10, '/gps/robot/fix', lambda t: NavSatFix(latitude=43.0, longitude=-78.8))
        + every(0.5, 0, 10, '/gps/beacon/fix', lambda t: NavSatFix(
            latitude=43.0 + 5 / 111195.0, longitude=-78.8))
        + [(1, '/rosout', log('ps4_teleop', 'Linear  speed -> 1.00 m/s'))]))
    pad = run.pad(5)
    assert pad['range'] == {'left': 0.4, 'center': 'clear', 'right': None}
    assert pad['distance'] == pytest.approx(5.0, abs=0.05)
    assert pad['chosen'] == [0.5, 0.0] and pad['nav'] == [0.5, 0.0]
    assert pad['setting'] == [1.0, None]
    assert run.pad(0.5)['setting'] == [None, None]


def test_chart_shows_no_motor_speed_while_the_e_stop_is_on(tmp_path):
    run = Run(make_run(tmp_path / 'r', every(0.1, 0.01, 10, '/cmd_vel_safe', lambda t: drive(0.5))
                       + every(0.05, 0, 10, '/e_stop', lambda t: Bool(data=t < 5))))
    sent = run.series()['speed']['Sent to motors']
    assert {v for t, v in sent if t < 4.9} == {0.0} and {v for t, v in sent if t > 5.1} == {0.5}
