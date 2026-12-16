import textwrap

from flow import source


def eps(scan):
    return [(e['kind'], e['topic'], e['type']) for e in scan['endpoints']]


def py(body, params=None, head=''):
    text = 'from std_msgs.msg import Bool, String\nfrom std_srvs.srv import SetBool\n' + head
    text += "class N(Node):\n    def __init__(self):\n        super().__init__('n')\n"
    text += textwrap.indent(textwrap.dedent(body), '        ')
    return source.scan_python(text, params or {})


def test_python_endpoints_of_every_kind():
    scan = py("""
        self.create_publisher(Bool, 'a', 10)
        self.create_subscription(String, '/b', self.cb, 10)
        self.create_service(SetBool, 'c', self.cb)
        self.create_client(SetBool, 'd')
        ActionClient(self, NavigateToPose, 'go')
    """, head='from nav2_msgs.action import NavigateToPose\n')
    assert eps(scan) == [
        ('pub', 'a', 'std_msgs/msg/Bool'), ('sub', '/b', 'std_msgs/msg/String'),
        ('srv', 'c', 'std_srvs/srv/SetBool'), ('cli', 'd', 'std_srvs/srv/SetBool'),
        ('act_cli', 'go', 'nav2_msgs/action/NavigateToPose')]
    assert scan['node_name'] == 'n'


def test_python_topic_from_parameter_default_and_override():
    body = """
        self.declare_parameter('t', 'default')
        topic = self.get_parameter('t').value
        self.create_publisher(Bool, topic, 10)
    """
    assert eps(py(body))[0][1] == 'default'
    assert eps(py(body, {'t': 'other'}))[0][1] == 'other'


def test_python_loop_and_fstring_make_one_endpoint_per_item():
    scan = py("""
        self.ids = self.declare_parameter('ids', ['l', 'r']).value
        for i in self.ids:
            topic = f'range/{i}'
            self.create_subscription(Bool, topic, lambda m, x=i: self.cb(m, x), 10)
    """)
    assert [e['topic'] for e in scan['endpoints']] == ['range/l', 'range/r']


def test_python_unresolvable_topic_is_reported_not_dropped():
    scan = py('self.create_publisher(Bool, make_name(), 10)')
    assert scan['endpoints'][0]['topic'] is None
    assert scan['endpoints'][0]['expr'] == 'make_name()'


def test_python_endpoints_outside_init_are_found():
    text = ("from std_msgs.msg import Bool\nclass N(Node):\n"
            "    def __init__(self):\n        super().__init__('n')\n        self.t = 'x'\n"
            "    def setup(self):\n        if self.ok:\n"
            "            self.create_publisher(Bool, self.t, 10)\n")
    assert eps(source.scan_python(text, {})) == [('pub', 'x', 'std_msgs/msg/Bool')]


def test_python_doc_prefers_class_docstring_then_module():
    cls = "class N(Node):\n    '''Class doc.'''\n"
    assert source.scan_python("'''Module doc.'''\n" + cls, {})['doc'] == 'Class doc.'
    assert source.scan_python("'''Module doc.'''\nclass N(Node):\n    pass\n", {})['doc'] == 'Module doc.'


CPP = '''
// create_publisher<a::msg::B>("commented_out", 1);

// Converts things.
// Never drives.
class Foo : public rclcpp::Node {
  using FromLL = robot_localization::srv::FromLL;
  Foo() : Node("foo") {
    this->declare_parameter<std::string>("topic_name", std::string("scan"));
    this->get_parameter_or<std::string>("topic_name", topic_name, "scan");
    p_ = this->create_publisher<sensor_msgs::msg::LaserScan>(topic_name, rclcpp::QoS(rclcpp::KeepLast(10)));
    c_ = create_client<FromLL>("/fromLL");
    this->declare_parameter<std::vector<std::string>>("frame_ids",
      std::vector<std::string>{"l", "r"});
    frame_ids_ = this->get_parameter("frame_ids").as_string_array();
    for (size_t i = 0; i < frame_ids_.size(); i++) {
      std::string topic = "range/" + frame_ids_[i];
      auto p = this->create_publisher<sensor_msgs::msg::Range>(topic, 10);
    }
  }
};
'''


def test_cpp_endpoints_parameters_aliases_and_arrays():
    scan = source.scan_cpp(CPP, {})
    assert eps(scan) == [
        ('pub', 'scan', 'sensor_msgs/msg/LaserScan'),
        ('cli', '/fromLL', 'robot_localization/srv/FromLL'),
        ('pub', 'range/l', 'sensor_msgs/msg/Range'), ('pub', 'range/r', 'sensor_msgs/msg/Range')]
    assert scan['node_name'] == 'foo'
    assert scan['doc'] == 'Converts things.\nNever drives.'
    assert CPP.splitlines()[scan['endpoints'][0]['line'] - 1].strip().startswith('p_ =')


def test_cpp_parameter_override():
    scan = source.scan_cpp(CPP, {'topic_name': 'laser', 'frame_ids': ['x']})
    assert [e['topic'] for e in scan['endpoints']] == ['laser', '/fromLL', 'range/x']


def test_cpp_endpoint_guarded_by_empty_string_parameter_is_dropped():
    text = '''
      declare_parameter<std::string>("init", "/truth");
      get_parameter("init", init);
      create_subscription<nav_msgs::msg::Odometry>(init, 1);'''
    assert len(source.scan_cpp(text, {})['endpoints']) == 1
    assert source.scan_cpp(text, {'init': ''})['endpoints'] == []


def test_workspace_finds_sources_for_executables(ws):
    work = source.Workspace(ws)
    assert work.files('demo', 'talker') == [ws / 'src/demo/demo/talker.py']
    assert work.files('demo_cpp', 'listener') == [ws / 'src/demo_cpp/src/listener.cpp']
    assert work.files('nav2_controller', 'controller_server') == []
    scan = work.scan('demo', 'talker', {'out_topic': 'zz'})
    assert scan['endpoints'][0]['topic'] == 'zz'
    assert scan['endpoints'][0]['file'] == 'src/demo/demo/talker.py'
    assert scan['timers'] == [{'period': 0.5, 'callback': '_tick'}]
