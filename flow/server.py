"""Local web server: serves the page, watches the code and streams updates."""
import argparse
import json
import mimetypes
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from flow import graph as graphs
from flow import launches
from flow.live import LivePool
from flow.merge import merge, split
from flow.source import SKIP_DIRS, Workspace

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / 'web'
SIM_STATE = Path('/tmp/robofleet-sim')  # where scripts/sim.sh records running simulations
WATCHED = {'.py', '.cpp', '.cc', '.hpp', '.h', '.yaml', '.xml', '.xacro', '.sh', '.txt'}
VENDORED = {'rplidar_ros', 'mpu9250driver', 'rf2o_laser_odometry'}


class App:

    def __init__(self, ws, catalog=None, scenarios=None):
        self.ws = Path(ws).resolve()
        self._catalog, self._scenarios = catalog, scenarios
        self.version = 0
        self.changed = threading.Condition()
        self.analysis = threading.Lock()
        self.cache, self.good = {}, {}
        self.live = LivePool()
        self.fingerprint = self._fingerprint()

    def catalog(self):
        return self._catalog or json.loads((ROOT / 'catalog.json').read_text())

    def scenarios(self):
        """Named setups first, then every other launch file in the workspace."""
        listed = list(self._scenarios or json.loads((ROOT / 'scenarios.json').read_text()))
        preset = {(s.get('package'), s.get('launch')) for s in listed}
        for package, path in Workspace(self.ws).packages.items():
            if package in VENDORED:
                continue
            for f in sorted((path / 'launch').glob('*launch.py')):
                if (package, f.name) not in preset:
                    listed.append({'id': f'{package}/{f.name}', 'title': f'{package}/{f.name}',
                                   'package': package, 'launch': f.name, 'other': True})
        return listed

    def _fingerprint(self):
        files = {}
        paths = [p for p in (self.ws / 'src').rglob('*') if p.suffix in WATCHED]
        for p in paths + [ROOT / 'catalog.json', ROOT / 'scenarios.json']:
            if SKIP_DIRS & set(p.parts[len(self.ws.parts):]):
                continue
            try:
                stat = p.stat()
                files[p] = (stat.st_mtime_ns, stat.st_size)
            except OSError:
                continue  # deleted while we were looking
        return files

    def check_for_changes(self):
        new = self._fingerprint()
        if new == self.fingerprint:
            return False
        self.fingerprint = new
        with self.changed:
            self.version += 1
            self.changed.notify_all()
        return True

    def watch(self):
        while True:
            time.sleep(1)
            try:
                self.check_for_changes()
            except OSError:
                pass

    def graph(self, scenario_id):
        """The graph the code describes. On an error, the last good graph plus the error."""
        with self.analysis:
            version = self.version
            cached = self.cache.get(scenario_id)
            if cached and cached[0] == version:
                return cached[1]
            scenario = next((s for s in self.scenarios() if s['id'] == scenario_id), None)
            if scenario is None:
                raise KeyError(scenario_id)
            result = graphs.build(Workspace(self.ws), launches.evaluate(self.ws, scenario),
                                  self.catalog())
            if result['error'] is None:
                self.good[scenario_id] = result
            elif scenario_id in self.good:
                result = {**self.good[scenario_id], 'error': result['error']}
            self.cache[scenario_id] = (version, result)
            return result

    @staticmethod
    def domains():
        """The robot's domain, then any simulation started with scripts/sim.sh."""
        found = [{'id': 0, 'title': 'Robot (domain 0)'}]
        for lock in sorted(SIM_STATE.glob('domain-*.lock')):
            number = re.search(r'domain-(\d+)', lock.name)
            try:
                pid = re.search(r'pid=(\d+).*cmd=(.*)', lock.read_text())
            except OSError:
                continue
            if number and pid and Path(f'/proc/{pid.group(1)}').exists():
                found.append({'id': int(number.group(1)),
                              'title': f'Sim: {pid.group(2)} (domain {number.group(1)})'})
        return found


class Handler(BaseHTTPRequestHandler):

    protocol_version = 'HTTP/1.0'

    @property
    def app(self):
        return self.server.app

    def log_message(self, *args):
        pass

    def do_GET(self):
        url = urlparse(self.path)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        try:
            if url.path == '/api/meta':
                self.reply(json.dumps({
                    'workspace': str(self.app.ws), 'scenarios': self.app.scenarios(),
                    'domains': self.app.domains(), 'roles': self.app.catalog()['roles']}),
                    'application/json')
            elif url.path == '/api/events':
                self.events(query)
            else:
                self.file(url.path)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the browser went away

    def reply(self, body, kind, code=200):
        data = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(data)

    def file(self, path):
        target = (WEB / (path.lstrip('/') or 'index.html')).resolve()
        if WEB not in target.parents or not target.is_file():
            self.reply('not found', 'text/plain', 404)
            return
        kind = mimetypes.guess_type(target.name)[0] or 'application/octet-stream'
        self.reply(target.read_bytes(), kind)

    def send(self, event, data):
        self.wfile.write(f'event: {event}\ndata: {json.dumps(data)}\n\n'.encode())
        self.wfile.flush()

    def events(self, query):
        scenario, domain = query.get('scenario', ''), query.get('domain', 'off')
        if scenario not in {s['id'] for s in self.app.scenarios()}:
            self.reply('unknown scenario', 'text/plain', 404)
            return
        if domain != 'off' and not (domain.isdigit() and int(domain) <= 232):
            self.reply('domain must be off or 0-232', 'text/plain', 400)
            return
        domain = None if domain == 'off' else int(domain)
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        if domain is not None:
            self.app.live.acquire(domain)
        try:
            self.stream(scenario, domain)
        finally:
            if domain is not None:
                self.app.live.release(domain)

    def stream(self, scenario, domain):
        planned, version, sent = None, None, None
        while True:
            change = None
            if version != self.app.version:
                version = self.app.version
                self.send('status', {'analysing': True})
                new = self.app.graph(scenario)
                if planned is not None:
                    change = graphs.diff(planned, new)
                    change = change if change['changed'] else None
                planned = new
            live = self.app.live.snapshot(domain) if domain is not None else None
            structure, stats = split(merge(planned, live, self.app.catalog()))
            if structure != sent or change:
                self.send('graph', {'graph': structure, 'change': change})
                sent = structure
            self.send('live', {'connected': live is not None, 'stats': stats})
            with self.app.changed:
                self.app.changed.wait_for(lambda: self.app.version != version, timeout=1.0)


def make_server(app, host, port):
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    server.app = app
    return server


def main():
    parser = argparse.ArgumentParser(description='Show the robot’s nodes and signals in a browser.')
    parser.add_argument('--ws', default=str(Path.home() / 'robofleet_ws'),
                        help='ROS workspace to read (never written to)')
    parser.add_argument('--port', type=int, default=8400)
    parser.add_argument('--host', default='127.0.0.1',
                        help='address to listen on; the default is this computer only')
    args = parser.parse_args()
    if not (Path(args.ws) / 'src').is_dir():
        parser.error(f'{args.ws} has no src/ folder')
    app = App(args.ws)
    server = make_server(app, args.host, args.port)
    threading.Thread(target=app.watch, daemon=True).start()
    print(f'Watching {app.ws}\nOpen http://localhost:{args.port}   (Ctrl+C stops)', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
