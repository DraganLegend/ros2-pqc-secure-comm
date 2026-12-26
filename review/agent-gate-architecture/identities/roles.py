"""One small ROS program per role, for check.sh. The first argument is the identity, which is also the name of the node."""
import builtins, functools, os, sys, time, uuid
from collections import Counter

import rclpy
from action_msgs.msg import GoalStatusArray
from action_msgs.srv import CancelGoal
from geometry_msgs.msg import Twist
from rclpy.action import ActionClient, ActionServer, CancelResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.qos import DurabilityPolicy, QoSProfile
from tf2_msgs.action import LookupTransform  # any action type does; nav2_msgs is not in this image
from unique_identifier_msgs.msg import UUID

GOAL = '/navigate_to_pose'
STATUS = {1: 'accepted', 2: 'executing', 3: 'canceling', 4: 'succeeded', 5: 'canceled', 6: 'aborted'}
role, what, *args = sys.argv[1:]
print = functools.partial(builtins.print, file=open(3, 'w', buffering=1))  # see check.sh


def goal_id(n):
    return UUID(uuid=list(uuid.UUID(int=int(n)).bytes))


def number(i):
    return uuid.UUID(bytes=bytes(i.uuid)).int


def spin(seconds, until=lambda: False):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not until():
        rclpy.spin_once(node, timeout_sec=0.05)
    return until()


def say(topic, speed):
    pub, m = node.create_publisher(Twist, topic, 10), Twist()
    m.linear.x = float(speed)
    start = time.monotonic()
    spin(10, pub.get_subscription_count)  # a new process with SROS2 needs 0.4 s, sometimes several
    met, end = time.monotonic() - start, time.monotonic() + 2
    while time.monotonic() < end:
        pub.publish(m)
        spin(0.05)
    print(f'{role} sends {speed} on {topic}, connected after {met:.2f} s')


def connect(seconds):
    """How long a new process needs until the base hears it, again and again."""
    pub, start = node.create_publisher(Twist, '/base/cmd_vel', 10), time.monotonic()
    spin(25, pub.get_subscription_count)
    print(f'{time.monotonic() - start:.2f}', end=' ')


def base(seconds):
    got = Counter()
    for t in ('/base/cmd_vel', '/cmd_vel'):
        node.create_subscription(Twist, t, lambda m, t=t: got.update([f'{m.linear.x:g} on {t}']), 10)
    spin(float(seconds))
    print('received:', ', '.join(f'{k} ({n} times)' for k, n in sorted(got.items())))


def navigation(seconds):
    def execute(handle):
        start = time.monotonic()
        while time.monotonic() < start + 60 and not handle.is_cancel_requested:
            time.sleep(0.02)
        handle.canceled()
        return LookupTransform.Result()
    ActionServer(node, LookupTransform, GOAL, execute, cancel_callback=lambda _: CancelResponse.ACCEPT, callback_group=ReentrantCallbackGroup())
    ex = MultiThreadedExecutor(8)
    ex.add_node(node)
    end = time.monotonic() + float(seconds)
    while time.monotonic() < end:
        ex.spin_once(timeout_sec=0.1)
    print('navigation ends')
    os._exit(0)


def send(n):
    client = ActionClient(node, LookupTransform, GOAL)
    if not client.wait_for_server(5):
        return print(f'{role} finds no server for goal {n}')
    sent = client.send_goal_async(LookupTransform.Goal(), goal_uuid=goal_id(n))
    ok = spin(5, sent.done) and sent.result().accepted
    print(f'{role} sends goal {n}:', 'accepted' if ok else 'not accepted')
    spin(60 if role == 'core' else 1)


def look():
    seen = {}
    node.create_subscription(GoalStatusArray, GOAL + '/_action/status',
                             lambda m: seen.update({number(s.goal_info.goal_id): STATUS.get(s.status) for s in m.status_list}),
                             QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
    start = time.monotonic()
    spin(10, lambda: seen)
    print(f'{role} (new process) sees after {time.monotonic() - start:.2f} s:', seen or 'nothing')


def cancel(n):
    client = node.create_client(CancelGoal, GOAL + '/_action/cancel_goal')
    if not client.wait_for_service(5):
        return print(f'{role} cannot cancel')
    request = CancelGoal.Request()
    request.goal_info.goal_id = goal_id(n)
    start = time.monotonic()
    answer = client.call_async(request)
    done = spin(5, answer.done)
    print(f'{role} (new process) cancels {n}:', f'{[number(g.goal_id) for g in answer.result().goals_canceling]} after {time.monotonic() - start:.3f} s' if done else 'no answer')


rclpy.init()
node = rclpy.create_node(role)
try:
    globals()[what](*args)
except Exception as e:  # noqa: BLE001 - a refusal is a result here
    print(f'{role} {what} {" ".join(args)}: refused ({type(e).__name__}: {str(e).splitlines()[0][:70]})')
