"""Runs the WiFi switch script against a fake nmcli. The real WiFi is never touched."""
import os
import stat
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / 'field' / 'robofleet-net'
FAKE = r'''#!/bin/bash
echo "$*" >> "$FAKE_DIR/calls"
case "$*" in
  *"con up id robofleet-hotspot") echo robofleet-hotspot > "$FAKE_DIR/active" ;;
  *"con up id campus")
    n=$(($(cat "$FAKE_DIR/tries" 2>/dev/null || echo 0) + 1)); echo $n > "$FAKE_DIR/tries"
    [ "$n" -ge "${CAMPUS_WORKS_ON:-1}" ] || exit 4
    echo campus > "$FAKE_DIR/active" ;;
  *"con down id"*) : > "$FAKE_DIR/active" ;;
esac
'''


@pytest.fixture
def net(tmp_path):
    fake = tmp_path / 'bin' / 'nmcli'
    fake.parent.mkdir()
    fake.write_text(FAKE)
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    (tmp_path / 'conf').write_text('CAMPUS="campus"\nDEVICE="wlan9"\n')

    def run(*args, **env):
        done = subprocess.run(
            ['bash', str(SCRIPT), *args], capture_output=True, text=True, timeout=30,
            env={'PATH': f'{fake.parent}:{os.environ["PATH"]}', 'FAKE_DIR': str(tmp_path),
                 'ROBOFLEET_NET_CONF': str(tmp_path / 'conf'), 'ROBOFLEET_NET_NOW': '1',
                 'ROBOFLEET_NET_WAIT': '3', **env})
        calls = (tmp_path / 'calls').read_text().splitlines() if (tmp_path / 'calls').exists() else []
        active = (tmp_path / 'active').read_text().strip() if (tmp_path / 'active').exists() else ''
        return done, calls, active
    return run


def position(calls, part):
    return next(i for i, c in enumerate(calls) if part in c)


def test_hotspot_survives_a_reboot(net):
    done, calls, active = net('hotspot')
    assert done.returncode == 0 and active == 'robofleet-hotspot'
    assert any('robofleet-hotspot connection.autoconnect yes' in c for c in calls)


def test_campus_turns_the_hotspot_off_only_after_it_connected(net):
    done, calls, active = net('campus')
    assert done.returncode == 0 and active == 'campus'
    assert position(calls, 'con up id campus') < position(calls, 'connection.autoconnect no')


def test_campus_keeps_trying_until_the_deadline(net):
    done, calls, active = net('campus', CAMPUS_WORKS_ON='2')
    assert active == 'campus'


def test_campus_failing_brings_the_hotspot_back(net):
    done, calls, active = net('campus', CAMPUS_WORKS_ON='999')
    assert done.returncode != 0 and active == 'robofleet-hotspot'
    assert not any('connection.autoconnect no' in c for c in calls)


@pytest.mark.parametrize('args', [[], ['evil'], ['campus', 'extra'], ['$(reboot)']])
def test_anything_else_is_refused(net, args):
    done, calls, _ = net(*args)
    assert done.returncode == 2 and calls == []


def test_status_reads_nmcli_output(monkeypatch):
    from flow import network
    out = {'device': 'wlP1p1s0:wifi:connected:eduroam [39f0df0d]\nlo:loopback:unmanaged:\n'}
    monkeypatch.setattr(network, 'nmcli', lambda *a: out['device'])
    monkeypatch.setattr(network, 'HELPER', Path('/nonexistent'))
    assert network.status() == {'mode': 'wifi', 'name': 'eduroam [39f0df0d]', 'ready': False}
    out['device'] = 'wlP1p1s0:wifi:connected:robofleet-hotspot\n'
    assert network.status()['mode'] == 'hotspot'
    out['device'] = 'wlP1p1s0:wifi:disconnected:\n'
    assert network.status()['mode'] == 'none'
