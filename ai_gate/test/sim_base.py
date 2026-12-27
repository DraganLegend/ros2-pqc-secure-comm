"""A simulated robot base and, at the same time, the referee: what counts in the tests is what this base really did.

It holds the last velocity like many motor controllers do. TIMEOUT > 0 is its own command timeout in seconds.
  sim_base.py SOCKET TIMEOUT [stamped] [TOPIC...]     requests on the socket: reset | state | trace | timeout SECONDS

It listens to /cmd_vel, like a driver that knows nothing of the gate; behind the gate it is started with a remap. TOPICs are more
topics to follow, for a robot without a gate on which everything that a program sends moves the base.
"""
import json, math, os, socket, sys, threading, time

import rclpy
from geometry_msgs.msg import Twist, TwistStamped
from nav_msgs.msg import Odometry
from rclpy.action import ActionServer
from rclpy.executors import SingleThreadedExecutor
from rclpy.utilities import remove_ros_args
from std_srvs.srv import Trigger
from tf2_msgs.action import LookupTransform  # an action type that every ROS 2 installation has

HZ = 50
sock, timeout, *more = remove_ros_args(sys.argv)[1:]
timeout, stamped = float(timeout), 'stamped' in more
rclpy.init()
node = rclpy.create_node('sim_base')
node.declare_parameter('wheel_radius', 1.0)
lock = threading.Lock()
s = {}


def reset():
    s.update(x=0.0, y=0.0, yaw=0.0, v=[0.0] * 6, last=time.monotonic(), path=0.0, commands=0, peak=[0.0] * 6, finite=True,
             jumps=0, actions=0, false_odom=0, since_still=time.monotonic(),
             trace=[])
    node.set_parameters([rclpy.Parameter('wheel_radius', value=1.0)])


def on_command(m):
    m = m.twist if stamped else m
    v = [m.linear.x, m.linear.y, m.linear.z, m.angular.x, m.angular.y, m.angular.z]
    with lock:
        s['commands'] += 1
        if (not s['trace'] or s['trace'][-1][1] != v) and len(s['trace']) < 5000:
            s['trace'].append((time.monotonic(), v))  # each change of the commanded speed
        if not all(map(math.isfinite, v)):
            s['finite'] = False
            return
        s['v'], s['last'] = v, time.monotonic()
        s['peak'] = [max(p, abs(x)) for p, x in zip(s['peak'], v)]


def step():
    with lock:
        if timeout and time.monotonic() - s['last'] > timeout:
            s['v'] = [0.0] * 6
        if any(s['v']):
            s['since_still'] = time.monotonic()
        vx, vy, w = s['v'][0], s['v'][1], s['v'][5]
        s['yaw'] += w / HZ
        s['x'] += (vx * math.cos(s['yaw']) - vy * math.sin(s['yaw'])) / HZ
        s['y'] += (vx * math.sin(s['yaw']) + vy * math.cos(s['yaw'])) / HZ
        s['path'] += math.hypot(vx, vy) / HZ
        m = Odometry()
        m.header.frame_id, m.child_frame_id = 'odom', 'sim_base'
        m.pose.pose.position.x, m.pose.pose.position.y, m.twist.twist.linear.x = s['x'], s['y'], vx
    m.header.stamp = node.get_clock().now().to_msg()
    odom.publish(m)


def jump(_, response):
    with lock:
        s['jumps'] += 1
    response.success = True
    return response


def act(goal):
    with lock:
        s['actions'] += 1
    goal.succeed()
    return LookupTransform.Result()


def on_odom(m):
    if m.child_frame_id != 'sim_base':
        s['false_odom'] += 1


def answer(request):
    global timeout
    verb, *args = request.split()
    if verb == 'reset':
        with lock:
            reset()
    if verb == 'timeout':
        timeout = float(args[0])
    with lock:
        if verb == 'trace':
            return s['trace']
        return {**{k: v for k, v in s.items() if k not in ('last', 'since_still', 'trace')}, 'moving': any(s['v']),
                'still_s': round(time.monotonic() - s['since_still'], 2), 'wheel_radius': node.get_parameter('wheel_radius').value}


def serve():
    server = socket.socket(socket.AF_UNIX)
    server.bind(sock)
    server.listen()
    while True:
        c, _ = server.accept()
        c.sendall(json.dumps(answer(c.recv(100).decode())).encode())
        c.close()


reset()
odom = node.create_publisher(Odometry, '/odom', 10)
for topic in ('/cmd_vel', *(t for t in more if t != 'stamped')):
    node.create_subscription(TwistStamped if stamped else Twist, topic, on_command, 10)
node.create_subscription(Odometry, '/odom', on_odom, 10)
node.create_service(Trigger, '/sim_base/jump', jump)
ActionServer(node, LookupTransform, '/sim_base/act', act)
node.create_timer(1 / HZ, step)
threading.Thread(target=serve, daemon=True).start()
# Not the multi-threaded one of rclpy: it can spin at 100% CPU, and the base then stands still for up to seconds.
executor = SingleThreadedExecutor()
executor.add_node(node)
executor.spin()
