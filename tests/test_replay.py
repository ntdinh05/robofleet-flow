import math

import pytest
from geometry_msgs.msg import Twist
from rcl_interfaces.msg import Log
from sensor_msgs.msg import Joy, LaserScan, NavSatFix
from std_msgs.msg import Bool, String

from flow.replay import Run, list_runs
from runs import START, every, make_run


def twist(x):
    m = Twist()
    m.linear.x = x
    return m


def fix(north=0.0, east=0.0, status=0):
    m = NavSatFix(latitude=43.0 + north / 111195.0,
                  longitude=-78.8 + east / (111195.0 * math.cos(math.radians(43.0))))
    m.status.status = status
    return m


def log(node, text, level=20):
    return Log(level=level, name=node, msg=text)


def texts(run):
    return [e['text'] for e in run.events()]


def at(run, text):
    return next(e['t'] for e in run.events() if e['text'] == text)


def test_snapshot_matches_the_live_format(tmp_path):
    endpoints = [{'kind': 'pub', 'topic': '/chat', 'type': 'std_msgs/msg/String'}]
    run = Run(make_run(tmp_path / 'r', every(
        0.1, 0, 10, '/chat', lambda t: String(data=f'at {t:.1f}')), {'/talker': endpoints}))
    snap = run.snapshot(6.05)
    assert snap['nodes'] == {'/talker': endpoints}
    chat = snap['topics']['/chat']
    assert 9.5 <= chat['hz'] <= 10.5
    assert 'at 6.0' in chat['value']
    assert chat['age'] < 0.1 and chat['bps'] > 0


def test_snapshot_shows_a_stopped_topic_as_quiet_with_its_age(tmp_path):
    run = Run(make_run(tmp_path / 'r', every(0.1, 0, 5, '/chat', lambda t: String(data='x'))
                       + every(1, 0, 30, '/other', lambda t: String())))
    chat = run.snapshot(20)['topics']['/chat']
    assert chat['hz'] == 0 and 14.5 < chat['age'] < 15.5


def test_snapshot_before_the_first_message_has_no_value(tmp_path):
    run = Run(make_run(tmp_path / 'r', [(5, '/late', String(data='x')), (9, '/late', String())]))
    assert run.snapshot(1)['topics']['/late'] == {'hz': 0.0, 'bps': 0, 'age': None, 'value': None}


def test_nodes_follow_the_recorded_graph_and_make_events(tmp_path):
    run = Run(make_run(tmp_path / 'r', [(0, '/a', String()), (20, '/a', String())], graph=[
        {'t': START, 'nodes': {'/one': []}}, {'t': START + 5, 'nodes': {'/one': [], '/two': []}},
        {'t': START + 9, 'nodes': {'/two': []}}]))
    assert list(run.snapshot(6)['nodes']) == ['/one', '/two']
    assert list(run.snapshot(10)['nodes']) == ['/two']
    assert at(run, 'Node started: /two') == 5
    assert at(run, 'Node stopped: /one') == 9


def test_e_stop_events_only_on_change(tmp_path):
    run = Run(make_run(tmp_path / 'r', every(0.05, 0, 10, '/e_stop',
                                             lambda t: Bool(data=not 3 <= t < 7))))
    assert [(e['text'], round(e['t'])) for e in run.events()] == [
        ('E-stop engaged', 0), ('E-stop released', 3), ('E-stop engaged', 7)]


def test_lost_beacon_is_named_in_plain_words(tmp_path):
    other = every(0.5, 0, 30, '/joy', lambda t: Joy())
    run = Run(make_run(tmp_path / 'r', other + every(0.2, 0, 10, '/gps/beacon/fix', lambda t: fix())
                       + every(0.2, 20, 30, '/gps/beacon/fix', lambda t: fix())))
    # Stamped when it stopped, so it comes before whatever it caused.
    assert at(run, 'Beacon signal lost') == pytest.approx(10, abs=0.1)
    assert round(at(run, 'Beacon signal is back')) == 20


def test_beacon_without_a_gps_fix(tmp_path):
    run = Run(make_run(tmp_path / 'r', every(
        0.2, 0, 10, '/gps/beacon/fix', lambda t: fix(status=-1 if t >= 5 else 0))))
    assert round(at(run, 'Beacon has no GPS fix')) == 5


def test_a_steady_sensor_going_silent_is_an_event(tmp_path):
    run = Run(make_run(tmp_path / 'r', every(0.1, 0, 10, '/scan', lambda t: LaserScan())
                       + every(0.5, 0, 30, '/joy', lambda t: Joy())))
    assert at(run, '/scan went silent') == pytest.approx(10, abs=0.1)


def test_command_topics_pausing_is_normal(tmp_path):
    run = Run(make_run(tmp_path / 'r', every(0.1, 0, 10, '/cmd_vel', lambda t: twist(0.5))
                       + every(0.5, 0, 30, '/joy', lambda t: Joy())))
    assert texts(run) == []


