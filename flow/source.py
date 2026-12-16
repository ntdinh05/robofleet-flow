"""Read ROS node source code and work out which topics, services and actions it uses.

Nothing is imported or executed. Python is read through its syntax tree, C++ by
pattern. Topic names are followed through variables, parameters, f-strings and
simple loops; a name that can't be followed is reported, not dropped.
"""
import ast
import itertools
import re
from pathlib import Path
from xml.etree import ElementTree

PY_CALLS = {'create_publisher': 'pub', 'create_subscription': 'sub',
            'create_service': 'srv', 'create_client': 'cli'}
PY_ACTIONS = {'ActionClient': 'act_cli', 'ActionServer': 'act_srv'}
UNKNOWN = object()
SKIP_DIRS = {'build', 'install', 'log', '.git'}


# ---------------------------------------------------------------- Python

class _PyScan:

    def __init__(self, text, overrides):
        self.overrides = overrides
        self.params, self.endpoints, self.timers = {}, [], []
        self.types, self.env = {}, {}
        self.node_name = None
        tree = ast.parse(text)
        for stmt in tree.body:
            if isinstance(stmt, ast.ImportFrom) and stmt.module:
                for a in stmt.names:
                    self.types[a.asname or a.name] = stmt.module.replace('.', '/') + '/' + a.name
            elif isinstance(stmt, ast.Assign):
                self.assign(stmt.targets[0], self.value(stmt.value))
        classes = [c for c in ast.walk(tree) if isinstance(c, ast.ClassDef)]
        nodes = [c for c in classes if any(self.is_node(b) for b in c.bases)]
        self.doc = next((ast.get_docstring(c) for c in nodes if ast.get_docstring(c)),
                        None) or ast.get_docstring(tree)
        self.line = nodes[0].lineno if nodes else 1
        for cls in nodes:
            methods = [m for m in cls.body if isinstance(m, ast.FunctionDef)]
            # __init__ first: other methods use the attributes it sets.
            for method in sorted(methods, key=lambda m: m.name != '__init__'):
                self.block(method.body)

    @staticmethod
    def is_node(base):
        name = base.id if isinstance(base, ast.Name) else getattr(base, 'attr', '')
        return name.endswith('Node')

    def block(self, statements):
        for s in statements:
            self.statement(s)

    def statement(self, s):
        if isinstance(s, (ast.FunctionDef, ast.ClassDef)):
            return
        if isinstance(s, ast.For):
            self.calls(s.iter)
            items = self.value(s.iter)
            for item in items if isinstance(items, list) else [UNKNOWN]:
                self.assign(s.target, item)
                self.block(s.body)
            return
        bodies = [b for f in ('body', 'orelse', 'finalbody') for b in getattr(s, f, [])]
        if bodies:
            for f in ('test', 'items'):
                for expr in [getattr(s, f, None)] if f == 'test' else getattr(s, f, []):
                    if expr is not None:
                        self.calls(expr)
            self.block(bodies)
            for handler in getattr(s, 'handlers', []):
                self.block(handler.body)
            return
        self.calls(s)
        if isinstance(s, ast.Assign):
            for target in s.targets:
                self.assign(target, self.value(s.value))
        elif isinstance(s, ast.AnnAssign) and s.value is not None:
            self.assign(s.target, self.value(s.value))

    def assign(self, target, value):
        if isinstance(target, ast.Name):
            self.env[target.id] = value
        elif isinstance(target, ast.Attribute):
            self.env[ast.unparse(target)] = value

    def calls(self, tree):
        found = [c for c in ast.walk(tree) if isinstance(c, ast.Call)]
        for call in sorted(found, key=lambda c: (c.lineno, c.col_offset)):
            name = getattr(call.func, 'attr', None) or getattr(call.func, 'id', None)
            args = list(call.args)
            kwargs = {k.arg: k.value for k in call.keywords}
            if name == 'declare_parameter' and args:
                self.declared(args)
            elif name == '__init__' and args and isinstance(call.func, ast.Attribute):
                value = self.value(args[0])
                if isinstance(value, str):
                    self.node_name = value
            elif name == 'create_timer' and len(args) >= 2:
                period = self.value(args[0])
                self.timers.append({
                    'period': period if isinstance(period, (int, float)) else ast.unparse(args[0]),
                    'callback': ast.unparse(args[1]).replace('self.', '')})
            elif name in PY_CALLS:
                first = 'srv' if name in ('create_service', 'create_client') else 'msg'
                type_ = args[0] if args else kwargs.get(f'{first}_type')
                topic = args[1] if len(args) > 1 else kwargs.get(
                    f'{first}_name', kwargs.get('topic'))
                qos_at = {'pub': 2, 'sub': 3}.get(PY_CALLS[name])
                qos = None
                if qos_at:
                    qos = args[qos_at] if len(args) > qos_at else kwargs.get('qos_profile')
                self.endpoint(PY_CALLS[name], type_, topic, qos, call.lineno)
            elif name in PY_ACTIONS and len(args) >= 3:
                self.endpoint(PY_ACTIONS[name], args[1], args[2], None, call.lineno)

    def endpoint(self, kind, type_, topic, qos, line):
        if type_ is None or topic is None:
            return
        value = self.value(topic)
        if value == '':
            return
        type_name = ast.unparse(type_)
        self.endpoints.append({
            'kind': kind, 'topic': value if isinstance(value, str) else None,
            'expr': ast.unparse(topic), 'type': self.types.get(type_name, type_name),
            'qos': ast.unparse(qos) if qos is not None else None, 'line': line})

    def declared(self, args):
        name = self.value(args[0])
        if not isinstance(name, str):
            return UNKNOWN
        if name not in self.params:
            default = self.value(args[1]) if len(args) > 1 else UNKNOWN
            self.params[name] = self.overrides.get(name, default)
        return self.params[name]

    def value(self, e):
        if isinstance(e, ast.Constant):
            return e.value
        if isinstance(e, (ast.List, ast.Tuple)):
            return [self.value(x) for x in e.elts]
        if isinstance(e, ast.Name):
            return self.env.get(e.id, UNKNOWN)
        if isinstance(e, ast.JoinedStr):
            parts = [self.value(p.value if isinstance(p, ast.FormattedValue) else p)
                     for p in e.values]
            return UNKNOWN if UNKNOWN in parts else ''.join(map(str, parts))
        if isinstance(e, ast.BinOp):
            left, right = self.value(e.left), self.value(e.right)
            try:
                if isinstance(e.op, ast.Add):
                    return left + right
                if isinstance(e.op, ast.Div):
                    return left / right
            except (TypeError, ZeroDivisionError):
                pass
            return UNKNOWN
        if isinstance(e, ast.Attribute):
            if e.attr == 'value' and isinstance(e.value, ast.Call):
                return self.value(e.value)
            return self.env.get(ast.unparse(e), UNKNOWN)
        if isinstance(e, ast.Call) and isinstance(e.func, ast.Attribute) and e.args:
            if e.func.attr == 'declare_parameter':
                return self.declared(e.args)
            if e.func.attr == 'get_parameter':
                return self.params.get(self.value(e.args[0]), UNKNOWN)
        return UNKNOWN


