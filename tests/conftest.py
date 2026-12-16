import sys
import textwrap
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.dont_write_bytecode = True


@pytest.fixture
def ws(tmp_path):
    """A tiny ROS workspace: one Python node, one C++ node, one launch file, one script."""
    def write(rel, text):
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text))
        return path

    write('src/demo/package.xml', '<package><name>demo</name></package>')
    write('src/demo/setup.py', """
        from setuptools import setup
        setup(name='demo', entry_points={'console_scripts': [
            'talker = demo.talker:main']})
    """)
    write('src/demo/demo/talker.py', '''
        """Says things."""
        from rclpy.node import Node
        from std_msgs.msg import String

        class Talker(Node):
            def __init__(self):
                super().__init__('talker')
                topic = self.declare_parameter('out_topic', 'chatter').value
                self.pub = self.create_publisher(String, topic, 10)
                self.create_timer(0.5, self._tick)
    ''')
    write('src/demo/config/talker.yaml', """
        talker:
          ros__parameters:
            nested:
              value: 3
    """)
    write('src/demo/launch/demo.launch.py', """
        import os
        from ament_index_python.packages import get_package_share_directory
        from launch import LaunchDescription
        from launch.actions import DeclareLaunchArgument
        from launch.conditions import IfCondition
        from launch.substitutions import LaunchConfiguration
        from launch_ros.actions import Node

        def generate_launch_description():
            config = os.path.join(get_package_share_directory('demo'), 'config', 'talker.yaml')
            return LaunchDescription([
                DeclareLaunchArgument('with_listener', default_value='true'),
                Node(package='demo', executable='talker', name='talker',
                     parameters=[config, {'out_topic': 'spoken'}],
                     remappings=[('/spoken', '/heard')]),
                Node(package='demo_cpp', executable='listener', name='listener',
                     condition=IfCondition(LaunchConfiguration('with_listener'))),
            ])
    """)
    write('src/demo/launch/outer.launch.py', """
        from launch import LaunchDescription
        from launch.actions import IncludeLaunchDescription, TimerAction
        from launch.launch_description_sources import PythonLaunchDescriptionSource
        from launch.substitutions import PathJoinSubstitution
        from launch_ros.substitutions import FindPackageShare

        def generate_launch_description():
            return LaunchDescription([TimerAction(period=8.0, actions=[
                IncludeLaunchDescription(PythonLaunchDescriptionSource(PathJoinSubstitution(
                    [FindPackageShare('demo'), 'launch', 'demo.launch.py'])),
                    launch_arguments={'with_listener': 'false'}.items())])])
    """)
    write('src/demo_cpp/package.xml', '<package><name>demo_cpp</name></package>')
    write('src/demo_cpp/CMakeLists.txt', """
        project(demo_cpp)
        set(EXE "listener")
        add_executable(${EXE} src/listener.cpp)
    """)
    write('src/demo_cpp/src/listener.cpp', """
        #include <x.hpp>
        // Hears things.
        // Quietly.
        class Listener : public rclcpp::Node {
        public:
          Listener() : Node("listener") {
            sub_ = create_subscription<std_msgs::msg::String>(
              "heard", rclcpp::SensorDataQoS(), [this](int a, int b) {});
          }
        };
    """)
    write('src/demo/demo/up.sh', """
        #!/bin/bash
        ros2 run demo talker --ros-args \\
            -p out_topic:=spoken -r /spoken:=/heard &   # comment
        ros2 launch demo outer.launch.py &
        ros2 run demo_cpp listener --ros-args \\
            --params-file "$(ros2 pkg prefix demo)/share/demo/config/talker.yaml"
    """)

    return tmp_path
