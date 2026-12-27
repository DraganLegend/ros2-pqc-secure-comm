"""ROS side of ai-gate. Each verb runs in its own process, under one identity (see ros_run), and prints one line of JSON."""
import contextlib, json, math, os, signal, socket, sys, threading, time
from collections import deque

import rclpy
from rclpy.executors import SingleThreadedExecutor
from rclpy.qos import qos_profile_sensor_data
from rosidl_runtime_py.utilities import get_message

CANARY = '/ai_gate_canary'
MESSAGES = 100  # per second, that the entrance takes from all its clients


def node(name):
    rclpy.init(args=['x', '--ros-args', '--log-level', 'fatal', '--disable-rosout-logs', '--disable-external-lib-logs',
                     *(['-r', '/parameter_events:=/agent/parameter_events'] if name == 'rosbridge_websocket' else [])])
    return rclpy.create_node(name, start_parameter_services=False)


def spin(n, seconds, until=lambda: False):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not until():
        rclpy.spin_once(n, timeout_sec=0.02)
    return until()


def settle(n, look):
    """Returns look() once it has not changed for 5 s, or after 30 s. Nodes find each other in steps up to 3 s apart: the first look misses some."""
    seen, since, end = look(), time.monotonic(), time.monotonic() + 30
    while time.monotonic() < min(since + 5, end):
        spin(n, 0.1)
        now = look()
        if now != seen:
            seen, since = now, time.monotonic()
    return seen


def endpoints(infos):
    return sorted((i.node_namespace.rstrip('/') + '/' + i.node_name, i.topic_type) for i in infos)


def graph(wait_for, seconds, *topics):
    """Who publishes and who subscribes. Waits at most SECONDS until every topic has one of WAIT_FOR (subscribers or publishers)."""
    n = node('ai_gate_check')
    spin(n, float(seconds), lambda: all(getattr(n, 'count_' + wait_for)(t) for t in topics))
    return settle(n, lambda: {t: {'subscribers': endpoints(n.get_subscriptions_info_by_topic(t)),
                                  'publishers': endpoints(n.get_publishers_info_by_topic(t))} for t in topics})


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
    return {'canary': canary_seen, 'visible': settle(n, lambda: [t for t in topics if n.count_subscribers(t) or n.count_publishers(t)])}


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


def interlock(*args):
    """The command line of mcm-agent-interlock, unchanged, but on the single-threaded executor of rclpy.

    The interlock asks for the multi-threaded one, which it needs for actions; the gate has none. On fresh installations of
    December 2026 that one used 50 to 90% of a CPU core and delayed the stop from 0.5 s to as much as 1.1 s.
    """
    import rclpy.executors
    rclpy.executors.MultiThreadedExecutor = lambda num_threads=None: SingleThreadedExecutor()
    from agent_interlock.cli import main
    sys.exit(main(list(args)))


def entrance(server, *args):
    """rosbridge, unchanged, but it cuts the connection when its clients together send more than MESSAGES per second.

    An AI needs about ten; more than that is a fault, and is not worth the load.
    """
    import runpy
    from rosbridge_server.websocket_handler import RosbridgeWebSocket
    recent, on_message = deque(maxlen=MESSAGES), RosbridgeWebSocket.on_message

    def limited(self, message):
        now = time.monotonic()
        if len(recent) == MESSAGES and now - recent[0] < 1:
            self.ws_connection.stream.close()  # at once, with everything that waits in it
            return
        recent.append(now)
        on_message(self, message)
    RosbridgeWebSocket.on_message = limited
    if core := os.environ.get('AI_GATE_CORE'):
        say_here(core)
    sys.argv = [server, *args]
    runpy.run_path(server, run_name='__main__')
    sys.exit()


def say_here(path):
    """Tells the navigation core twice a second that the loop that serves the clients runs. When that ends, the AI cannot say stop any more."""
    from tornado.httpserver import HTTPServer
    from tornado.ioloop import PeriodicCallback
    add_sockets, s = HTTPServer.add_sockets, socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    s.setblocking(False)

    def here():
        with contextlib.suppress(OSError):  # the core is not there, or does not read
            s.sendto(b'here', path)

    def and_say_here(self, sockets):
        add_sockets(self, sockets)
        self.here = PeriodicCallback(here, 500)
        self.here.start()
    HTTPServer.add_sockets = and_say_here


