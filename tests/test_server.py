import json
import threading
import urllib.error
import urllib.request

import pytest

from flow.server import App, make_server

SCENARIOS = [{'id': 'demo', 'title': 'Demo', 'package': 'demo', 'launch': 'demo.launch.py'}]
CATALOG = {'roles': {}, 'nodes': {}, 'topics': {}}


@pytest.fixture
def app(ws, tmp_path):
    return App(ws, CATALOG, SCENARIOS)


@pytest.fixture
def url(app):
    server = make_server(app, '127.0.0.1', 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{server.server_address[1]}'
    server.shutdown()


def test_editing_a_node_changes_the_graph(app, ws):
    before = app.graph('demo')
    assert '/listener' in before['nodes'] and '/another' not in before['topics']
    path = ws / 'src/demo/demo/talker.py'
    path.write_text(path.read_text().replace(
        'self.create_timer', "self.create_publisher(String, 'another', 10)\n        self.create_timer"))
    assert app.check_for_changes()
    assert app.graph('demo')['topics']['/another']['pubs'] == ['/talker']
    assert not app.check_for_changes()


def test_syntax_error_keeps_last_good_graph_and_says_so(app, ws):
    good = app.graph('demo')
    (ws / 'src/demo/demo/talker.py').write_text('def broken(:\n')
    app.check_for_changes()
    bad = app.graph('demo')
    assert bad['nodes'] == good['nodes']
    assert 'talker' in bad['error'] and 'line 1' in bad['error']


def test_launch_files_without_a_preset_are_listed(app):
    assert [s['id'] for s in app.scenarios()] == ['demo', 'demo/outer.launch.py']
    assert '/talker' in app.graph('demo/outer.launch.py')['nodes']


def test_page_and_meta_are_served(url):
    page = urllib.request.urlopen(url + '/')
    assert page.headers['Content-Type'].startswith('text/html')
    meta = json.load(urllib.request.urlopen(url + '/api/meta'))
    assert meta['scenarios'][0]['title'] == 'Demo'
    assert meta['domains'][0]['id'] == 0


def test_files_outside_web_are_not_served(url):
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(url + '/../flow/server.py')
    assert e.value.code == 404


def test_event_stream_sends_graph_then_code_change(app, url, ws):
    stream = urllib.request.urlopen(url + '/api/events?scenario=demo&domain=off', timeout=30)

    def next_event(kind):
        name = None
        for raw in stream:
            line = raw.decode().strip()
            if line.startswith('event: '):
                name = line[7:]
            elif line.startswith('data: ') and name == kind:
                return json.loads(line[6:])

    first = next_event('graph')
    assert '/talker' in first['graph']['nodes'] and first['change'] is None
    path = ws / 'src/demo/launch/demo.launch.py'
    path.write_text(path.read_text().replace("'/heard'", "'/renamed'"))
    app.check_for_changes()
    second = next_event('graph')
    assert '/talker → /renamed' in second['change']['added_links']
