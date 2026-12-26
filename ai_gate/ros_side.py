"""ROS side of ai-gate. Each verb runs in its own process, under one identity (see ros_run), and prints one line of JSON."""
import json, math, os, sys, time

import rclpy
from rclpy.qos import qos_profile_sensor_data
from rosidl_runtime_py.utilities import get_message

CANARY = '/ai_gate_canary'


def node(name):
    rclpy.init(args=['x', '--ros-args', '--log-level', 'fatal', '--disable-rosout-logs', '--disable-external-lib-logs',
                     *(['-r', '/parameter_events:=/agent/parameter_events'] if name == 'rosbridge_websocket' else [])])
    return rclpy.create_node(name, start_parameter_services=False)


def spin(n, seconds, until=lambda: False):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not until():
        rclpy.spin_once(n, timeout_sec=0.02)
    return until()


def endpoints(infos):
    return sorted({(i.node_namespace.rstrip('/') + '/' + i.node_name, i.topic_type) for i in infos})


def graph(wait_for, seconds, *topics):
    """Who publishes and who subscribes. Waits at most SECONDS until every topic has one of WAIT_FOR (subscribers or publishers)."""
    n = node('ai_gate_check')
    spin(n, float(seconds), lambda: all(getattr(n, 'count_' + wait_for)(t) for t in topics))
    spin(n, 1.5)
    return {t: {'subscribers': endpoints(n.get_subscriptions_info_by_topic(t)),
                'publishers': endpoints(n.get_publishers_info_by_topic(t))} for t in topics}


def canary(seconds):
    from std_msgs.msg import Empty
    n = node('ai_gate_canary')
    n.create_subscription(Empty, CANARY, lambda _: None, 1)
    spin(n, float(seconds))
    return {}


def stranger(seconds, *topics):
    """Which of these topics can a node without keys see? The canary shows that it can see anything at all."""
    n = node('ai_gate_stranger')
    canary_seen = spin(n, float(seconds), lambda: n.count_subscribers(CANARY) > 0)
    spin(n, 3)
    return {'canary': canary_seen, 'visible': [t for t in topics if n.count_subscribers(t) or n.count_publishers(t)]}


def listen(seconds, name, topic, type_):
    n, got = node(name), []
    n.create_subscription(get_message(type_), topic, got.append, qos_profile_sensor_data)
    return {'received': spin(n, float(seconds), lambda: bool(got))}


def may_publish(name, *topics):
    """Does DDS Security let this identity create a writer?"""
    from geometry_msgs.msg import Twist
    n, out = node(name), {}
    for t in topics:
        try:
            n.create_publisher(Twist, t, 1)
            out[t] = True
        except Exception:
            out[t] = False
    return out


def twist(stamped):
    from geometry_msgs.msg import Twist, TwistStamped
    kind = TwistStamped if stamped else Twist

    def make(n, x=0.0):
        m = kind()
        if stamped:
            m.header.stamp = n.get_clock().now().to_msg()
        (m.twist if stamped else m).linear.x = float(x)
        return m
    return kind, make


def stop(cmd_vel, stamped):
    """Zero velocity for one second. The service manager runs this after the interlock has ended, for whatever reason."""
    n = node('agent_interlock')
    kind, make = twist(stamped == 'true')
    pub = n.create_publisher(kind, cmd_vel, 1)
    spin(n, 3, lambda: pub.get_subscription_count() > 0)
    end = time.monotonic() + 1
    while time.monotonic() < end:
        pub.publish(make(n))
        spin(n, 0.05)
    return {'subscribers': pub.get_subscription_count()}


def base_test(cmd_vel, stamped, odom, speed, max_stop):
    """Drives the base slowly, goes silent, and measures from the odometry whether the base stops by itself."""
    from nav_msgs.msg import Odometry
    speed, max_stop = float(speed), float(max_stop)
    n = node('ai_gate_base_test')
    kind, make = twist(stamped == 'true')
    track, heard = [], []

    def on_odom(m):
        p = m.pose.pose.position
        track.append((time.monotonic(), p.x, p.y))
    n.create_subscription(Odometry, odom, on_odom, qos_profile_sensor_data)
    n.create_subscription(kind, cmd_vel, lambda _: heard.append(time.monotonic()), 50)
    pub = n.create_publisher(kind, cmd_vel, 1)

    def moving():
        """Speed from the poses of the last 0.3 s. None without fresh odometry."""
        now = time.monotonic()
        last = [p for p in track if p[0] > now - 0.3]
        if len(last) < 2 or last[-1][0] - last[0][0] < 0.05:
            return None
        return math.hypot(last[-1][1] - last[0][1], last[-1][2] - last[0][2]) / (last[-1][0] - last[0][0])

    def fail(why, **more):
        return {'ok': False, 'why': why, **more}
    try:
        if not spin(n, 10, lambda: pub.get_subscription_count() > 0):
            return fail(f'nothing listens on {cmd_vel}')
        if not spin(n, 10, lambda: moving() is not None):
            return fail(f'no odometry on {odom}, or slower than 10 Hz')
        if moving() > 0.2 * speed:
            return fail('the base is already moving')
        heard.clear()
        spin(n, 1)
        if heard:
            return fail(f'another node is publishing on {cmd_vel}; stop it first, or the result means nothing')
        end, fastest = time.monotonic() + 2, 0.0
        while time.monotonic() < end:
            pub.publish(make(n, speed))
            spin(n, 0.05)
            fastest = max(fastest, moving() or 0)
        if fastest < 0.3 * speed:
            return fail(f'the base did not follow the command ({fastest:.3f} m/s in the odometry)')
        silent, still = time.monotonic(), None
        while time.monotonic() < silent + max_stop + 1:
            spin(n, 0.02)
            v = moving()
            if v is None:
                return fail(f'the odometry stopped arriving on {odom}; cannot tell whether the base stopped')
            if v < 0.1 * speed:
                still = still or time.monotonic()
                if time.monotonic() - still > 0.5:
                    break
            else:
                still = None
        spin(n, 0.2)
        if any(t > silent + 0.2 for t in heard):
            return fail(f'another node published on {cmd_vel} during the test; the result means nothing')
        if still is None or still - silent > max_stop:
            return fail(f'the base keeps moving without commands (limit {max_stop} s). If the interlock or this computer fails, nothing '
                        'stops the robot. Set a command timeout in the base driver or controller.')
        return {'ok': True, 'stop_s': round(still - silent, 2), 'speed': round(fastest, 3)}
    finally:
        end = time.monotonic() + 0.5
        while time.monotonic() < end:
            pub.publish(make(n))
            spin(n, 0.05)


if __name__ == '__main__':
    verbs = {f.__name__: f for f in (graph, canary, stranger, listen, may_publish, stop, base_test)}
    print(json.dumps(verbs[sys.argv[1]](*sys.argv[2:])), flush=True)
    os._exit(0)  # DDS Security participants can take seconds to shut down
