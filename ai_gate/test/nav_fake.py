"""Stands in for Nav2 where a test needs answers that the real one gives only by chance:  nav_fake.py SOCKET

It has the services and status topics that the core uses, and drives with 0.3 m/s straight ahead while a goal is active. Requests are JSON:
  {"do": "set", ...}: "goal": "accept" | "reject" | "silent" (does not take it) | "mute" (takes it, but no answer and no status)
                      "lose": N = that many questions to cancel get lost     "late": seconds until a cancel is done and answered
                      "stubborn": true = answers, but does not stop
  {"do": "state"}: all goals as they arrived, cancels with their times, and the settings
"""
import json, os, socket, sys, threading, time

import rclpy
from action_msgs.msg import GoalInfo, GoalStatus, GoalStatusArray
from action_msgs.srv import CancelGoal
from geometry_msgs.msg import Twist
from nav2_msgs.action import NavigateToPose
from rclpy.qos import DurabilityPolicy, QoSProfile
from rosidl_runtime_py.convert import message_to_ordereddict
from std_srvs.srv import Trigger

PARTS = ('navigate_to_pose', 'follow_path', 'spin', 'backup', 'drive_on_heading', 'navigate_through_poses', 'follow_waypoints', 'dock_robot', 'undock_robot')
rclpy.init(args=['x', '--ros-args', '--log-level', 'fatal', '--disable-rosout-logs', '--disable-external-lib-logs'])
node = rclpy.create_node('nav_fake', start_parameter_services=False)
latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
status = {a: node.create_publisher(GoalStatusArray, f'/{a}/_action/status', latched) for a in PARTS}
speed = node.create_publisher(Twist, '/cmd_vel', 1)
how = {'goal': 'accept', 'lose': 0, 'late': 0.0, 'stubborn': False}
goals, states, cancels, jobs = [], {}, [], []  # jobs: (when, id) of goals to end


def tell():
    m = GoalStatusArray()
    for i, s in states.items():
        m.status_list.append(GoalStatus(goal_info=GoalInfo(), status=s))
        m.status_list[-1].goal_info.goal_id.uuid = list(bytes.fromhex(i))
    status['navigate_to_pose'].publish(m)


def on_goal(q, a):
    i = bytes(q.goal_id.uuid).hex()
    goals.append({'id': i, 'goal': message_to_ordereddict(q.goal)})
    a.accepted = how['goal'] == 'accept'
    if how['goal'] in ('accept', 'mute'):
        states[i] = 2
    if how['goal'] == 'accept':
        tell()
    return a


def on_cancel(q, a):
    i = bytes(q.goal_info.goal_id.uuid).hex()
    known = states.get(i)
    cancels.append({'id': i, 'time': time.monotonic(), 'known': known})
    if known is None:
        a.return_code = 2
    elif known > 3:
        a.return_code = 3
    elif not how['stubborn']:
        a.goals_canceling = [q.goal_info]
        if i not in [j for _, j in jobs]:
            jobs.append((time.monotonic() + how['late'], i))
    return a


# The answers have to get lost or be late, so they are taken and sent by hand.
goal_service = node.create_service(NavigateToPose.Impl.SendGoalService, '/navigate_to_pose/_action/send_goal', on_goal)
cancel_service = node.create_service(CancelGoal, '/navigate_to_pose/_action/cancel_goal', on_cancel)
up = node.create_service(Trigger, '/lifecycle_manager_navigation/is_active', None)
waiting = []


def serve():
    s = socket.socket(socket.AF_UNIX)
    s.bind(sys.argv[1])
    s.listen()
    while True:
        c, _ = s.accept()
        with c:
            m = json.loads(c.makefile().readline())
            if m.pop('do') == 'set':
                how.update(m)
            c.sendall(json.dumps({'goals': goals, 'cancels': cancels, 'states': states, 'how': how}).encode())


threading.Thread(target=serve, daemon=True).start()
print('ready', flush=True)
while True:
    for service, kind, use in ((goal_service, NavigateToPose.Impl.SendGoalService, on_goal), (cancel_service, CancelGoal, on_cancel), (up, Trigger, None)):
        while (got := service.handle.service_take_request(kind.Request)) and got[1] is not None:
            (request, header), answer = got, kind.Response()
            if service is cancel_service and how['lose'] > 0:
                how['lose'] -= 1
                cancels.append({'time': time.monotonic(), 'lost': True})
                continue
            if service is up:
                answer.success = True
            elif use(request, answer) and (service is goal_service and how['goal'] in ('silent', 'mute')):
                continue
            waiting.append((time.monotonic() + (how['late'] if service is cancel_service else 0), service, answer, header))
    for item in [w for w in waiting if w[0] <= time.monotonic()]:
        waiting.remove(item)
        item[1].handle.service_send_response(item[2], item[3].request_id)
    for job in [j for j in jobs if j[0] <= time.monotonic()]:
        jobs.remove(job)
        states[job[1]] = 5
        tell()
    if any(s <= 3 for s in states.values()):
        m = Twist()
        m.linear.x = 0.3
        speed.publish(m)
    time.sleep(0.05)
