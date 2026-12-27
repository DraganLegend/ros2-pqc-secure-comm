"""The person at the robot, and whoever else uses Nav2 beside the AI:  nav_person.py     One JSON object per line in, one out:

  {"do": "initialpose", "at": [x, y, yaw]}     {"do": "map", "yaml": PATH}     {"do": "up"}: does the lifecycle manager say so
  {"do": "go", "to": [x, y, yaw]}, "through" (several places) or "spin": sends a goal, answers with its id
  {"do": "result", "id": ID}: 4 succeeded, 5 cancelled, 6 aborted, null = still going      {"do": "cancel", "id": ID}
  {"do": "teleop", "v": SPEED, "hz": 20}, null = lets go      {"do": "speed", "v": SPEED}: a script that sends to /cmd_vel itself
  {"do": "status", "action": NAME}: ids and states, and since when they are known 
  {"do": "corrected"}: the corrections of the position by AMCL, each [when it arrived, the time that it is about, x, y, yaw]
  {"do": "why_not"}: why the last goal got no id      {"do": "asked", "since": T}: the messages on /cmd_vel, each [time, not zero]
"""
import json, math, os, sys, threading, time

import rclpy
from action_msgs.msg import GoalStatusArray
from geometry_msgs.msg import PoseStamped, PoseWithCovarianceStamped, Twist
from nav2_msgs.action import NavigateThroughPoses, NavigateToPose, Spin
from nav2_msgs.srv import LoadMap
from rclpy.action import ActionClient
from rclpy.executors import SingleThreadedExecutor
from rclpy.qos import DurabilityPolicy, QoSProfile
from std_srvs.srv import Trigger

rclpy.init(args=['x', '--ros-args', '--log-level', 'fatal', '--disable-rosout-logs', '--disable-external-lib-logs'])
node = rclpy.create_node('nav_person', start_parameter_services=False)
pose_pub = node.create_publisher(PoseWithCovarianceStamped, '/initialpose', 1)
speeds = {'teleop': [node.create_publisher(Twist, '/cmd_vel_teleop', 1), None, 20.0], 'speed': [node.create_publisher(Twist, '/cmd_vel', 1), None, 20.0]}
actions = {'go': ActionClient(node, NavigateToPose, '/navigate_to_pose'), 'through': ActionClient(node, NavigateThroughPoses, '/navigate_through_poses'),
           'spin': ActionClient(node, Spin, '/spin')}
up, load = node.create_client(Trigger, '/lifecycle_manager_navigation/is_active'), node.create_client(LoadMap, '/map_server/load_map')
goals, results, known, corrected = {}, {}, {}, []
asked, why_not = [], [None]  # the speeds of Nav2 behind which the limiter comes; why the last goal was not taken


def follow(name):
    def on_status(m):
        now = time.monotonic()
        for s in m.status_list:
            i = bytes(s.goal_info.goal_id.uuid).hex()
            known.setdefault(name, {}).setdefault(i, []).append((now, s.status))
    node.create_subscription(GoalStatusArray, f'/{name}/_action/status', on_status, QoSProfile(depth=10, durability=DurabilityPolicy.TRANSIENT_LOCAL))


for name in ('navigate_to_pose', 'follow_path'):
    follow(name)


def on_corrected(m):
    now, p = time.monotonic(), m.pose.pose
    corrected.append((now, now - time.time() + m.header.stamp.sec + m.header.stamp.nanosec / 1e9, p.position.x, p.position.y, 2 * math.atan2(p.orientation.z, p.orientation.w)))


node.create_subscription(PoseWithCovarianceStamped, '/amcl_pose', on_corrected, QoSProfile(depth=10, durability=DurabilityPolicy.TRANSIENT_LOCAL))
node.create_subscription(Twist, '/cmd_vel', lambda m: asked.append((time.monotonic(), bool(m.linear.x or m.linear.y or m.angular.z))), 10)


def wait(future, seconds=8.0):
    done = threading.Event()
    future.add_done_callback(lambda _: done.set())
    return future.result() if done.wait(seconds) else None


def stamped(at):
    p = PoseStamped()
    p.header.frame_id = 'map'
    p.pose.position.x, p.pose.position.y = map(float, at[:2])
    p.pose.orientation.z, p.pose.orientation.w = math.sin(at[2] / 2), math.cos(at[2] / 2)
    return p


def answer(m):
    do = m['do']
    if do == 'initialpose':
        p = PoseWithCovarianceStamped()
        p.header.frame_id, p.pose.pose = 'map', stamped(m['at']).pose
        p.pose.covariance[0] = p.pose.covariance[7] = p.pose.covariance[35] = 0.05
        pose_pub.publish(p)
    elif do == 'map':
        r = wait(load.call_async(LoadMap.Request(map_url=m['yaml'])))
        return r.result if r else None
    elif do == 'up':
        r = wait(up.call_async(Trigger.Request()), 2.0) if up.service_is_ready() else None
        return bool(r and r.success)
    elif do in actions:
        goal = {'go': lambda: NavigateToPose.Goal(pose=stamped(m['to'])), 'through': lambda: NavigateThroughPoses.Goal(poses=[stamped(p) for p in m['to']]),
                'spin': lambda: Spin.Goal(target_yaw=float(m['to']))}[do]()
        if do == 'spin':
            goal.time_allowance.sec = 20
        why_not[0] = None
        if not actions[do].wait_for_server(8.0):
            why_not[0] = 'this client does not see the server of Nav2'
            return None
        handle = wait(actions[do].send_goal_async(goal))
        if not handle or not handle.accepted:
            why_not[0] = 'Nav2 rejected it' if handle else 'Nav2 did not answer in 8 s'
            return None
        i = bytes(handle.goal_id.uuid).hex()
        goals[i] = handle
        handle.get_result_async().add_done_callback(lambda f: results.__setitem__(i, f.result().status))
        return i
    elif do == 'why_not':
        return why_not[0]
    elif do == 'asked':
        return [a for a in asked if a[0] >= m['since']]
    elif do == 'corrected':
        return corrected[-200:]
    elif do == 'result':
        return results.get(m['id'])
    elif do == 'cancel':
        return bool(wait(goals[m['id']].cancel_goal_async()))
    elif do in speeds:
        speeds[do][1:] = m['v'], m.get('hz', 20.0)
    elif do == 'status':
        return known.get(m['action'], {})
    return time.monotonic()


def drive(name):
    while True:
        pub, v, hz = speeds[name]
        if v is not None:
            t = Twist()
            t.linear.x = float(v)
            pub.publish(t)
        time.sleep(1 / hz)


executor = SingleThreadedExecutor()
executor.add_node(node)
threading.Thread(target=executor.spin, daemon=True).start()
for name in speeds:
    threading.Thread(target=drive, args=[name], daemon=True).start()
print('ready', flush=True)
for line in sys.stdin:
    try:
        said = answer(json.loads(line))
    except Exception as e:  # noqa: BLE001 (a test program: say it and go on)
        said = {'error': repr(e)}
    print(json.dumps(said), flush=True)
os._exit(0)