def scan_python(text, params):
    """Return the node's name, doc, endpoints, timers and parameters."""
    s = _PyScan(text, params)
    return {'node_name': s.node_name, 'doc': s.doc, 'line': s.line, 'endpoints': s.endpoints,
            'timers': s.timers,
            'params': {k: v for k, v in s.params.items() if v is not UNKNOWN}}


# ---------------------------------------------------------------- C++

CPP_CALL = re.compile(r'create_(publisher|subscription|service|client)\s*<')
CPP_KINDS = {'publisher': 'pub', 'subscription': 'sub', 'service': 'srv', 'client': 'cli'}
CLOSERS = {'(': ')', '{': '}', '[': ']', '<': '>'}


def _balanced(text, start):
    """Text inside the bracket at start, and the index after its closing bracket."""
    opener, closer = text[start], CLOSERS[text[start]]
    depth, i, quoted = 0, start, False
    while i < len(text):
        c = text[i]
        if c == '"' and text[i - 1] != '\\':
            quoted = not quoted
        elif not quoted and c == opener:
            depth += 1
        elif not quoted and c == closer:
            depth -= 1
            if depth == 0:
                return text[start + 1:i], i + 1
        i += 1
    return text[start + 1:], len(text)


def _split(text):
    """Split on commas that are not inside brackets or strings."""
    parts, depth, quoted, current = [], 0, False, ''
    for c in text:
        if c == '"':
            quoted = not quoted
        if not quoted and c in '([{<':
            depth += 1
        elif not quoted and c in ')]}>':
            depth -= 1
        if c == ',' and depth == 0 and not quoted:
            parts.append(current.strip())
            current = ''
        else:
            current += c
    return parts + [current.strip()] if current.strip() else parts


