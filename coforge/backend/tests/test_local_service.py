import importlib
import os
from contextlib import nullcontext
from pathlib import Path
import plistlib
import subprocess
import sys

import pytest


@pytest.fixture
def local(tmp_path, monkeypatch):
    scripts = Path(__file__).resolve().parents[2] / 'scripts'
    monkeypatch.syspath_prepend(str(scripts))
    service = importlib.import_module('local_service')
    expo = importlib.import_module('expo')
    root = tmp_path / 'code'
    for path in (root / '.venv/bin/python', root / 'frontend/dist/index.html'):
        path.parent.mkdir(parents=True)
        path.touch()
    monkeypatch.setattr(service, 'ROOT', root)
    monkeypatch.setattr(expo, 'reserve_port', lambda port: nullcontext())
    monkeypatch.setattr(service, 'ready', lambda port: True)
    instance = service.Service(False, tmp_path)
    instance.plist.parent.mkdir(parents=True)
    loaded = {}
    operations = []

    def launchctl(action, target, *rest):
        if action == 'print':
            if target in loaded:
                return subprocess.CompletedProcess([], 0, f'\tpath = {loaded[target]}\n', '')
            return subprocess.CompletedProcess([], 113, '', 'Could not find service')
        operations.append((action, target, *rest))
        if action == 'bootstrap':
            path = Path(rest[0])
            loaded[target + '/' + path.stem] = path
        if action == 'bootout':
            del loaded[target]
        return subprocess.CompletedProcess([], 0, '', '')

    monkeypatch.setattr(service, 'launchctl', launchctl)
    return service, instance, loaded, operations


def test_services_have_separate_ports_and_no_implicit_real_sources(local, tmp_path):
    service, normal, _, _ = local
    sample = service.Service(True, tmp_path)
    assert normal.label != sample.label and normal.plist != sample.plist
    for instance, port in ((normal, '8020'), (sample, '8032')):
        config = instance.config()
        assert config['RunAtLoad'] and config['KeepAlive'] and config['ThrottleInterval'] > 0
        assert config['ProgramArguments'][:5] == [str(service.ROOT / '.venv/bin/python'),
                str(service.ROOT / 'scripts/workspace.py'), '--no-build', '--port', port]
        assert '--project' not in config['ProgramArguments']
    assert sample.config()['ProgramArguments'][5:] == ['--sample-chats']
    assert normal.config(tmp_path)['ProgramArguments'][5:] == ['--project', str(tmp_path)]


def test_install_reopen_remove_repeat_safely(local, monkeypatch, tmp_path):
    service, instance, _, operations = local
    assert instance.manage('status') == 1
    assert instance.manage('install') == instance.manage('install') == instance.manage('status') == 0
    assert [op[0] for op in operations] == ['bootstrap']
    assert plistlib.loads(instance.plist.read_bytes()) == instance.config()
    assert instance.plist.stat().st_mode & 0o777 == 0o600
    monkeypatch.setattr(service.subprocess, 'run', lambda args, check: operations.append(tuple(args)))
    assert instance.manage('open') == 0
    assert operations[-1] == ('/usr/bin/open', instance.url + '?account=weiwei')
    with pytest.raises(SystemExit, match='different demo folder'):
        instance.manage('install', tmp_path)
    assert instance.manage('remove') == instance.manage('remove') == 0
    assert not instance.plist.exists()
    assert [op[0] for op in operations].count('bootout') == 1


def test_reenable_installed_job_and_report_unavailability(local, tmp_path, monkeypatch):
    service, instance, loaded, operations = local
    assert instance.manage('install', tmp_path) == 0
    loaded.clear()  # plist exists, job unloaded
    assert instance.manage('install', tmp_path) == 0
    assert [op[0] for op in operations] == ['bootstrap', 'bootstrap']
    monkeypatch.setattr(service, 'ready', lambda port: False)
    assert instance.manage('status') == 1
    assert instance.manage('remove') == 0


def test_refuse_files_labels_and_listeners_that_belong_to_others(local, tmp_path, monkeypatch):
    service, instance, loaded, operations = local
    other = tmp_path / 'other.plist'
    other.write_text('unrelated')
    instance.plist.symlink_to(other)
    for action in ('install', 'remove'):
        with pytest.raises(SystemExit, match='Another file'):
            instance.manage(action)
    assert other.read_text() == 'unrelated'
    instance.plist.unlink()
    instance.plist.write_bytes(plistlib.dumps({'Label': instance.label, 'Program': '/another/app'}))
    with pytest.raises(SystemExit, match='Another file'):
        instance.manage('remove')
    instance.plist.unlink()
    target = instance.domain + '/' + instance.label
    loaded[target] = other
    with pytest.raises(SystemExit, match='Another job'):
        instance.manage('remove')
    loaded[target] = instance.plist
    with pytest.raises(SystemExit, match='without its managed plist'):
        instance.manage('remove')
    loaded.clear()
    def occupied(port):
        raise SystemExit(f'Port {port} is unavailable')
    monkeypatch.setattr(sys.modules['expo'], 'reserve_port', occupied)
    with pytest.raises(SystemExit, match='8020 is unavailable'):
        instance.manage('install')
    assert not operations and not instance.plist.exists()


def test_launcher_preserves_unmanaged_arguments(local, monkeypatch, tmp_path):
    service, _, _, _ = local
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    monkeypatch.setattr(sys, 'argv', ['local_service.py', 'open', '--port', '8035', '--no-build'])
    args = []
    def foreground(python, arguments):
        args.extend(arguments)
        raise SystemExit(0)
    monkeypatch.setattr(os, 'execv', foreground)
    with pytest.raises(SystemExit) as result:
        service.main()
    assert result.value.code == 0
    assert args[1:] == [str(service.ROOT / 'scripts/workspace.py'), '--port', '8035', '--no-build']
