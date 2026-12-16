"""Records real ROS nodes on a private domain, never the robot's (0)."""
import os
import signal
import subprocess
import sys
import time

import pytest

from flow.record import Recorder
from flow.replay import Run, list_runs

DOMAIN = 94
NODE = """
import sys, rclpy
from rclpy.node import Node
from std_msgs.msg import String
rclpy.init(); n = Node(sys.argv[1]); p = n.create_publisher(String, sys.argv[1] + '/out', 10)
n.create_timer(0.1, lambda: p.publish(String(data='hello')))
rclpy.spin(n)
"""


def wait_for(check, seconds=25):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(0.1)
    raise AssertionError('timed out')


@pytest.fixture
def node():
    started = []

    def start(name):
        env = {**os.environ, 'ROS_DOMAIN_ID': str(DOMAIN), 'ROS_LOCALHOST_ONLY': '1'}
        started.append(subprocess.Popen([sys.executable, '-c', NODE, name], env=env))
        return started[-1]
    yield start
    for p in started:
        p.kill()
        p.wait()


@pytest.fixture
def recorder(tmp_path):
    made = []

    def make(**kw):
        made.append(Recorder(tmp_path / 'runs', DOMAIN, **kw))
        return made[-1]
    yield make
    for r in made:
        r.close()


def recording(r):
    return lambda: r.status()['recording']


def test_button_records_and_stops(recorder, node, tmp_path):
    node('talker')
    r = recorder(auto=False)
    wait_for(lambda: r.status()['ready'])
    assert not r.status()['recording']
    r.start()
    wait_for(recording(r))
    time.sleep(5)
    assert r.status()['bytes'] > 0 and r.status()['free'] > 0
    r.stop()
    wait_for(lambda: not r.status()['recording'])
    [info] = list_runs(tmp_path / 'runs')
    run = Run(tmp_path / 'runs' / info['id'])
    assert run.duration() > 2
    snap = run.snapshot(run.duration())
    assert 'hello' in snap['topics']['/talker/out']['value']
    assert list(snap['nodes']) == ['/talker']  # the recorder's own nodes stay out of it


def test_follow_mode_starts_and_ends_a_recording(recorder, node):
    r = recorder(auto=True, gone_after=2)
    wait_for(lambda: r.status()['ready'])
    time.sleep(2)
    assert not r.status()['recording']
    mission = node('mission_manager')
    wait_for(recording(r))
    assert r.status()['reason'] == 'follow'
    mission.kill()
    wait_for(lambda: not r.status()['recording'])


def test_stopping_by_hand_is_not_undone_by_automatic_recording(recorder, node):
    r = recorder(auto=True, gone_after=2)
    node('mission_manager')
    wait_for(recording(r))
    r.stop()
    wait_for(lambda: not r.status()['recording'])
    time.sleep(3)
    assert not r.status()['recording']


def test_low_disk_space_refuses_to_record_and_says_why(recorder, node):
    r = recorder(auto=False, min_free=10 ** 18)
    wait_for(lambda: r.status()['ready'])
    r.start()
    wait_for(lambda: 'space' in (r.status()['error'] or ''))
    assert not r.status()['recording']


def test_recording_ends_cleanly_if_the_viewer_is_killed(recorder, node, tmp_path):
    node('talker')
    r = recorder(auto=False)
    wait_for(lambda: r.status()['ready'])
    r.start()
    wait_for(recording(r))
    time.sleep(4)
    r.process.stdin.close()  # what the recorder sees when the server dies
    r.process.wait(15)
    [info] = list_runs(tmp_path / 'runs')
    assert (tmp_path / 'runs' / info['id'] / 'bag' / 'metadata.yaml').exists()
    left = subprocess.run(['pgrep', '-f', str(tmp_path)], capture_output=True, text=True).stdout
    assert left == ''


def test_interrupt_is_not_inherited_as_ignored(tmp_path):
    """Started from a background shell job, SIGINT arrives ignored; stopping must still work."""
    code = ("import signal, sys; sys.path.insert(0, '.'); from flow.record import bag_process;"
            "signal.signal(signal.SIGINT, signal.SIG_IGN);"
            "p = bag_process(['sleep', '30']); p.send_signal(signal.SIGINT); print(p.wait(5))")
    out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=20)
    assert out.stdout.strip() == str(-signal.SIGINT), out.stderr