def _blank_comments(text):
    """Replace comments with spaces so offsets and line numbers stay the same."""
    pattern = re.compile(r'"(?:\\.|[^"\\\n])*"|//[^\n]*|/\*.*?\*/', re.S)
    return pattern.sub(lambda m: m.group() if m.group()[0] == '"'
                       else re.sub(r'[^\n]', ' ', m.group()), text)


class _CppScan:

    def __init__(self, text, overrides):
        self.code = _blank_comments(text)
        self.params = {}
        for m in re.finditer(r'declare_parameter\s*(?=[<(])', self.code):
            at = m.end()
            if self.code[at] == '<':
                _, at = _balanced(self.code, at)
            args = _split(_balanced(self.code, at)[0])
            if len(args) >= 1 and args[0].startswith('"'):
                name = args[0].strip('"')
                default = self.literal(args[1]) if len(args) > 1 else UNKNOWN
                self.params[name] = overrides.get(name, default)
        self.aliases = dict(re.findall(r'using\s+(\w+)\s*=\s*([\w:]+)\s*;', self.code))
        name = re.search(r'\bNode\s*\(\s*"([^"]+)"', self.code)
        self.node_name = name.group(1) if name else None
        doc = re.search(r'((?:^[ \t]*//[^\n]*\n)+)\s*class\s+\w+[^;{]*Node', text, re.M)
        self.doc = '\n'.join(line.strip().lstrip('/').strip()
                             for line in doc.group(1).strip().splitlines()) if doc else None
        self.endpoints = []
        for m in CPP_CALL.finditer(self.code):
            type_, at = _balanced(self.code, m.end() - 1)
            at = self.code.find('(', at)
            args = _split(_balanced(self.code, at)[0])
            if not args:
                continue
            topics = self.value(args[0], set())
            for topic in topics if isinstance(topics, list) else [topics]:
                if topic == '':
                    continue
                self.endpoints.append({
                    'kind': CPP_KINDS[m.group(1)],
                    'topic': topic if isinstance(topic, str) else None, 'expr': args[0],
                    'type': self.aliases.get(type_.strip(), type_.strip()).replace('::', '/'),
                    'qos': args[1] if m.group(1) in ('publisher', 'subscription')
                    and len(args) > 1 else None,
                    'line': self.code.count('\n', 0, m.start()) + 1})

    @staticmethod
    def literal(expr):
        """A C++ literal as a Python value; strings may be wrapped in std::string()."""
        strings = re.findall(r'"([^"]*)"', expr)
        if 'vector' in expr or expr.startswith('{'):
            return strings
        if strings:
            return strings[0]
        if re.fullmatch(r'std::string\(\s*\)', expr):
            return ''
        if expr in ('true', 'false'):
            return expr == 'true'
        try:
            return float(expr.rstrip('f')) if '.' in expr else int(expr)
        except ValueError:
            return UNKNOWN

    def value(self, expr, seen):
        """A string, a list (one per array item), or UNKNOWN."""
        expr = expr.strip()
        if re.fullmatch(r'(std::string\()?\s*"[^"]*"\s*\)?', expr):
            return self.literal(expr)
        if '+' in expr:
            parts = [self.value(p, seen) for p in expr.split('+')]
            if UNKNOWN in parts:
                return UNKNOWN
            joined = [''.join(map(str, c)) for c in itertools.product(
                *[p if isinstance(p, list) else [p] for p in parts])]
            return joined if len(joined) > 1 else joined[0]
        got = re.search(r'get_parameter\s*\(\s*"([^"]+)"\s*\)', expr)
        if got:
            return self.params.get(got.group(1), UNKNOWN)
        name = re.sub(r'\[\w+\]$', '', expr)
        if not re.fullmatch(r'\w+', name) or name in seen:
            return UNKNOWN
        seen = seen | {name}
        into = re.search(r'get_parameter(?:_or)?\s*(?:<[^;()]*>)?\s*\(\s*"([^"]+)"\s*,\s*'
                         + name + r'\b', self.code)
        if into and into.group(1) in self.params:
            return self.params[into.group(1)]
        for m in re.finditer(r'\b' + name + r'\s*=(?!=)\s*([^;]+);', self.code):
            value = self.value(m.group(1), seen)
            if value is not UNKNOWN:
                return value
        return UNKNOWN