def test_obstacle_brake(tmp_path):
    run = Run(make_run(
        tmp_path / 'r', every(0.1, 0, 10, '/cmd_vel_mux', lambda t: twist(0.5))
        + every(0.1, 0.01, 10, '/cmd_vel_safe', lambda t: twist(0.0 if 4 <= t < 6 else 0.5))))
    assert round(at(run, 'Obstacle brake is blocking forward motion')) == 4
    assert round(at(run, 'Obstacle brake released')) == 6


def test_known_log_lines_are_translated_and_repeats_collapse(tmp_path):
    run = Run(make_run(tmp_path / 'r', [
        (1, '/rosout', log('mission_manager', 'Mode: idle -> follow')),
        (2, '/rosout', log('mission_manager', 'Starting follow goal')),
        (3, '/rosout', log('mission_manager', 'Stopping goal (follow target stale)', 30)),
        (4, '/rosout', log('some_node', 'chatty info')),
        *[(5 + i * 5, '/rosout', log('some_node', 'battery low', 30)) for i in range(4)],
        (21, '/rosout', log('some_node', 'it broke', 40))]))
    assert texts(run) == [
        'Mode changed: idle → follow', 'Started driving to the beacon',
        'Goal cancelled: no fresh beacon position', 'some_node: battery low', 'some_node: it broke']
    events = run.events()
    assert events[3]['count'] == 4
    assert [e['level'] for e in events[2:]] == ['warn', 'warn', 'bad']


def test_e_stop_log_lines_do_not_repeat_the_topic_event(tmp_path):
    run = Run(make_run(tmp_path / 'r', [
        (1, '/rosout', log('e_stop', 'E-STOP ENGAGED', 30)), (1, '/e_stop', Bool(data=True))]))
    assert texts(run) == ['E-stop engaged']


def test_series_for_charts(tmp_path):
    run = Run(make_run(
        tmp_path / 'r', every(0.2, 0, 10, '/gps/robot/fix', lambda t: fix(0, 0))
        + every(0.2, 0, 10, '/gps/beacon/fix', lambda t: fix(north=3, east=4))
        + every(0.1, 0, 10, '/cmd_vel_mux', lambda t: twist(0.5))
        + every(0.1, 0, 10, '/cmd_vel_safe', lambda t: twist(0.2))))
    series = run.series()
    assert series['distance']['GPS'][-1][1] == pytest.approx(5.0, abs=0.05)
    assert series['speed']['Asked for'][10][1] == 0.5
    assert series['speed']['Sent to motors'][10][1] == 0.2
    t, east, north = series['tracks']['Beacon'][-1]
    assert (east, north) == (pytest.approx(4, abs=0.05), pytest.approx(3, abs=0.05))


def test_invalid_fixes_are_left_out_of_the_track(tmp_path):
    run = Run(make_run(tmp_path / 'r', every(0.2, 0, 4, '/gps/robot/fix', lambda t: fix())
                       + every(0.2, 4, 8, '/gps/robot/fix', lambda t: NavSatFix(
                           latitude=0.0, longitude=0.0, status=fix(status=-1).status))))
    assert all(abs(p[1]) < 1 and abs(p[2]) < 1 for p in run.series()['tracks']['Robot'])


def test_long_series_are_thinned(tmp_path):
    run = Run(make_run(tmp_path / 'r', every(0.01, 0, 100, '/cmd_vel_safe', lambda t: twist(1.0))))
    assert len(run.series()['speed']['Sent to motors']) <= 1500


def test_new_messages_are_picked_up_while_recording(tmp_path):
    folder = make_run(tmp_path / 'r', [(1, '/chat', String(data='a')), (2, '/chat', String())])
    run = Run(folder)
    assert run.duration() == pytest.approx(2)
    import sqlite3
    db = sqlite3.connect(folder / 'bag' / 'bag_0.db3')
    db.execute('INSERT INTO messages(topic_id, timestamp, data) SELECT 1, ?, data FROM messages '
               'WHERE id = 1', (int((START + 8) * 1e9),))
    db.commit()
    run.refresh()
    assert run.duration() == pytest.approx(8)


def test_list_runs_newest_first_and_skips_junk(tmp_path):
    make_run(tmp_path / '20260101-100000', [(0, '/a', String()), (60, '/a', String())])
    make_run(tmp_path / '20260102-100000', [(0, '/a', String())])
    (tmp_path / 'junk').mkdir()
    runs = list_runs(tmp_path)
    assert [r['id'] for r in runs] == ['20260102-100000', '20260101-100000']
    assert runs[0]['commit'] == 'abc1234' and runs[0]['bytes'] > 0


def test_an_empty_recording_opens(tmp_path):
    run = Run(make_run(tmp_path / 'r', []))
    assert run.duration() == 0 and run.events() == [] and run.snapshot(0)['topics'] == {}
