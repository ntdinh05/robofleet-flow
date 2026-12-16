"""Runs against real ROS nodes on a private domain, never the robot's (0)."""
import os
import subprocess
import sys
import time

import pytest

from flow.live import LivePool

DOMAIN = 97
TALKER = """
import rclpy
from rclpy.node import Node
from std_msgs.msg import String
from std_srvs.srv import SetBool
rclpy.init(); n = Node('live_talker'); p = n.create_publisher(String, 'chat', 10)
n.create_subscription(String, 'ask', lambda m: None, 10)
n.create_service(SetBool, 'switch', lambda q, r: r)
n.create_timer(0.1, lambda: p.publish(String(data='hello')))
rclpy.spin(n)
"""


@pytest.fixture
def talker():
    env = {**os.environ, 'ROS_DOMAIN_ID': str(DOMAIN), 'ROS_LOCALHOST_ONLY': '1'}
    p = subprocess.Popen([sys.executable, '-c', TALKER], env=env)
    yield p
    p.kill()
    p.wait()


def wait_for(check, seconds=25):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(0.2)
    raise AssertionError('timed out')


def test_live_pool_reports_nodes_rates_and_values_then_stops(talker):
    pool = LivePool(linger=0)
    pool.acquire(DOMAIN)
    try:
        def ready():
            snap = pool.snapshot(DOMAIN)
            chat = (snap or {}).get('topics', {}).get('/chat')
            return snap if chat and chat['hz'] > 5 else None
        snap = wait_for(ready)
        assert 7 < snap['topics']['/chat']['hz'] < 13
        assert 'hello' in snap['topics']['/chat']['value']
        kinds = {(e['kind'], e['topic']) for e in snap['nodes']['/live_talker']}
        assert kinds == {('pub', '/chat'), ('sub', '/ask'), ('srv', '/switch')}
        assert list(snap['nodes']) == ['/live_talker']  # our own listener stays hidden
        process = pool.process(DOMAIN)
    finally:
        pool.release(DOMAIN)
    wait_for(lambda: process.poll() is not None, 10)


def test_listener_creates_no_publishers_on_robot_topics(talker):
    pool = LivePool(linger=0)
    pool.acquire(DOMAIN)
    try:
        wait_for(lambda: (pool.snapshot(DOMAIN) or {}).get('topics', {}).get('/chat'))
        assert pool.snapshot(DOMAIN)['own_publishers'] == ['/parameter_events']
    finally:
        pool.release(DOMAIN)