def scan_cpp(text, params):
    """Same result as scan_python, for C++ (timers are not extracted)."""
    s = _CppScan(text, params)
    return {'node_name': s.node_name, 'doc': s.doc, 'line': 1, 'endpoints': s.endpoints,
            'timers': [], 'params': {k: v for k, v in s.params.items() if v is not UNKNOWN}}


# ---------------------------------------------------------------- workspace

class Workspace:
    """Finds packages under <root>/src and the source files behind each executable."""

    def __init__(self, root):
        self.root = Path(root)
        self.packages = {}
        for xml in sorted((self.root / 'src').rglob('package.xml')):
            if SKIP_DIRS & set(xml.relative_to(self.root).parts):
                continue
            try:
                name = ElementTree.parse(xml).getroot().findtext('name')
            except ElementTree.ParseError:
                continue  # half-saved file; the next change triggers a new scan
            if name:
                self.packages[name.strip()] = xml.parent

    def files(self, package, executable):
        base = self.packages.get(package)
        if base is None:
            return []
        setup, cmake = base / 'setup.py', base / 'CMakeLists.txt'
        if setup.is_file():
            entry = re.search(r'[\'"]' + re.escape(executable) + r'\s*=\s*([\w.]+):',
                              setup.read_text(errors='replace'))
            if entry:
                path = base / (entry.group(1).replace('.', '/') + '.py')
                return [path] if path.is_file() else []
        if cmake.is_file():
            return self._cmake_files(base, cmake.read_text(errors='replace'), executable)
        return []

    @staticmethod
    def _cmake_files(base, text, executable):
        text = re.sub(r'#[^\n]*', '', text)
        variables = dict(re.findall(r'set\s*\(\s*(\w+)\s+"?([^")\s]+)"?\s*\)', text))
        project = re.search(r'project\s*\(\s*(\w+)', text)
        if project:
            variables['PROJECT_NAME'] = project.group(1)

        def expand(token):
            return re.sub(r'\$\{(\w+)\}', lambda m: variables.get(m.group(1), ''), token)

        for body in re.findall(r'add_executable\s*\(([^)]*)\)', text):
            tokens = [expand(t) for t in body.split()]
            if tokens[0] != executable:
                continue
            files = [base / t for t in tokens[1:] if t.endswith(('.cpp', '.cc', '.cxx'))]
            files = [f for f in files if f.is_file()]
            for f in list(files):  # constructors sometimes live in the node's own header
                for inc in re.findall(r'#include\s*"([^"]+)"', f.read_text(errors='replace')):
                    for header in (f.parent / inc, base / 'include' / inc):
                        if header.is_file() and header not in files:
                            files.append(header)
            return files
        return []

    def scan(self, package, executable, params):
        """Scan an executable's source, or return None if it isn't in the workspace."""
        files = self.files(package, executable)
        if not files:
            return None
        texts = [f.read_text(errors='replace') for f in files]
        rel = [str(f.relative_to(self.root)) for f in files]
        if files[0].suffix == '.py':
            try:
                result = scan_python(texts[0], params)
            except SyntaxError as e:
                e.filename = rel[0]
                raise
            starts = [1]
        else:
            # One scan over all files: a parameter may be declared in another file.
            texts = [t if t.endswith('\n') else t + '\n' for t in texts]
            starts = [1 + sum(t.count('\n') for t in texts[:i]) for i in range(len(texts))]
            result = scan_cpp(''.join(texts), params)
        for e in result['endpoints']:
            i = max(i for i, start in enumerate(starts) if start <= e['line'])
            e['file'], e['line'] = rel[i], e['line'] - starts[i] + 1
        result['file'] = rel[0]
        return result
