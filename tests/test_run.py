import subprocess
from pathlib import Path

RUN = Path(__file__).resolve().parent.parent / 'run.sh'


def setting(tmp_path, **env):
    """What the server sees when run.sh starts it from an almost empty environment, as at boot."""
    fake = tmp_path / 'python3'
    fake.write_text('#!/bin/bash\necho "only=$ROS_LOCALHOST_ONLY"\n')
    fake.chmod(0o755)
    # ROS puts its own folders first in PATH, but has no python3 there.
    out = subprocess.run(['/bin/bash', str(RUN)], capture_output=True, text=True, env={
        'HOME': str(Path.home()), 'PATH': f'{tmp_path}:/usr/bin:/bin', **env})
    return out.stdout.strip().splitlines()[-1]


def test_started_at_boot_it_listens_where_the_robot_talks(tmp_path):
    assert setting(tmp_path) == 'only=1'


def test_an_explicit_choice_is_kept(tmp_path):
    assert setting(tmp_path, ROS_LOCALHOST_ONLY='0') == 'only=0'
