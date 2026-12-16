"""List the nodes a launch file or shell script would start, without starting any.

evaluate() runs this module as a separate process, so launch files are always
loaded fresh and a broken one can't take the app down. Packages that exist in
the workspace's src/ are used from there, so edits count before a rebuild.
"""
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

RESULT = '@@flow-result@@'


def evaluate(ws, scenario, timeout=60):
    """scenario: {'package', 'launch', 'args'} or {'script'}. Returns {'nodes', 'error'}."""
    with tempfile.TemporaryDirectory(prefix='flow-') as tmp:
        # launch_ros leaves parameter files in TMPDIR and logs in ROS_LOG_DIR; contain both.
        env = {**os.environ, 'TMPDIR': tmp, 'ROS_LOG_DIR': tmp, 'PYTHONDONTWRITEBYTECODE': '1'}
        try:
            done = subprocess.run(
                [sys.executable, '-m', 'flow.launches', str(ws), json.dumps(scenario)],
                cwd=Path(__file__).resolve().parent.parent, env=env,
                capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return {'nodes': [], 'error': f'launch file took longer than {timeout} s to evaluate'}
    for line in done.stdout.splitlines():
        if line.startswith(RESULT):
            return json.loads(line[len(RESULT):])
    return {'nodes': [], 'error': done.stderr.strip()[-2000:] or 'launch evaluation failed'}


# ---------------------------------------------------------------- in the child process

def flatten(tree, prefix=''):
    flat = {}
    for key, value in tree.items():
        if isinstance(value, dict):
            flat.update(flatten(value, f'{prefix}{key}.'))
        else:
            flat[f'{prefix}{key}'] = value
    return flat


def load_yaml(text):
    """safe_load that also reads the Python tuples launch_ros writes for list parameters."""
    import yaml

    class Loader(yaml.SafeLoader):
        pass

    Loader.add_constructor('tag:yaml.org,2002:python/tuple',
                           lambda loader, node: loader.construct_sequence(node, deep=True))
    return yaml.load(text, Loader)


def read_param_file(path, name, params, hosted):
    """Add the file's parameters for this node, and for nodes it hosts (Nav2 costmaps)."""
    with open(path) as f:
        data = load_yaml(f) or {}
    short = name.rsplit('/', 1)[-1]
    for key, section in data.items():
        if not isinstance(section, dict):
            continue
        own = section.get('ros__parameters')
        if isinstance(own, dict):
            if key.strip('/') in ('**', short, name.strip('/')):
                params.update(flatten(own))
        else:
            for inner, sub in section.items():
                if isinstance(sub, dict) and isinstance(sub.get('ros__parameters'), dict):
                    if inner == short:
                        params.update(flatten(sub['ros__parameters']))
                    else:
                        hosted.setdefault(inner, {}).update(flatten(sub['ros__parameters']))


def parse_rule(rule):
    import yaml
    name, _, value = rule.partition(':=')
    try:
        return name, load_yaml(value)
    except yaml.YAMLError:
        return name, value


def short_values(params):
    return {k: (v[:200] + '…' if isinstance(v, str) and len(v) > 200 else v)
            for k, v in params.items()}


class Evaluator:

    def __init__(self, ws):
        import ament_index_python.packages as index
        from flow.source import Workspace
        self.ws = Path(ws).resolve()
        self.workspace = Workspace(self.ws)
        self.nodes = []
        installed_share = index.get_package_share_directory

        def share(package, *args, **kwargs):
            local = self.workspace.packages.get(package)
            return str(local) if local else installed_share(package, *args, **kwargs)

        # Patched before launch_ros is imported, so its substitutions use it too.
        index.get_package_share_directory = share
        self.share = share

    def relative(self, path):
        try:
            return str(Path(path).resolve().relative_to(self.ws))
        except ValueError:
            return str(path)

    def launch_path(self, package, filename):
        base = Path(self.share(package))
        for path in (base / 'launch' / filename, base / filename):
            if path.is_file():
                return path
        raise FileNotFoundError(f'{package} has no launch file {filename}')

    def launch_file(self, path, args):
        from launch import LaunchContext
        from launch.actions import IncludeLaunchDescription
        from launch.launch_description_sources import AnyLaunchDescriptionSource
        context = LaunchContext()
        self.walk(IncludeLaunchDescription(
            AnyLaunchDescriptionSource(str(path)),
            launch_arguments=[(k, str(v)) for k, v in (args or {}).items()]), context, path)

    def walk(self, entity, context, source):
        from launch.actions import (ExecuteProcess, IncludeLaunchDescription,
                                    RegisterEventHandler, TimerAction)
        from launch_ros.actions import Node
        condition = getattr(entity, 'condition', None)
        if condition is not None and not condition.evaluate(context):
            return
        if isinstance(entity, Node):
            self.node(entity, context, source)
            return
        if isinstance(entity, ExecuteProcess):
            return  # not a ROS node; never run it
        if isinstance(entity, (TimerAction, RegisterEventHandler)):
            # Delayed actions: treat them as if their time had come.
            for group in [entity.describe_sub_entities(),
                          *[c[1] for c in entity.describe_conditional_sub_entities()]]:
                for child in group:
                    self.walk(child, context, source)
            return
        children = entity.visit(context) or []
        if isinstance(entity, IncludeLaunchDescription):
            source = entity.launch_description_source.location
        for child in children:
            self.walk(child, context, source)

    def node(self, action, context, source):
        from launch.utilities import normalize_to_list_of_substitutions, perform_substitutions

        def text(value):
            return perform_substitutions(context, normalize_to_list_of_substitutions(value))

        action._perform_substitutions(context)
        executable = text(action.node_executable)
        name = action._Node__expanded_node_name
        if 'unspecified' in name:
            name = executable
        namespace = action.expanded_node_namespace or ''
        namespace = '' if 'unspecified' in namespace else namespace.strip('/')
        full = '/' + (f'{namespace}/' if namespace else '') + name
        params, hosted = {}, {}
        for value, is_file in action._Node__expanded_parameter_arguments or []:
            if is_file:
                read_param_file(value, full, params, hosted)
            else:
                key, parsed = parse_rule(value)
                params[key] = parsed
        args = [text(a) for a in action._Node__arguments or []]
        self.add(text(action.node_package), executable, full, params, hosted,
                 [list(r) for r in action.expanded_remapping_rules or []], args, source)

    def add(self, package, executable, name, params, hosted, remaps, args, source):
        self.nodes.append({
            'package': package, 'executable': executable, 'name': name,
            'params': short_values(params), 'hosted': hosted, 'remaps': remaps, 'args': args,
            'launched_by': self.relative(source)})

    def script(self, path):
        """Follow `ros2 run` and `ros2 launch` lines in a shell script."""
        text = re.sub(r'\\\n', ' ', Path(path).read_text())
        text = re.sub(r'\$\(ros2 pkg prefix (\S+)\)/share/\1',
                      lambda m: self.share(m.group(1)), text)
        for line in text.splitlines():
            if not re.match(r'\s*(exec\s+)?ros2 (run|launch)\s', line):
                continue
            tokens = shlex.split(line, comments=True)
            tokens = tokens[tokens.index('ros2') + 1:]
            while tokens and tokens[-1] in ('&', ';'):
                tokens.pop()
            command, package, target, *rest = tokens
            if command == 'launch':
                self.launch_file(self.launch_path(package, target),
                                 dict(a.split(':=', 1) for a in rest if ':=' in a))
            else:
                self.run_line(package, target, rest, path)

    def run_line(self, package, executable, rest, path):
        name, params, hosted, remaps, args, files = None, {}, {}, [], [], []
        ros_args, i = False, 0
        while i < len(rest):
            token, value = rest[i], rest[i + 1] if i + 1 < len(rest) else ''
            if token == '--ros-args':
                ros_args = True
            elif ros_args and token in ('-p', '--param'):
                key, parsed = parse_rule(value)
                params[key] = parsed
                i += 1
            elif ros_args and token in ('-r', '--remap'):
                left, right = value.split(':=', 1)
                if left == '__node':
                    name = right
                else:
                    remaps.append([left, right])
                i += 1
            elif ros_args and token == '--params-file':
                files.append(value)
                i += 1
            elif not ros_args:
                args.append(token)
            i += 1
        if name is None:
            scan = self.workspace.scan(package, executable, params)
            name = (scan or {}).get('node_name') or executable
        from_files = {}
        for f in files:
            read_param_file(f, '/' + name, from_files, hosted)
        self.add(package, executable, '/' + name, {**from_files, **params}, hosted,
                 remaps, args, path)


def main():
    ws, scenario = sys.argv[1], json.loads(sys.argv[2])
    result = {'nodes': [], 'error': None}
    evaluator = Evaluator(ws)
    try:
        if 'script' in scenario:
            evaluator.script(evaluator.ws / scenario['script'])
        else:
            evaluator.launch_file(
                evaluator.launch_path(scenario['package'], scenario['launch']),
                scenario.get('args'))
    except Exception as e:  # any launch-file error belongs on the page, not in a traceback
        result['error'] = f'{type(e).__name__}: {e}'
    result['nodes'] = evaluator.nodes
    print('\n' + RESULT + json.dumps(result, default=str), flush=True)


if __name__ == '__main__':
    main()
