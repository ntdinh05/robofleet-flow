"""Overlay what is running now onto the graph worked out from the code."""
import copy

from flow.graph import link


def merge(planned, live, catalog):
    """Return a new graph whose nodes have a state: planned, running, missing or extra."""
    graph = copy.deepcopy(planned)
    for node in graph['nodes'].values():
        node['state'], node['unseen'] = 'planned', []
    if live is None:
        return graph

    owners, aliases = {}, {}
    for name, node in graph['nodes'].items():
        owners.setdefault(node['ros_name'], []).append(name)
        aliases.update({a: name for a in node['aliases']})

    for ros_name, endpoints in live['nodes'].items():
        names = owners.get(ros_name) or ([aliases[ros_name]] if ros_name in aliases else None)
        if names is None:
            names = [ros_name]
            graph['nodes'][ros_name] = extra_node(ros_name, catalog)
        # Nodes sharing one ROS name are told apart by what the code says each one does.
        for e in endpoints:
            known = {(p['kind'], p['topic']) for n in names for p in graph['nodes'][n]['endpoints']}
            if (e['kind'], e['topic']) in known:
                continue
            graph['nodes'][names[0]]['endpoints'].append({**e, 'live_only': True})
            new_topic = e['topic'] not in graph['topics']
            link(graph['topics'], e, names[0], catalog)
            if new_topic:
                graph['topics'][e['topic']]['live_only'] = True

    for name, node in graph['nodes'].items():
        if node['state'] == 'extra':
            continue
        if node['ros_name'] not in live['nodes']:
            node['state'] = 'missing'
            continue
        seen = {(e['kind'], e['topic']) for e in live['nodes'][node['ros_name']]}
        for alias in node['aliases']:
            seen |= {(e['kind'], e['topic']) for e in live['nodes'].get(alias, [])}
        own = [e for e in node['endpoints'] if not e.get('live_only')]
        node['unseen'] = sorted({e['topic'] for e in own if (e['kind'], e['topic']) not in seen})
        shared = len(owners[node['ros_name']]) > 1
        node['state'] = 'missing' if shared and own and len(node['unseen']) == len(
            {e['topic'] for e in own}) else 'running'

    for name, topic in graph['topics'].items():
        topic['stats'] = live['topics'].get(name)
    return graph


def extra_node(name, catalog):
    short = name.rsplit('/', 1)[-1]
    entry = next((v for k, v in catalog['nodes'].items() if k.split('/')[1] == short), {})
    return {'name': name, 'ros_name': name, 'package': None, 'executable': None,
            'role': entry.get('role', 'other'), 'doc': entry.get('doc'), 'file': None,
            'line': None, 'timers': [], 'params': {}, 'launched_by': None, 'aliases': [],
            'endpoints': [], 'state': 'extra', 'unseen': []}


def split(graph):
    """Separate the numbers that change every second from the rest of the graph."""
    topics = {name: {k: v for k, v in t.items() if k != 'stats'}
              for name, t in graph['topics'].items()}
    stats = {name: t['stats'] for name, t in graph['topics'].items() if t.get('stats')}
    return {**graph, 'topics': topics}, stats
