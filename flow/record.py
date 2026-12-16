"""Record what a ROS domain is doing, so it can be replayed on the page later.

A child process per domain keeps an eye on which nodes are running. While it
records, `ros2 bag` saves the messages and this process notes every change in
which nodes are up. With auto on, a recording starts when follow mode's
mission_manager appears and ends shortly after it is gone.

A run is a folder: meta.json, graph.jsonl (nodes over time) and bag/.
"""
import argparse
import ctypes
import json
import os
import queue
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

TRIGGER = 'mission_manager'  # runs only as part of follow mode
MIN_FREE = 2 * 10 ** 9       # bytes; stop before the robot's disk fills up
# Large, and not needed to understand a run.
EXCLUDE = 'costmap|voxel|image|points|cloud|parameter_events|write_split'


class Recorder:
    """Handle on the recording process for one domain."""

    def __init__(self, folder, domain, auto=False, gone_after=10, min_free=MIN_FREE, ws=None):
        self.state = {}
        env = {'ROS_LOCALHOST_ONLY': '1', **os.environ, 'ROS_DOMAIN_ID': str(domain)}
        command = [sys.executable, '-B', '-m', 'flow.record', str(folder),
                   '--gone-after', str(gone_after), '--min-free', str(min_free)]
        command += ['--auto'] if auto else []
        command += ['--ws', str(ws)] if ws else []
        self.process = subprocess.Popen(
            command, env=env, text=True, cwd=Path(__file__).resolve().parent.parent,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.process.stdout:
            if line.startswith('{'):
                self.state = json.loads(line)

    def alive(self):
        return self.process.poll() is None

    def status(self):
        idle = {'ready': False, 'recording': False, 'run': None, 'since': None, 'bytes': 0,
                'free': None, 'reason': None, 'error': None}
        if not self.alive():
            return {**idle, 'error': 'The recorder stopped unexpectedly.'}
        return {**idle, **self.state}

    def _tell(self, word):
        try:
            self.process.stdin.write(word + '\n')
            self.process.stdin.flush()
        except (OSError, ValueError):
            pass  # it has exited; status() says so

    def start(self):
        self._tell('start')

    def stop(self):
        self._tell('stop')

    def close(self):
        """End any recording properly, then the process."""
        try:
            self.process.stdin.close()
        except OSError:
            pass
        try:
            self.process.wait(20)
        except subprocess.TimeoutExpired:
            self.process.kill()


# ---------------------------------------------------------------- in the child process

def bag_process(command):
    """Start the bag recorder so that only we stop it, and it stops if we die."""
    def prepare():
        os.setsid()  # Ctrl+C in the terminal must not reach it before we do
        signal.signal(signal.SIGINT, signal.SIG_DFL)  # may be inherited as ignored
        ctypes.CDLL(None).prctl(1, signal.SIGINT)     # PR_SET_PDEATHSIG
    return subprocess.Popen(command, preexec_fn=prepare, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def code_version(ws):
    """The workspace's git commit, marked when there were unsaved changes on top."""
    def git(*args):
        return subprocess.run(['git', '--no-optional-locks', '-C', ws, *args],
                              capture_output=True, text=True).stdout.strip()
    commit = git('rev-parse', '--short', 'HEAD') if ws else ''
    if not commit:
        return None
    return commit + (' with local changes' if git('status', '--porcelain') else '')


class Session:
    """One recording in progress."""

    def __init__(self, folder, reason, ws):
        name = time.strftime('%Y%m%d-%H%M%S')
        self.path, n = folder / name, 2
        while self.path.exists():  # possible if the clock was set back
            self.path, n = folder / f'{name}-{n}', n + 1
        self.path.mkdir(parents=True)
        self.reason, self.since, self.nodes = reason, time.time(), None
        (self.path / 'meta.json').write_text(json.dumps({
            'start': self.since, 'domain': int(os.environ['ROS_DOMAIN_ID']),
            'commit': code_version(ws), 'reason': reason}))
        self.graph = open(self.path / 'graph.jsonl', 'w', buffering=1)
        # "resilient" keeps the file readable if the battery is pulled mid-run.
        self.bag = bag_process([
            'ros2', 'bag', 'record', '--all', '--include-hidden-topics', '--exclude', EXCLUDE,
            '--storage-preset-profile', 'resilient', '--max-cache-size', str(10 ** 7),
            '--output', str(self.path / 'bag')])

    def note(self, nodes):
        if nodes != self.nodes:
            self.graph.write(json.dumps({'t': time.time(), 'nodes': nodes}) + '\n')
            self.nodes = nodes

    def size(self):
        return sum(f.stat().st_size for f in (self.path / 'bag').glob('*'))

    def finish(self):
        self.bag.send_signal(signal.SIGINT)
        try:
            self.bag.wait(10)
        except subprocess.TimeoutExpired:
            self.bag.kill()
            self.bag.wait()
        self.graph.close()


class Keeper:
    """Decides when to record."""

    def __init__(self, node, options):
        self.node, self.options = node, options
        self.session, self.error = None, None
        self.trigger_seen, self.dismissed = None, False

    def begin(self, reason):
        if self.session:
            return
        if self.free() < self.options.min_free:
            self.error = 'Not recording: too little disk space left. Delete old runs first.'
            return
        self.error = None
        self.session = Session(self.options.folder, reason, self.options.ws)

    def end(self):
        if self.session:
            self.session.finish()
            self.session = None

    def command(self, word):
        if word == 'start':
            self.begin('button')
        elif word == 'stop':
            self.dismissed = True  # don't start again until follow mode restarts
            self.end()

    def free(self):
        self.options.folder.mkdir(parents=True, exist_ok=True)
        return shutil.disk_usage(self.options.folder).free

    def tick(self):
        from flow.live import running_nodes
        now = time.monotonic()
        if self.options.auto:
            if TRIGGER in self.node.get_node_names():
                self.trigger_seen = now
                if not self.dismissed:
                    self.begin('follow')
            elif self.trigger_seen is None or now - self.trigger_seen > self.options.gone_after:
                self.dismissed = False
                if self.session and self.session.reason == 'follow':
                    self.end()
        if self.session:
            if self.session.bag.poll() is not None:
                self.end_with('The recording stopped by itself. What it saved is still there.')
            elif self.free() < self.options.min_free:
                self.end_with('Recording stopped: the disk is almost full.')
            else:
                self.session.note(running_nodes(self.node))
        self.report()

    def end_with(self, error):
        self.error, self.dismissed = error, True
        self.end()

    def report(self):
        s = self.session
        print(json.dumps({
            'ready': True, 'recording': s is not None, 'run': s.path.name if s else None,
            'since': s.since if s else None, 'bytes': s.size() if s else 0, 'free': self.free(),
            'reason': s.reason if s else None, 'error': self.error}), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    parser.add_argument('--auto', action='store_true')
    parser.add_argument('--gone-after', type=float, default=10)
    parser.add_argument('--min-free', type=int, default=MIN_FREE)
    parser.add_argument('--ws')
    options = parser.parse_args()

    import rclpy
    from rclpy.signals import SignalHandlerOptions
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # the server ends us by closing stdin
    rclpy.init(signal_handler_options=SignalHandlerOptions.NO)
    node = rclpy.create_node('_flow_recorder', enable_rosout=False, start_parameter_services=False)
    keeper, words = Keeper(node, options), queue.Queue()

    def read():
        for line in sys.stdin:
            words.put(line.strip())
        words.put('quit')

    threading.Thread(target=read, daemon=True).start()
    while True:
        try:
            word = words.get(timeout=1.0)
        except queue.Empty:
            word = None
        if word == 'quit':
            break
        try:
            if word:
                keeper.command(word)
            keeper.tick()
        except BrokenPipeError:
            break
    keeper.end()
    os._exit(0)


if __name__ == '__main__':
    main()
