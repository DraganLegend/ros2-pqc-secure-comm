"""Secure /cmd_vel for unmodified nodes: ros2 launch ros2_pqc_fast secure_cmd_vel.launch.py role:=robot plain_topic:=/cmd_vel

Stops as a whole if the channel cannot be opened, for example because no key is configured.
"""
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, Shutdown
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description() -> LaunchDescription:
    names = ('role', 'topic', 'plain_topic', 'config')
    return LaunchDescription([
        DeclareLaunchArgument('role', choices=['commander', 'robot']),
        DeclareLaunchArgument('topic', default_value='/cmd_vel'),
        DeclareLaunchArgument('plain_topic', description='local topic; must differ between robot and commander '
                                                         'if both can see each other over ROS 2'),
        DeclareLaunchArgument('config', default_value='', description='default: /etc/ros2_pqc/fast.yaml'),
        Node(
            package='ros2_pqc_fast',
            executable='pqc_gateway',
            parameters=[{name: LaunchConfiguration(name) for name in names}],
            output='screen',
            on_exit=Shutdown(reason='secure channel stopped'),
        ),
    ])
