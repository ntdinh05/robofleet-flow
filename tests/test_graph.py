from flow import graph
from flow.source import Workspace

CATALOG = {'nodes': {
    'twist_mux/twist_mux': {'role': 'control', 'doc': 'Picks one.', 'endpoints': [
        {'kind': 'sub', 'param': r'topics\..*\.topic', 'type': 'geometry_msgs/msg/Twist'},
        {'kind': 'pub', 'topic': 'cmd_vel_out', 'type': 'geometry_msgs/msg/Twist'}]},
    'nav2_planner/planner_server': {'endpoints': [
        {'kind': 'sub', 'topic': 'map', 'type': 'nav_msgs/msg/OccupancyGrid',
         'hosted': 'global_costmap', 'unless': {'static_layer.enabled': False}}]},
    'demo/talker': {'role': 'sensor'},
}}


def node(pkg, exe, name, **kw):
    return {'package': pkg, 'executable': exe, 'name': name, 'params': {}, 'hosted': {},
            'remaps': [], 'args': [], 'launched_by': 'x', **kw}


def build(ws, nodes, catalog=CATALOG):
    return graph.build(Workspace(ws), {'nodes': nodes, 'error': None}, catalog)


def test_remapped_publisher_connects_to_subscriber(ws):
    g = build(ws, [
        node('demo', 'talker', '/talker', remaps=[['chatter', '/heard']]),
        node('demo_cpp', 'listener', '/listener')])
    heard = g['topics']['/heard']
    assert heard['pubs'] == ['/talker'] and heard['subs'] == ['/listener']
    assert heard['type'] == 'std_msgs/msg/String'
    assert g['nodes']['/talker']['role'] == 'sensor'
    assert g['nodes']['/talker']['doc'] == 'Says things.'


def test_external_node_comes_from_catalog_and_parameters(ws):
    g = build(ws, [node('twist_mux', 'twist_mux', '/twist_mux',
                        params={'topics.nav.topic': '/cmd_vel', 'topics.joy.topic': 'joy_vel',
                                'topics.joy.priority': 3},
                        remaps=[['cmd_vel_out', 'cmd_vel_mux']])])
    assert set(g['topics']) == {'/cmd_vel', '/joy_vel', '/cmd_vel_mux'}


def test_catalog_condition_switches_endpoint_off(ws):
    on = node('nav2_planner', 'planner_server', '/planner_server')
    off = {**on, 'hosted': {'global_costmap': {'static_layer.enabled': False}}}
    assert '/map' in build(ws, [on])['topics']
    assert '/map' not in build(ws, [off])['topics']


def test_unknown_external_node_is_kept_with_a_warning(ws):
    g = build(ws, [node('mystery', 'thing', '/thing')])
    assert '/thing' in g['nodes']
    assert any('mystery/thing' in w for w in g['warnings'])


def test_two_nodes_with_one_name_stay_separate_and_warn(ws):
    g = build(ws, [node('demo', 'talker', '/gps', remaps=[['chatter', '/a']]),
                   node('demo', 'talker', '/gps', remaps=[['chatter', '/b']])])
    assert set(g['nodes']) == {'/gps', '/gps (2)'}
    assert g['topics']['/b']['pubs'] == ['/gps (2)']
    assert any('/gps' in w for w in g['warnings'])


def test_gazebo_bridge_arguments_become_topics(ws):
    g = build(ws, [node('ros_gz_bridge', 'parameter_bridge', '/ros_gz_bridge', args=[
        '/scan@sensor_msgs/msg/LaserScan[ignition.msgs.LaserScan',
        '/cmd_vel@geometry_msgs/msg/Twist]ignition.msgs.Twist'])])
    assert g['topics']['/scan']['pubs'] == ['/ros_gz_bridge']
    assert g['topics']['/cmd_vel']['subs'] == ['/ros_gz_bridge']


def test_diff_names_added_and_removed_connections(ws):
    old = build(ws, [node('demo', 'talker', '/talker')])
    new = build(ws, [node('demo', 'talker', '/talker', remaps=[['chatter', 'new']]),
                     node('demo_cpp', 'listener', '/listener')])
    d = graph.diff(old, new)
    assert d['added_nodes'] == ['/listener'] and d['removed_nodes'] == []
    assert '/talker → /new' in d['added_links']
    assert '/talker → /chatter' in d['removed_links']
    assert not graph.diff(old, old)['changed']
