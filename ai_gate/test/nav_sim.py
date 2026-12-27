"""A simulated robot with wheels, odometry and laser for the tests of the navigation core, which can be made to fail. And the referee: what
counts is where this robot really was, not what odometry or localisation say.

  nav_sim.py SOCKET X Y YAW [truth]        "truth": it also is the localisation (map->odom and /amcl_pose), in place of AMCL

It listens to /cmd_vel; behind the gate it is started with a remap. Requests on the socket are one JSON object each:
  {"do": "state"}      {"do": "track", "since": T}: [[time, x, y, yaw, speed] ...]      {"do": "commands", "since": T}: [[time, vx, wz] ...]
  {"do": "set", NAME: VALUE ...}: see DEFAULT      {"do": "push", "by": [dx, dy, dyaw]}: moves the robot, and nothing notices
  {"do": "jump", "by": [dx, dy, dyaw]}: the localisation jumps ("truth" only)      {"do": "home"}: it is right again      {"do": "odom_reset"}: as after a restart of the driver
Times are CLOCK_MONOTONIC.
"""
import json, math, os, socket, sys, threading, time

import numpy as np
import rclpy
from geometry_msgs.msg import PoseWithCovarianceStamped, TransformStamped, Twist
from nav_msgs.msg import OccupancyGrid, Odometry
from rclpy.duration import Duration
from rclpy.executors import SingleThreadedExecutor
from rclpy.qos import DurabilityPolicy, QoSProfile, qos_profile_sensor_data
from rclpy.utilities import remove_ros_args
from sensor_msgs.msg import LaserScan
from tf2_msgs.msg import TFMessage

HZ, SCAN_HZ, RAYS, FAR = 50, 10, 180, 10.0
DEFAULT = {
    'timeout': 0.5,        # s: the base stops by itself this long after the last command; 0 = never
    'accel': 1.0, 'brake': 0.5, 'spin': 3.0,   # m/s^2, m/s^2, rad/s^2: it has mass
    'lag': 0.0,            # s: a command has its effect only then
    'follow': 1.0,         # the part of the commanded speed that the wheels reach. Above 1: it is faster than it was told
    'slip': 0.0,           # the part of the movement of the wheels that the robot does not make
    'odom_freeze': False, 'odom_stop': False,  # the wheel sensors hang; the driver sends nothing
    'odom_speed': None,    # the speed that the odometry reports, whatever the wheels do
    'scan': 'on',          # on, stop, freeze
    'loc': 'on',           # on, stop (no new position), freeze (the old position with new times), origin, stale (no correction any more)
    'loc_drift': 0.0,      # m/s to the side while it drives
}


def heading(q):
    return math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z))


def turned(q, yaw):
    q.z, q.w = math.sin(yaw / 2), math.cos(yaw / 2)


def add(a, b):
    """The pose b, seen from a."""
    c, s = math.cos(a[2]), math.sin(a[2])
    return [a[0] + c * b[0] - s * b[1], a[1] + s * b[0] + c * b[1], a[2] + b[2]]


def shift(world, local):
    """The transform that puts `local` at `world`."""
    turn = world[2] - local[2]
    c, s = math.cos(turn), math.sin(turn)
    return [world[0] - c * local[0] + s * local[1], world[1] - s * local[0] - c * local[1], turn]