def base_test(cmd_vel, teleop, base_cmd_vel, stamped, odom, speed, max_stop, limiter):
    """Drives the base slowly through the limiter, freezes the limiter, and measures from the odometry whether the base stops by itself.
    The commands to the limiter go on meanwhile."""
    from nav_msgs.msg import Odometry
    speed, max_stop, limiter = float(speed), float(max_stop), int(limiter)
    n = node('ai_gate_base_test')
    kind, make = twist(stamped == 'true')
    track, heard, direct = [], [], []  # (time, x, y); times of commands of others to the limiter; times of all commands to the base

    def on_odom(m):
        p = m.pose.pose.position
        track.append((time.monotonic(), p.x, p.y))
    n.create_subscription(Odometry, odom, on_odom, qos_profile_sensor_data)
    for topic in (cmd_vel, teleop):
        n.create_subscription(kind, topic, lambda _: heard.append(time.monotonic()), qos_profile_sensor_data)
    n.create_subscription(kind, base_cmd_vel, lambda _: direct.append(time.monotonic()), qos_profile_sensor_data)
    pub = n.create_publisher(kind, cmd_vel, 1)
    executor = SingleThreadedExecutor()
    executor.add_node(n)
    threading.Thread(target=executor.spin, daemon=True).start()

    def wait(seconds, until=lambda: False):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not until():
            time.sleep(0.02)
        return until()

    def moved(start, end):
        """Metres between two times, or None if the odometry has a gap of more than 0.5 s in between."""
        t = [p for p in list(track) if start <= p[0] <= end]
        times = [start, *(p[0] for p in t), end]
        if len(t) < 2 or max(b - a for a, b in zip(times, times[1:])) > 0.5:
            return None
        return math.dist(t[0][1:], t[-1][1:])

    def command(x, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            pub.publish(make(n, x))
            time.sleep(0.05)
        return time.monotonic()

    def fail(why, **more):
        return {'ok': False, 'why': why, **more}
    gap = f'the odometry on {odom} has gaps of more than 0.5 s, or does not arrive; cannot tell whether the base stops'
    try:
        if not wait(10, lambda: pub.get_subscription_count() > 0 and direct):
            return fail(f'the limiter does not listen on {cmd_vel}, or does not send on {base_cmd_vel}')
        if not wait(10, lambda: len(track) > 5):
            return fail(gap)
        heard.clear()
        t = time.monotonic()
        wait(1.5)
        before = moved(t, time.monotonic())
        if before is None:
            return fail(gap)
        if before > 0.2 * speed:
            return fail('the base is already moving')
        if heard:
            return fail(f'another node is publishing on {cmd_vel} or {teleop}; stop it first, or the result means nothing')
        silent = command(speed, 2)
        os.kill(limiter, signal.SIGSTOP)
        driven = moved(silent - 1, silent)
        if driven is None:
            return fail(gap)
        if driven < 0.3 * speed:
            return fail(f'the base did not follow the command ({driven:.3f} m/s in the odometry)')
        end = command(speed, max_stop + 1)
        if moved(silent, end) is None:
            return fail(gap)
        if any(t > silent + 0.3 for t in list(direct)):
            return fail(f'the limiter was frozen, but another node published on {base_cmd_vel}; the result means nothing')
        after = [p for p in list(track) if silent <= p[0] <= end]
        last = max((p[0] for p in after if math.dist(p[1:], after[-1][1:]) > 0.03 * speed), default=silent)
        if last - silent > max_stop:
            return fail(f'the base keeps moving without commands (limit {max_stop} s). If the limiter or this computer fails, nothing '
                        'stops the robot. Set a command timeout in the base driver or controller.')
        return {'ok': True, 'stop_s': round(last - silent, 2), 'speed': round(driven, 3)}
    finally:
        try:
            command(0, 0.2)
        finally:
            os.kill(limiter, signal.SIGCONT)  # it drops what it knows and sends zeros
        command(0, 0.5)


if __name__ == '__main__':
    verbs = {f.__name__: f for f in (graph, canary, stranger, listen, may_publish, interlock, entrance, base_test)}
    print(json.dumps(verbs[sys.argv[1]](*sys.argv[2:])), flush=True)
    os._exit(0)  # DDS Security participants can take seconds to shut down
