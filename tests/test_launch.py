from flow.launches import evaluate


def names(result):
    return [n['name'] for n in result['nodes']]


def test_launch_file_gives_nodes_params_and_remaps(ws):
    result = evaluate(ws, {'package': 'demo', 'launch': 'demo.launch.py'})
    assert result['error'] is None
    assert names(result) == ['/talker', '/listener']
    talker = result['nodes'][0]
    assert talker['params'] == {'nested.value': 3, 'out_topic': 'spoken'}
    assert talker['remaps'] == [['/spoken', '/heard']]
    assert talker['launched_by'] == 'src/demo/launch/demo.launch.py'


def test_launch_arguments_switch_nodes_off(ws):
    result = evaluate(ws, {'package': 'demo', 'launch': 'demo.launch.py',
                           'args': {'with_listener': 'false'}})
    assert names(result) == ['/talker']


def test_includes_inside_timers_are_followed(ws):
    result = evaluate(ws, {'package': 'demo', 'launch': 'outer.launch.py'})
    assert names(result) == ['/talker']


def test_broken_launch_file_reports_the_error(ws):
    (ws / 'src/demo/launch/demo.launch.py').write_text('raise RuntimeError("oh no")')
    result = evaluate(ws, {'package': 'demo', 'launch': 'demo.launch.py'})
    assert 'oh no' in result['error'] and result['nodes'] == []


def test_shell_script_runs_and_launches(ws):
    result = evaluate(ws, {'script': 'src/demo/demo/up.sh'})
    assert result['error'] is None
    assert names(result) == ['/talker', '/talker', '/listener']
    assert result['nodes'][0]['params'] == {'out_topic': 'spoken'}
    assert result['nodes'][0]['remaps'] == [['/spoken', '/heard']]
    assert result['nodes'][0]['launched_by'] == 'src/demo/demo/up.sh'


def test_evaluation_leaves_no_files_in_the_workspace(ws):
    before = sorted(ws.rglob('*'))
    evaluate(ws, {'script': 'src/demo/demo/up.sh'})
    assert sorted(ws.rglob('*')) == before


def test_list_parameters_set_inline_are_read(ws):
    path = ws / 'src/demo/launch/demo.launch.py'
    path.write_text(path.read_text().replace("{'out_topic': 'spoken'}", "{'ids': ['a', 'b']}"))
    result = evaluate(ws, {'package': 'demo', 'launch': 'demo.launch.py'})
    assert result['error'] is None
    assert result['nodes'][0]['params']['ids'] == ['a', 'b']


def test_nodes_before_an_error_are_kept(ws):
    path = ws / 'src/demo/launch/demo.launch.py'
    path.write_text(path.read_text().replace("condition=IfCondition(LaunchConfiguration("
                                             "'with_listener'))", "name='bad name!'"
                                             ).replace("name='listener',\n", '\n'))
    result = evaluate(ws, {'package': 'demo', 'launch': 'demo.launch.py'})
    assert result['error'] and names(result) == ['/talker']


def test_syntax_error_in_a_node_names_the_file(ws):
    (ws / 'src/demo/demo/talker.py').write_text('def broken(:\n')
    result = evaluate(ws, {'script': 'src/demo/demo/up.sh'})
    assert 'talker.py' in result['error'] and 'line 1' in result['error']
