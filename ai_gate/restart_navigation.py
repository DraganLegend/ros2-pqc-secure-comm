"""Root's side of "the navigation does not come back":  restart_navigation.py UNIT

Restarts this one unit, if it is running, at most TIMES in WITHIN seconds. After that it is up to a person. The core only says when.
"""
import json, subprocess, sys, time
from pathlib import Path

TIMES, WITHIN = 3, 600
DONE = Path('/run/ai-gate-restart/done.json')


def due(done, now):
    """The restarts that still count, with this one; or None if there were too many."""
    done = [t for t in done if 0 <= now - t < WITHIN]
    return [*done, now] if len(done) < TIMES else None


if __name__ == '__main__':
    unit, now = sys.argv[1], time.monotonic()
    done = due(json.loads(DONE.read_text()) if DONE.exists() else [], now)
    if done is None:
        sys.exit(f'{unit} was restarted {TIMES} times in {WITHIN // 60} minutes and does not come back. Look at it, then: systemctl restart {unit}')
    DONE.write_text(json.dumps(done))
    print(f'restarting {unit}', flush=True)
    sys.exit(subprocess.run(['systemctl', 'try-restart', '--', unit]).returncode)