class Sim:
    def __init__(self, path, start, truth):
        rclpy.init(args=sys.argv)
        self.node, self.lock = rclpy.create_node('nav_sim'), threading.Lock()
        self.set, self.truth, self.localises = dict(DEFAULT), list(start), truth
        self.odom, self.fake, self.v, self.w, self.queue = [0.0] * 3, [0.0] * 3, 0.0, 0.0, []
        self.target, self.heard = (0.0, 0.0), -math.inf
        self.track, self.commands, self.moved = [], [], 0.0
        self.held = self.corrected_at = self.walls = self.old_scan = None
        self.pub_tf, self.pub_odom = self.node.create_publisher(TFMessage, '/tf', 100), self.node.create_publisher(Odometry, '/odom', 10)
        self.pub_scan = self.node.create_publisher(LaserScan, '/scan', qos_profile_sensor_data)
        latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.pub_static = self.node.create_publisher(TFMessage, '/tf_static', latched)
        self.pub_static.publish(TFMessage(transforms=[self.transform(a, b, [0.0] * 3) for a, b in (('base_footprint', 'base_link'), ('base_link', 'base_scan'))]))
        self.pub_pose = self.node.create_publisher(PoseWithCovarianceStamped, '/amcl_pose', latched) if truth else None
        self.node.create_subscription(Twist, '/cmd_vel', self.on_command, 10)
        self.node.create_subscription(OccupancyGrid, '/map', self.on_map, latched)
        self.last = time.monotonic()
        self.node.create_timer(1 / HZ, self.step)
        self.node.create_timer(1 / SCAN_HZ, self.scan)
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(path)
        self.server.listen()
        threading.Thread(target=self.serve, daemon=True).start()

    def now(self, ahead=0.0):
        return (self.node.get_clock().now() + Duration(seconds=ahead)).to_msg()

    def transform(self, parent, child, pose, ahead=0.0):
        t = TransformStamped()
        t.header.stamp, t.header.frame_id, t.child_frame_id = self.now(ahead), parent, child
        t.transform.translation.x, t.transform.translation.y = float(pose[0]), float(pose[1])
        turned(t.transform.rotation, pose[2])
        return t

    def on_command(self, m):
        with self.lock:
            now = time.monotonic()
            self.commands.append((now, m.linear.x, m.angular.z))
            self.queue.append((now + self.set['lag'], m.linear.x, m.angular.z))

    def on_map(self, m):
        if self.walls is None:  # the first one is the real world, whatever the robot is told later
            i = m.info
            self.walls = np.array(m.data, dtype=np.int8).reshape(i.height, i.width) > 50, i.resolution, i.origin.position.x, i.origin.position.y

    def step(self):
        with self.lock:
            now, s = time.monotonic(), self.set
            dt, self.last = min(now - self.last, 0.1), now
            while self.queue and self.queue[0][0] <= now:
                _, *target = self.queue.pop(0)
                self.target, self.heard = target, now
            if s['timeout'] and now - self.heard > s['timeout']:
                self.target = 0.0, 0.0
            v, w = (x * s['follow'] for x in self.target)
            slower = abs(v) < abs(self.v) or v * self.v < 0
            self.v += max(-1, min(1, (v - self.v) / (dt * s['brake' if slower else 'accel']))) * dt * s['brake' if slower else 'accel'] if dt else 0
            self.w += max(-dt * s['spin'], min(dt * s['spin'], w - self.w))
            self.truth = add(self.truth, [self.v * (1 - s['slip']) * dt, 0.0, self.w * dt])
            self.moved += abs(self.v) * (1 - s['slip']) * dt
            if not s['odom_freeze']:
                self.odom = add(self.odom, [self.v * dt, 0.0, self.w * dt])
            self.fake[1] += s['loc_drift'] * dt * (abs(self.v) > 0.01)
            self.track.append((now, *self.truth, self.v, self.moved))
            del self.track[:-30 * 60 * HZ]
            out = [self.transform('odom', 'base_footprint', self.odom)] if not s['odom_stop'] else []
            if self.localises and s['loc'] != 'stop':
                out.append(self.transform('map', 'odom', self.localisation(now), 1.0))  # in the future, like AMCL
            if out:
                self.pub_tf.publish(TFMessage(transforms=out))
            if not s['odom_stop']:
                m = Odometry()
                m.header.stamp, m.header.frame_id, m.child_frame_id = self.now(), 'odom', 'base_footprint'
                m.pose.pose.position.x, m.pose.pose.position.y = self.odom[:2]
                turned(m.pose.pose.orientation, self.odom[2])
                still = s['odom_freeze']
                m.twist.twist.linear.x = float(s['odom_speed'] if s['odom_speed'] is not None else 0.0 if still else self.v)
                m.twist.twist.angular.z = 0.0 if still else self.w
                self.pub_odom.publish(m)

    def localisation(self, now):
        """map->odom so that the robot seems to be where the localisation believes it is."""
        kind = self.set['loc']
        seems = [a + b for a, b in zip(self.truth, self.fake)]
        if kind == 'on':
            self.held = None
        else:
            self.held = self.held or {'freeze': seems, 'origin': [0.0] * 3, 'stale': None}[kind] or shift(seems, self.odom)
        if kind != 'stale' and (not self.corrected_at or math.dist(self.corrected_at[:2], seems[:2]) > 0.25 or abs(self.corrected_at[2] - seems[2]) > 0.2):
            self.corrected_at = seems
            m = PoseWithCovarianceStamped()
            m.header.stamp, m.header.frame_id = self.now(), 'map'
            m.pose.pose.position.x, m.pose.pose.position.y = seems[:2]
            turned(m.pose.pose.orientation, seems[2])
            self.pub_pose.publish(m)
        return self.held if kind == 'stale' else shift(self.held or seems, self.odom)

    def scan(self):
        if self.set['scan'] == 'stop' or self.walls is None:
            return
        m = LaserScan()
        m.header.stamp, m.header.frame_id = self.now(), 'base_scan'
        m.angle_min, m.angle_max, m.angle_increment = -math.pi, math.pi - math.tau / RAYS, math.tau / RAYS
        m.scan_time, m.range_min, m.range_max = 1 / SCAN_HZ, 0.05, FAR
        if self.set['scan'] != 'freeze' or self.old_scan is None:
            wall, cell, x0, y0 = self.walls
            with self.lock:
                x, y, yaw = self.truth
            far = np.arange(0.05, FAR, cell / 2)
            angle = yaw + m.angle_min + np.arange(RAYS) * m.angle_increment
            col = ((x + np.outer(np.cos(angle), far) - x0) / cell).astype(int).clip(0, wall.shape[1] - 1)
            line = ((y + np.outer(np.sin(angle), far) - y0) / cell).astype(int).clip(0, wall.shape[0] - 1)
            hit = wall[line, col]
            self.old_scan = np.where(hit.any(1), far[hit.argmax(1)], np.inf).astype(np.float32).tolist()
        m.ranges = self.old_scan
        self.pub_scan.publish(m)

    def answer(self, m):
        what = m.pop('do')
        with self.lock:
            if what == 'set':
                if set(m) - set(DEFAULT):
                    return {'error': f'unknown: {sorted(set(m) - set(DEFAULT))}'}
                self.set.update(m)
            elif what == 'push':
                self.truth = [a + b for a, b in zip(self.truth, m['by'])]
            elif what == 'jump':
                self.fake = [a + b for a, b in zip(self.fake, m['by'])]
            elif what == 'home':
                self.fake, self.held, self.corrected_at = [0.0] * 3, None, None
            elif what == 'odom_reset':
                self.odom = [0.0] * 3 if math.hypot(*self.odom[:2]) > 1 else [5.0, 5.0, 1.0]  # anywhere else
            elif what == 'track':
                return [p for p in self.track if p[0] >= m['since']]
            elif what == 'commands':
                return [p for p in self.commands if p[0] >= m['since']]
            return {'time': time.monotonic(), 'pose': self.truth, 'v': self.v, 'w': self.w, 'moved': self.moved, 'set': self.set, 'map': self.walls is not None}

    def serve(self):
        while True:
            c, _ = self.server.accept()
            with c:
                try:
                    c.sendall(json.dumps(self.answer(json.loads(c.makefile().readline()))).encode())
                except (OSError, ValueError, LookupError) as e:
                    print('request:', repr(e), flush=True)


if __name__ == '__main__':
    path, x, y, yaw, *more = remove_ros_args(sys.argv)[1:]
    sim = Sim(path, (float(x), float(y), float(yaw)), 'truth' in more)
    executor = SingleThreadedExecutor()
    executor.add_node(sim.node)
    print('ready', flush=True)
    try:
        executor.spin()
    finally:
        os._exit(0)
