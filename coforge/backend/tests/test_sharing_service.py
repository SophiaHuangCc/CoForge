"""The installer registers one per-user service and never embeds credentials."""
import plistlib
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'clients'))
import agent_setup
import sharing_service


@pytest.mark.parametrize('platform', ['darwin', 'linux'])
def test_install_service_twice(tmp_path, monkeypatch, platform):
    home = tmp_path / 'private home'
    home.mkdir()
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.setattr(sys, 'platform', platform)
    monkeypatch.setattr(sharing_service.shutil, 'which', lambda program, path: '/usr/bin/' + program)
    calls = []

    def run(args, **options):
        calls.append(args)
        first_print = args[1] == 'print' and len(calls) == 1
        return subprocess.CompletedProcess(args, 1 if first_print else 0)

    monkeypatch.setattr(subprocess, 'run', run)
    worker, config = [home / name for name in ('worker $var %s.py', 'device.json')]
    for _ in range(2):
        sharing_service.install('abc123', worker, config, agent_setup.write_file, agent_setup.safe_dir)
    if platform == 'darwin':
        spec, = (home / 'Library/LaunchAgents').glob('*.plist')
        item = plistlib.loads(spec.read_bytes())
        assert item['ProgramArguments'] == [sys.executable, '-I', str(worker), str(config)]
        assert item['RunAtLoad'] and item['KeepAlive'] == {'SuccessfulExit': False}
        assert sum(call[1] == 'bootstrap' for call in calls) == 1
        assert any(call[1:3] == ('kickstart', '-k') for call in calls)
    else:
        spec, = (home / '.config/systemd/user').glob('*.service')
        assert 'worker $$var %%s.py"' in spec.read_text()
        assert 'Restart=on-failure' in spec.read_text()
        assert all(call[1] == '--user' for call in calls)
        assert calls[-1][2:4] == ('is-active', '--quiet')
    assert spec.stat().st_mode & 0o077 == 0
