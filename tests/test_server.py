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
    return App(ws, CATALOG, SCENARIOS, runs=tmp_path / 'runs')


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


# ---------------------------------------------------------------- recording, replay, network

def post(url, body, headers=None):
    request = urllib.request.Request(
        url, json.dumps(body).encode(),
        {'Content-Type': 'application/json', 'X-Flow': '1'} if headers is None else headers)
    return json.load(urllib.request.urlopen(request, timeout=10))


def get(url):
    return json.load(urllib.request.urlopen(url, timeout=20))


def code(call):
    with pytest.raises(urllib.error.HTTPError) as e:
        call()
    return e.value.code


@pytest.fixture
def run(app):
    from std_msgs.msg import Bool, String
    from runs import every, make_run
    make_run(app.runs_folder / '20260101-100000',
             every(0.1, 0, 10, '/heard', lambda t: String(data='hi'))
             + every(0.1, 0, 10, '/e_stop', lambda t: Bool(data=t < 5)),
             {'/talker': [{'kind': 'pub', 'topic': '/heard', 'type': 'std_msgs/msg/String'}]})
    return '20260101-100000'


def test_runs_are_listed_and_opened(url, run):
    assert [r['id'] for r in get(url + '/api/runs')] == [run]
    opened = get(url + f'/api/run?id={run}')
    assert opened['duration'] == pytest.approx(9.9)
    assert [e['text'] for e in opened['events']] == ['E-stop engaged', 'E-stop released']
    assert set(opened['series']) == {'distance', 'speed', 'tracks'}


def test_a_moment_of_a_run_looks_like_the_live_view(url, run):
    moment = get(url + f'/api/at?id={run}&t=6&scenario=demo')
    assert moment['graph']['nodes']['/talker']['state'] == 'running'
    assert moment['graph']['nodes']['/listener']['state'] == 'missing'
    assert moment['stats']['/heard']['hz'] == pytest.approx(10, abs=0.5)


@pytest.mark.parametrize('bad', ['../../etc', 'nope', ''])
def test_unknown_runs_are_refused(url, run, bad):
    assert code(lambda: get(url + f'/api/run?id={bad}')) == 404
    assert code(lambda: get(url + f'/api/at?id={bad}&t=1&scenario=demo')) == 404


def test_other_websites_cannot_press_buttons(url, monkeypatch):
    from flow import network
    monkeypatch.setattr(network, 'switch', lambda target: pytest.fail('switched'))
    body = {'target': 'hotspot'}
    assert code(lambda: post(url + '/api/network', body, {'Content-Type': 'text/plain'})) == 403
    assert code(lambda: post(url + '/api/network', body, {
        'Content-Type': 'application/json', 'X-Flow': '1', 'Host': 'evil.example:80'})) == 403


def test_network_switch_passes_the_target_and_reports_errors(url, monkeypatch):
    from flow import network
    asked = []
    monkeypatch.setattr(network, 'switch', lambda target: asked.append(target))
    assert post(url + '/api/network', {'target': 'campus'}) == {'error': None}
    assert asked == ['campus']
    monkeypatch.setattr(network, 'switch', lambda target: 'not set up')
    assert post(url + '/api/network', {'target': 'campus'}) == {'error': 'not set up'}


class FakeRecorder:
    made = []

    def __init__(self, folder, domain, auto=False, ws=None):
        self.domain, self.auto, self.calls = domain, auto, []
        FakeRecorder.made.append(self)

    def start(self):
        self.calls.append('start')

    def stop(self):
        self.calls.append('stop')

    def close(self):
        self.calls.append('close')

    def alive(self):
        return True

    def status(self):
        return {'ready': True, 'recording': self.calls[-1:] == ['start']}


@pytest.fixture
def recorders(monkeypatch):
    monkeypatch.setattr('flow.server.Recorder', FakeRecorder)
    FakeRecorder.made = []
    return FakeRecorder.made


def test_record_button_uses_the_watched_domain_and_leaves_nothing_behind(app, url, recorders):
    post(url + '/api/record', {'action': 'start', 'domain': 42})
    assert (recorders[0].domain, recorders[0].auto) == (42, False)
    assert app.recorder_status(42)['recording']
    post(url + '/api/record', {'action': 'stop', 'domain': 42})
    # Smoke tests refuse a domain with another node on it, so the watcher must go away.
    assert recorders[0].calls[-1] == 'close' and 42 not in app.recorders


def test_robot_recorder_is_automatic_and_stays(app, url, recorders):
    app.keep_robot_recorder(0)
    assert recorders[0].auto
    post(url + '/api/record', {'action': 'start', 'domain': 0})
    post(url + '/api/record', {'action': 'stop', 'domain': 0})
    assert recorders[0].calls == ['start', 'stop'] and len(recorders) == 1


@pytest.mark.parametrize('body', [{'action': 'explode', 'domain': 1},
                                  {'action': 'start', 'domain': 999}, {'action': 'start'}, []])
def test_bad_record_requests_are_refused(url, recorders, body):
    assert code(lambda: post(url + '/api/record', body)) == 400
    assert recorders == []
