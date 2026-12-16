from flow.merge import merge, split

CATALOG = {'nodes': {'joy/joy_node': {'role': 'comms', 'doc': 'Reads it.'}}, 'topics': {}}


def ep(kind, topic, type_='T'):
    return {'kind': kind, 'topic': topic, 'type': type_}


def planned():
    def node(name, eps, aliases=(), ros_name=None):
        return {'name': name, 'ros_name': ros_name or name, 'role': 'other', 'doc': None,
                'aliases': list(aliases), 'endpoints': eps}
    return {
        'nodes': {'/a': node('/a', [ep('pub', '/x')]),
                  '/b': node('/b', [ep('sub', '/x')], aliases=['/b_helper'])},
        'topics': {'/x': {'name': '/x', 'type': 'T', 'family': 'topic', 'doc': None,
                          'pubs': ['/a'], 'subs': ['/b']}},
        'warnings': [], 'error': None}


def live(**nodes):
    return {'nodes': {'/' + k: v for k, v in nodes.items()},
            'topics': {'/x': {'hz': 5.0, 'bps': 40, 'age': 0.1, 'value': 'data: 1'}}}


def test_without_live_data_nodes_are_only_planned():
    g = merge(planned(), None, CATALOG)
    assert {n['state'] for n in g['nodes'].values()} == {'planned'}
    assert 'stats' not in g['topics']['/x'] or g['topics']['/x']['stats'] is None


def test_running_missing_and_extra_nodes():
    g = merge(planned(), live(a=[ep('pub', '/x')], joy_node=[ep('pub', '/joy')]), CATALOG)
    assert g['nodes']['/a']['state'] == 'running'
    assert g['nodes']['/b']['state'] == 'missing'
    assert g['nodes']['/joy_node']['state'] == 'extra'
    assert g['nodes']['/joy_node']['doc'] == 'Reads it.'
    assert g['topics']['/joy']['pubs'] == ['/joy_node']


def test_topic_stats_are_attached():
    g = merge(planned(), live(a=[ep('pub', '/x')]), CATALOG)
    assert g['topics']['/x']['stats']['hz'] == 5.0


def test_connection_seen_only_live_is_added_and_marked():
    g = merge(planned(), live(a=[ep('pub', '/x'), ep('pub', '/extra')]), CATALOG)
    assert g['topics']['/extra']['live_only']
    assert not g['topics']['/x'].get('live_only')


def test_planned_connection_not_seen_live_is_flagged():
    g = merge(planned(), live(a=[]), CATALOG)
    assert g['nodes']['/a']['unseen'] == ['/x']


def test_helper_node_is_folded_into_its_owner():
    g = merge(planned(), live(b=[ep('sub', '/x')], b_helper=[ep('sub', '/y')]), CATALOG)
    assert '/b_helper' not in g['nodes']
    assert g['topics']['/y']['subs'] == ['/b']


def test_merge_does_not_change_the_planned_graph():
    p = planned()
    merge(p, live(a=[ep('pub', '/extra')]), CATALOG)
    assert p == planned()


def test_split_separates_fast_numbers_from_structure():
    g = merge(planned(), live(a=[ep('pub', '/x')]), CATALOG)
    structure, stats = split(g)
    assert stats == {'/x': g['topics']['/x']['stats']}
    assert 'stats' not in structure['topics']['/x']
