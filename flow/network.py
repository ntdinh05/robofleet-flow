"""Show which WiFi the robot is on, and ask the field/robofleet-net helper to switch."""
import subprocess
from pathlib import Path

HELPER = Path('/usr/local/sbin/robofleet-net')  # installed by field/setup.sh
HOTSPOT = 'robofleet-hotspot'
TARGETS = ('hotspot', 'campus')


def nmcli(*args):
    try:
        return subprocess.run(['nmcli', *args], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ''


def status():
    """mode is hotspot, wifi or none; ready is whether switching has been set up."""
    name = None
    for line in nmcli('-t', '-f', 'DEVICE,TYPE,STATE,CONNECTION', 'device').splitlines():
        parts = line.split(':', 3)
        if len(parts) == 4 and parts[1] == 'wifi' and parts[2].startswith('connected'):
            name = parts[3].replace('\\:', ':')
            break
    mode = 'none' if name is None else 'hotspot' if name == HOTSPOT else 'wifi'
    return {'mode': mode, 'name': name, 'ready': HELPER.exists()}


def switch(target):
    """Start switching and return an error message, or None. The switch itself runs on its own."""
    if target not in TARGETS:
        return 'Unknown network.'
    if not HELPER.exists():
        return 'WiFi switching is not set up yet. Run field/setup.sh on the robot once.'
    done = subprocess.run(['sudo', '-n', str(HELPER), target], capture_output=True, text=True,
                          timeout=10)
    return None if done.returncode == 0 else (done.stderr.strip() or 'The switch did not start.')
