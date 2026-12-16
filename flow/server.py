"""Local web server: serves the page, watches the code and streams updates."""
import argparse
import errno
import getpass
import ipaddress
import json
import mimetypes
import re
import signal
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from flow import graph as graphs
from flow import launches, network
from flow.live import LivePool
from flow.merge import merge, split
from flow.record import Recorder
from flow.replay import Run, list_runs
from flow.source import SKIP_DIRS, Workspace

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / 'web'
SIM_STATE = Path('/tmp/robofleet-sim')  # where scripts/sim.sh records running simulations
WATCHED = {'.py', '.cpp', '.cc', '.hpp', '.h', '.yaml', '.xml', '.xacro', '.sh', '.txt'}
VENDORED = {'rplidar_ros', 'mpu9250driver', 'rf2o_laser_odometry'}


class App:

    def __init__(self, ws, catalog=None, scenarios=None, runs=None):
        self.ws = Path(ws).resolve()
        self._catalog, self._scenarios = catalog, scenarios
        self.version = 0
        self.changed = threading.Condition()
        self.analysis = threading.Lock()
        self.cache, self.good = {}, {}
        self.live = LivePool()
        self.runs_folder = Path(runs or Path.home() / 'robofleet-runs')
        self.recorders, self.robot_domain = {}, None
        self.record_lock, self.run_lock = threading.Lock(), threading.Lock()
        self.open_runs = {}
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
                if self.robot_domain is not None:
                    self.keep_robot_recorder(self.robot_domain)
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

    # ------------------------------------------------------------ recording

    def keep_robot_recorder(self, domain):
        """Watch the robot for follow mode, restarting the watcher if it ever dies."""
        with self.record_lock:
            self.robot_domain = domain
            current = self.recorders.get(domain)
            if current is None or not current.alive():
                self.recorders[domain] = Recorder(
                    self.runs_folder, domain, auto=True, ws=self.ws)

    def record(self, action, domain):
        with self.record_lock:
            recorder = self.recorders.get(domain)
            if action == 'start':
                if recorder is None or not recorder.alive():
                    recorder = self.recorders[domain] = Recorder(
                        self.runs_folder, domain, auto=domain == self.robot_domain, ws=self.ws)
                recorder.start()
            elif recorder is not None:
                recorder.stop()
                if domain != self.robot_domain:
                    del self.recorders[domain]
                    recorder.close()

    def recorder_status(self, domain):
        recorder = self.recorders.get(domain)
        return recorder.status() if recorder else {'ready': True, 'recording': False}

    def close(self):
        """Finish any recordings before the server goes away."""
        with self.record_lock:
            self.robot_domain = None
            for recorder in self.recorders.values():
                recorder.close()
            self.recorders = {}

    def run(self, run_id):
        with self.run_lock:
            if run_id not in {r['id'] for r in list_runs(self.runs_folder)}:
                raise KeyError(run_id)
            if run_id not in self.open_runs:
                while len(self.open_runs) >= 2:  # each holds an index of every message
                    self.open_runs.pop(next(iter(self.open_runs)))
                self.open_runs[run_id] = Run(self.runs_folder / run_id)
            return self.open_runs[run_id]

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
                    'domains': self.app.domains(), 'roles': self.app.catalog()['roles'],
                    'user': getpass.getuser(), 'host': socket.gethostname(),
                    'port': self.server.server_port}),
                    'application/json')
            elif url.path == '/api/events':
                self.events(query)
            elif url.path == '/api/network':
                self.json(network.status())
            elif url.path == '/api/runs':
                self.json(list_runs(self.app.runs_folder))
            elif url.path in ('/api/run', '/api/at'):
                self.replay(url.path, query)
            else:
                self.file(url.path)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the browser went away

    def do_POST(self):
        # The header forces a browser to ask before another site's page can post here, and the
        # Host check stops a site that points its own name at this computer.
        if self.headers.get('X-Flow') != '1' or not self.local_host():
            self.json({'error': 'refused'}, 403)
            return
        try:
            size = min(int(self.headers.get('Content-Length', 0)), 10000)
            body = json.loads(self.rfile.read(size))
            if self.path == '/api/network':
                self.json({'error': network.switch(body['target'])})
            elif self.path == '/api/record':
                action, domain = body['action'], body['domain']
                if action not in ('start', 'stop') or domain not in range(233):
                    raise ValueError
                self.app.record(action, domain)
                self.json({'error': None})
            else:
                self.json({'error': 'not found'}, 404)
        except (ValueError, KeyError, TypeError):
            self.json({'error': 'bad request'}, 400)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def local_host(self):
        name = urlparse('//' + self.headers.get('Host', '')).hostname or ''
        if name == 'localhost':
            return True
        try:
            ipaddress.ip_address(name)
            return True
        except ValueError:
            return False

    def replay(self, path, query):
        try:
            run = self.app.run(query.get('id', ''))
            if path == '/api/run':
                run.refresh()
                self.json({'meta': run.meta, 'duration': run.duration(), 'events': run.events(),
                           'series': run.series()})
                return
            planned = self.app.graph(query.get('scenario', ''))
            snapshot = run.snapshot(float(query.get('t', 0)))
        except KeyError:
            self.json({'error': 'not found'}, 404)
            return
        except ValueError:
            self.json({'error': 'bad request'}, 400)
            return
        structure, stats = split(merge(planned, snapshot, self.app.catalog()))
        self.json({'graph': structure, 'stats': stats,
                   'pad': run.pad(float(query.get('t', 0)))})

    def json(self, data, code=200):
        self.reply(json.dumps(data), 'application/json', code)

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
            self.send('live', {
                'connected': live is not None, 'stats': stats,
                'recorder': self.app.recorder_status(domain) if domain is not None else None})
            self.wait(domain, version)

    def wait(self, domain, version):
        """Until the next second or code change, passing on controller presses as they happen."""
        end, sent = time.monotonic() + 1.0, False
        while self.app.version == version and time.monotonic() < end:
            if domain is not None:
                pad = self.app.live.pad(domain)
                if pad != sent:
                    self.send('pad', pad)
                    sent = pad
            with self.app.changed:
                self.app.changed.wait_for(lambda: self.app.version != version, timeout=0.08)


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
    parser.add_argument('--runs', default=str(Path.home() / 'robofleet-runs'),
                        help='folder for recordings')
    parser.add_argument('--robot-domain', type=int, default=0,
                        help='ROS domain to record by itself when follow mode starts')
    parser.add_argument('--no-auto-record', action='store_true',
                        help='only record when the button is pressed')
    args = parser.parse_args()
    if not (Path(args.ws) / 'src').is_dir():
        parser.error(f'{args.ws} has no src/ folder')
    app = App(args.ws, runs=args.runs)
    try:
        server = make_server(app, args.host, args.port)
    except OSError as e:
        if e.errno != errno.EADDRINUSE:
            raise
        sys.exit(f'Port {args.port} is taken, so the viewer is probably running already. '
                 f'Try http://localhost:{args.port}, or pick another with --port.')

    def stop(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    if not args.no_auto_record:
        app.keep_robot_recorder(args.robot_domain)
    threading.Thread(target=app.watch, daemon=True).start()
    print(f'Watching {app.ws}\nOpen http://localhost:{args.port}   (Ctrl+C stops)', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.close()


if __name__ == '__main__':
    main()
