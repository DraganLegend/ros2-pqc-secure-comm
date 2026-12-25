#!/usr/bin/env python3
"""以 Nav2 官方的 BasicNavigator 送出導航目標，並用 Gazebo 的里程計另外確認機器人真的到了。結果印成 JSON。

navigate.py [X Y YAW ...]：地圖座標的目標；起點是 tb3_simulation_launch.py 的預設位置 (-2.0, -0.5)。
"""
import json
import math
import sys
import time

import rclpy
from geometry_msgs.msg import PoseStamped, Twist
from nav2_simple_commander.robot_navigator import BasicNavigator, TaskResult
from nav_msgs.msg import Odometry

START = (-2.0, -0.5)


def pose(nav, x, y, yaw):
    p = PoseStamped()
    p.header.frame_id = 'map'
    p.header.stamp = nav.get_clock().now().to_msg()
    p.pose.position.x, p.pose.position.y = x, y
    p.pose.orientation.z, p.pose.orientation.w = math.sin(yaw / 2), math.cos(yaw / 2)
    return p


def main():
    numbers = [float(x) for x in sys.argv[1:]] or [0.0, 2.0, 0.0]
    goals = [tuple(numbers[i:i + 3]) for i in range(0, len(numbers), 3)]
    rclpy.init()
    nav = BasicNavigator()
    seen = {'odom': None, 'commands': 0, 'odoms': 0}

    def odom(m):
        # gazebo_ros_diff_drive reports the true pose in the world (odometry source WORLD), which is also the map frame.
        seen['odom'] = (m.pose.pose.position.x, m.pose.pose.position.y)
        seen.setdefault('start', [round(v, 2) for v in seen['odom']])
        seen['odoms'] += 1

    nav.create_subscription(Odometry, 'odom', odom, 10)
    nav.create_subscription(Twist, 'cmd_vel', lambda m: seen.__setitem__('commands', seen['commands'] + 1), 10)
    t0 = time.monotonic()
    nav.setInitialPose(pose(nav, *START, 0.0))
    nav.waitUntilNav2Active()
    out = {'active_after_s': round(time.monotonic() - t0, 1), 'goals': []}
    for goal in goals:
        t1 = time.monotonic()
        entry = {'goal': goal, 'accepted': nav.goToPose(pose(nav, *goal)), 'feedback': 0, 'recoveries': 0}
        while entry['accepted'] and not nav.isTaskComplete():
            feedback = nav.getFeedback()
            if feedback:
                entry['feedback'] += 1
                entry['recoveries'] = feedback.number_of_recoveries
            if time.monotonic() - t1 > 180:
                nav.cancelTask()
        end = time.monotonic() + 1
        while time.monotonic() < end:
            rclpy.spin_once(nav, timeout_sec=0.1)
        entry['result'] = nav.getResult().name if entry['accepted'] else 'REJECTED'
        entry['seconds'] = round(time.monotonic() - t1, 1)
        entry['position_by_simulator'] = [round(v, 2) for v in seen['odom']] if seen['odom'] else None
        entry['distance_to_goal_m'] = round(math.dist(seen['odom'], goal[:2]), 2) if seen['odom'] else None
        out['goals'].append(entry)
    out.update(start_by_simulator=seen.get('start'), commands_seen=seen['commands'], odometry_seen=seen['odoms'],
               ok=all(g['result'] == TaskResult.SUCCEEDED.name and g['distance_to_goal_m'] < 0.5 for g in out['goals']))
    print('RESULT ' + json.dumps(out), flush=True)
    sys.exit(0 if out['ok'] else 1)


main()
