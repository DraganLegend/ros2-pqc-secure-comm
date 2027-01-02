"""A test tool: the core of the installation, but its first DEAF subscriptions to the status of /navigate_to_pose hear nothing of it.
That happens now and then after a start, and nobody can bring it about. Here they listen to another action that nobody uses.
ONCE: a file that the first process makes; the processes after it hear everything."""
import os, sys

sys.path.insert(0, '/opt/ai-gate')
import nav_core

left, listen = [int(os.environ['DEAF'])], nav_core.Ros.listen
once = os.environ.get('ONCE')
if once and os.path.exists(once):
    left = [0]
elif once:
    open(once, 'w').close()


def deaf(self, kind, topic, qos):
    if topic == '/navigate_to_pose/_action/status' and left[0]:
        left[0] -= 1
        topic = '/dock_robot/_action/status'
    return listen(self, kind, topic, qos)


nav_core.Ros.listen = deaf
try:
    nav_core.main(sys.argv[1])
except BaseException:  # as at the end of nav_core.py; otherwise Ubuntu's crash reporter prints the same text a second time
    nav_core.say(nav_core.traceback.format_exc())
    os._exit(1)
os._exit(0)
