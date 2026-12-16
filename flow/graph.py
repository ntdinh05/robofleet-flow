"""Combine launch results, scanned source and the catalog into one node/topic graph."""
import re

BRIDGE = re.compile(r'^([^@]+)@([^@\[\]]+)([@\[\]])')


def absolute(topic, node):
    """Resolve a relative or private topic name against the node's own name."""
    if topic.startswith('/'):
        return topic
    if topic.startswith('~'):
        return node.rstrip('/') + '/' + topic[1:].lstrip('/')
    return node.rsplit('/', 1)[0] + '/' + topic


def catalog_endpoints(entry, raw):
    for e in entry.get('endpoints', []):
        params = raw['hosted'].get(e['hosted'], {}) if 'hosted' in e else raw['params']
        if any(params.get(k) == v for k, v in e.get('unless', {}).items()):
            continue
        if any(params.get(k) != v for k, v in e.get('when', {}).items()):
            continue
        base = {'kind': e['kind'], 'type': e['type'], 'note': e.get('note')}
        if 'param' not in e:
            yield {**base, 'topic': e['topic']}
            continue
        values = [v for k, v in params.items()
                  if re.fullmatch(e['param'], k) and isinstance(v, str) and v]
        for topic in dict.fromkeys(values or ([e['topic']] if 'topic' in e else [])):
            yield {**base, 'topic': topic}


def bridge_endpoints(raw):
    for arg in raw['args']:
        m = BRIDGE.match(arg)
        if m:
            kinds = {'[': ['pub'], ']': ['sub'], '@': ['pub', 'sub']}[m.group(3)]
            for kind in kinds:
                yield {'kind': kind, 'topic': m.group(1), 'type': m.group(2)}


def build(workspace, launched, catalog):
    """Return {'nodes', 'topics', 'warnings', 'error'}; topics include services and actions."""
    nodes, topics, warnings, error = {}, {}, [], launched['error']
    for raw in launched['nodes']:
        name, count = raw['name'], 2
        while name in nodes:
            name = f"{raw['name']} ({count})"
            count += 1
        if count == 3:
            warnings.append(f"Two nodes are both named {raw['name']}. ROS tools can't tell them "
                            'apart; give each its own name in the launch file.')
        key = f"{raw['package']}/{raw['executable']}"
        entry = catalog['nodes'].get(key, {})
        try:
            scan = workspace.scan(raw['package'], raw['executable'], raw['params'])
        except SyntaxError as e:
            scan = None
            error = error or f'{e.filename}: syntax error on line {e.lineno}'
        if scan is None and not entry and not raw['args']:
            warnings.append(f'{key} has no source in this workspace and no catalog entry, '
                            'so its topics only appear while it runs.')
        endpoints = list(scan['endpoints']) if scan else []
        endpoints += catalog_endpoints(entry, raw)
        if raw['package'] == 'ros_gz_bridge':
            endpoints += bridge_endpoints(raw)
        remaps = {absolute(a, raw['name']): absolute(b, raw['name']) for a, b in raw['remaps']}
        used = []
        for e in endpoints:
            if e['topic'] is None:
                warnings.append(f"{e['file']}:{e['line']}: can't work out the topic name "
                                f"`{e['expr']}` without running the node")
                continue
            original = absolute(e['topic'], raw['name'])
            topic = remaps.get(original, original)
            used.append({**e, 'topic': topic,
                         'remapped_from': original if topic != original else None})
        nodes[name] = {
            'name': name, 'ros_name': raw['name'], 'package': raw['package'],
            'executable': raw['executable'], 'role': entry.get('role', 'other'),
            'doc': (scan or {}).get('doc') or entry.get('doc'),
            'file': (scan or {}).get('file'), 'line': (scan or {}).get('line'),
            'timers': (scan or {}).get('timers', []),
            'params': {**(scan or {}).get('params', {}), **raw['params']},
            'launched_by': raw['launched_by'], 'aliases': entry.get('aliases', []),
            'endpoints': used}
        for e in used:
            link(topics, e, name, catalog)
    return {'nodes': nodes, 'topics': topics, 'warnings': warnings, 'error': error}


def link(topics, endpoint, node, catalog):
    """Add one endpoint to the topics table. A request flows from client to server."""
    family = {'pub': 'topic', 'sub': 'topic', 'srv': 'service', 'cli': 'service'}.get(
        endpoint['kind'], 'action')
    name = endpoint['topic']
    topic = topics.setdefault(name, {
        'name': name, 'type': endpoint['type'], 'family': family, 'pubs': [], 'subs': [],
        'doc': catalog.get('topics', {}).get(name)})
    side = 'pubs' if endpoint['kind'] in ('pub', 'cli', 'act_cli') else 'subs'
    if node not in topic[side]:
        topic[side].append(node)


def links(graph):
    found = set()
    for t in graph['topics'].values():
        found |= {f'{n} → {t["name"]}' for n in t['pubs']}
        found |= {f'{t["name"]} → {n}' for n in t['subs']}
    return found


def diff(old, new):
    """What changed between two graphs, for the 'code changed' banner."""
    a, b = links(old), links(new)
    result = {
        'added_nodes': sorted(set(new['nodes']) - set(old['nodes'])),
        'removed_nodes': sorted(set(old['nodes']) - set(new['nodes'])),
        'added_links': sorted(b - a), 'removed_links': sorted(a - b)}
    details = [n for n in new['nodes'] if n in old['nodes'] and new['nodes'][n] != old['nodes'][n]]
    result['edited_nodes'] = sorted(details)
    result['changed'] = any(result.values())
    return result
