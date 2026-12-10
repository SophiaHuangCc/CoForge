"""scripts/demo.py, always from a copy in its own folder, so its `.demo` is there and the real one is out of reach.

The processes these tests signal are ones they started themselves, and each is stopped by its exact PID.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import pytest

REPO = Path(__file__).resolve().parents[2]
TAKES_ONE_SECOND_TO_EXIT = """
import signal, sys, time
def later(*_):
    time.sleep(1)
    sys.exit(0)
signal.signal(signal.SIGTERM, later)
print('ready', flush=True)
time.sleep(120)
"""
IGNORES_SIGTERM = """
import signal, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
print('ready', flush=True)
time.sleep(120)
"""


def free_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


@pytest.fixture
def project(tmp_path):
    root = tmp_path / 'CoForge'
    (root / 'scripts').mkdir(parents=True)
    shutil.copy(REPO / 'scripts/demo.py', root / 'scripts/demo.py')
    (root / 'clients').symlink_to(REPO / 'clients')
    (root / 'backend').symlink_to(REPO / 'backend')
    (root / '.venv').symlink_to(sys.prefix)  # Whatever runs these tests has what the server needs.
    (root / 'frontend/dist').mkdir(parents=True)
    (root / 'frontend/dist/index.html').write_text('<!doctype html><title>Synthetic</title>')
    return root


@pytest.fixture
def demo(project, monkeypatch):
    monkeypatch.setenv('COFORGE_DEMO_PORT', str(free_port()))
    spec = importlib.util.spec_from_file_location('coforge_demo_copy', project / 'scripts/demo.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.DEMO == project / '.demo', 'Never the real one'
    return module


@pytest.fixture
def started():
    """Starts processes for a test in their own sessions, as demo.py does, and stops them by exact PID afterward."""
    processes = []

    def start(*command):
        process = subprocess.Popen(command, start_new_session=True, stdout=subprocess.PIPE, text=True)
        processes.append(process)
        threading.Thread(target=process.wait, daemon=True).start()  # Nothing is left waiting to be reaped once it exits.
        return process

    yield start
    for process in processes:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)
        process.stdout.close()


def down(reset=False):
    return argparse.Namespace(reset=reset)


def is_running(demo, pid):
    return demo.start_time(pid) is not None


def write_state(demo, **state):
    demo.DEMO.mkdir(parents=True, exist_ok=True)
    demo.STATE.write_text(json.dumps(state))


# ---- A PID is only trusted if it is still the process this script started ----------------

ANOTHER_TIME = 'Thu Jan  1 00:00:00 1970'


@pytest.mark.parametrize('recorded', [None, ANOTHER_TIME], ids=['no start time on record', 'another start time'])
def test_a_reused_pid_is_never_trusted_and_never_signaled(demo, started, capsys, monkeypatch, recorded):
    decoy = started('sleep', '120')
    watcher_decoy = started('sleep', '120')
    pids = [decoy.pid, watcher_decoy.pid]
    write_state(demo, server_pid=decoy.pid, watch_pids=[watcher_decoy.pid], **({'started': {str(pid): recorded for pid in pids}} if recorded else {}))
    signaled = []
    real_kill, real_killpg = os.kill, os.killpg
    monkeypatch.setattr(os, 'kill', lambda pid, sig: (signaled.append(pid), real_kill(pid, sig)))
    monkeypatch.setattr(os, 'killpg', lambda pid, sig: (signaled.append(pid), real_killpg(pid, sig)))

    demo.cmd_status(None)
    said = capsys.readouterr().out
    assert ('Server: stopped' if recorded else 'Server: cannot be verified') in said and 'running at' not in said and 'Connectors:' not in said

    monkeypatch.setattr(demo, 'PYTHON', demo.ROOT / 'not-there')  # So `up` goes no further than its checks.
    with pytest.raises(SystemExit, match='Set up first'):
        demo.cmd_up(None)
    assert 'already running' not in capsys.readouterr().out

    demo.cmd_down(down())
    time.sleep(0.3)
    assert signaled == []
    assert decoy.poll() is None and watcher_decoy.poll() is None
    assert all(is_running(demo, pid) for pid in pids)


def test_a_pid_with_no_start_time_on_record_is_named_so_a_person_can_check_it(demo, started, capsys):
    decoy = started('sleep', '120')
    write_state(demo, server_pid=decoy.pid)
    demo.cmd_status(None)
    said = capsys.readouterr().out
    assert f'Left alone: PID {decoy.pid}' in said and 'kill <PID>' in said
    demo.cmd_down(down())
    said = capsys.readouterr().out
    assert f'Left alone: PID {decoy.pid}' in said and 'Stopped what could be verified.' in said
    assert decoy.poll() is None
    demo.cmd_status(None)
    assert f'Left alone: PID {decoy.pid}' in capsys.readouterr().out, 'Still named, until it is gone'
    decoy.kill()
    decoy.wait(timeout=5)
    time.sleep(0.1)
    demo.cmd_status(None)
    said = capsys.readouterr().out
    assert 'Left alone' not in said and 'Server: stopped' in said


def test_a_pid_with_another_start_time_is_simply_gone(demo, started, capsys):
    decoy = started('sleep', '120')
    write_state(demo, server_pid=decoy.pid, started={str(decoy.pid): ANOTHER_TIME})
    demo.cmd_down(down())
    said = capsys.readouterr().out
    assert 'Left alone' not in said and 'Stopped. Demo data kept' in said and decoy.poll() is None


def test_nothing_is_ever_done_to_a_pid_that_could_not_be_ours(demo, monkeypatch):
    # With a start time on record, even for the group and process numbers that would reach far too much.
    monkeypatch.setattr(demo, 'start_time', lambda pid: 'same')
    for pid in (0, 1, -1, None, 'not a number'):
        assert not demo.ours({'started': {str(pid): 'same'}}, pid)


def test_a_process_that_is_ours_is_stopped_and_down_waits_until_it_has_exited(demo, started, capsys):
    process = started(sys.executable, '-c', TAKES_ONE_SECOND_TO_EXIT)
    assert process.stdout.readline().strip() == 'ready'
    state = {'server_pid': process.pid}
    demo.remember(state, process.pid)
    write_state(demo, **state)
    before = time.monotonic()
    demo.cmd_down(down())
    assert time.monotonic() - before >= 0.9, 'It takes a second to exit, and `down` said Stopped before that'
    assert not is_running(demo, process.pid)
    assert 'Stopped. Demo data kept' in capsys.readouterr().out
    saved = json.loads(demo.STATE.read_text())
    assert 'server_pid' not in saved and 'started' not in saved


@pytest.mark.parametrize('reset', [False, True], ids=['down', 'down --reset'])
def test_down_never_says_stopped_about_a_process_still_running(demo, started, capsys, monkeypatch, reset):
    process = started(sys.executable, '-c', IGNORES_SIGTERM)
    assert process.stdout.readline().strip() == 'ready'
    state = {'server_pid': process.pid}
    demo.remember(state, process.pid)
    write_state(demo, **state)
    monkeypatch.setattr(demo, 'STOP_SECONDS', 0.3)
    with pytest.raises(SystemExit, match=f'PID {process.pid} has not exited'):
        demo.cmd_down(down(reset))
    assert 'Stopped' not in capsys.readouterr().out
    assert json.loads(demo.STATE.read_text())['server_pid'] == process.pid, 'So the next `down` can still reach it, and nothing was deleted'


def test_stop_signals_only_the_verified_ones_it_was_given(demo, started):
    ours, stranger = started('sleep', '120'), started('sleep', '120')
    state = {'started': {str(stranger.pid): ANOTHER_TIME}}
    demo.remember(state, ours.pid)
    assert demo.stop(state, [ours.pid, stranger.pid]) == []
    assert not is_running(demo, ours.pid) and stranger.poll() is None


# ---- What `status` prints for an assistant ------------------------------------------------

def assistant_lines(said):
    return [shlex.split(line) for line in said.splitlines() if ' exec --ephemeral ' in line or line.strip().startswith('claude ')]


def test_status_prints_the_publish_commands_in_full_and_quoted(demo, capsys):
    demo.cmd_status(None)
    said = capsys.readouterr().out
    assert 'in place of the question' not in said
    codex, claude, codex_publish, claude_publish = assistant_lines(said)
    assert codex_publish[-1] == demo.PUBLISH_PROMPT and claude_publish[claude_publish.index('-p') + 1] == demo.PUBLISH_PROMPT
    assert codex[-1] == demo.QUESTION and claude[claude.index('-p') + 1] == demo.QUESTION
    assert codex[:-1] == codex_publish[:-1], 'The same run, asking for something else'
    assert f"'{demo.PUBLISH_PROMPT}'" in said


def test_status_finds_codex_the_way_mcp_setup_does(demo, capsys, tmp_path, monkeypatch):
    bundled = tmp_path / 'ChatGPT codex'
    bundled.write_text('')
    monkeypatch.setattr(demo.coforge, 'BUNDLED_CODEX', bundled)
    monkeypatch.setattr(demo.coforge.shutil, 'which', lambda name: None)
    demo.cmd_status(None)
    assert [line[0] for line in assistant_lines(capsys.readouterr().out)] == [str(bundled), 'claude', str(bundled), 'claude']
    monkeypatch.setattr(demo.coforge.shutil, 'which', lambda name: '/somewhere/codex')
    demo.cmd_status(None)
    assert [line[0] for line in assistant_lines(capsys.readouterr().out)] == ['codex', 'claude', 'codex', 'claude']


def test_status_reports_the_saved_port(demo, capsys):
    write_state(demo, port=54321)
    demo.cmd_status(None)
    assert 'Server: stopped. Its kept data stays on port 54321.' in capsys.readouterr().out


# ---- Whole runs: a real server and two real connectors on a free port -----------------------

class Demo:
    def __init__(self, root, home):
        self.root, self.home = root, home
        self.state_path = root / '.demo/state.json'
        self.seen = {}  # Every process this demo has recorded, in case a failure leaves one no longer recorded.

    def run(self, *args, port=None, check=True):
        env = {'PATH': os.environ['PATH'], 'HOME': str(self.home), 'COFORGE_DEMO_PORT': str(port or self.port)}
        result = subprocess.run([sys.executable, str(self.root / 'scripts/demo.py'), *args], env=env, text=True, capture_output=True, timeout=120, stdin=subprocess.DEVNULL)
        if check:
            assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    def state(self):
        state = json.loads(self.state_path.read_text())
        self.seen.update(state.get('started', {}))
        return state

    def connector(self, computer, *args):
        result = subprocess.run([sys.executable, str(self.root / 'clients/coforge.py'), *args], env={'PATH': os.environ['PATH'], 'HOME': str(self.root / '.demo/computers' / computer)},
                                text=True, capture_output=True, timeout=30, stdin=subprocess.DEVNULL)
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    def stop_what_is_left(self):
        """By exact PID, and only a process that still has the start time this demo recorded for it."""
        try:
            self.state()
        except (OSError, ValueError):
            pass
        for pid, recorded in self.seen.items():
            if process_start_time(int(pid)) == recorded:
                os.kill(int(pid), signal.SIGKILL)


def process_start_time(pid):
    result = subprocess.run(['ps', '-o', 'lstart=', '-p', str(pid)], env={**os.environ, 'LC_ALL': 'C'}, text=True, capture_output=True, timeout=10)
    return result.stdout.strip() or None


def wait_for_exit(pid, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and process_start_time(pid):
        time.sleep(0.05)
    return process_start_time(pid) is None


@pytest.fixture
def whole_demo(project, tmp_path):
    runner = Demo(project, tmp_path / 'home')
    runner.home.mkdir()
    runner.port = free_port()
    yield runner
    runner.stop_what_is_left()


def test_up_after_a_crash_orphans_no_connector_and_down_leaves_the_port_free_at_once(whole_demo):
    said = whole_demo.run('up')
    assert f'running at http://127.0.0.1:{whole_demo.port}' in said and 'Connectors: 2 of 2 running' in said and 'not a clean start' not in said
    first = whole_demo.state()
    assert first['port'] == whole_demo.port
    assert set(first['started']) == {str(pid) for pid in [first['server_pid'], *first['watch_pids']]} and all(first['started'].values())

    os.kill(first['server_pid'], signal.SIGTERM)  # The crash, by the exact PID this demo recorded.
    assert wait_for_exit(first['server_pid'])
    assert all(process_start_time(pid) for pid in first['watch_pids']), 'Its connectors are still running'
    assert 'Server: stopped' in whole_demo.run('status')

    said = whole_demo.run('up')
    assert 'Connectors: 2 of 2 running' in said
    second = whole_demo.state()
    assert not any(process_start_time(pid) for pid in first['watch_pids']), 'None of the old ones is left running'
    assert all(process_start_time(pid) for pid in second['watch_pids']) and not set(second['watch_pids']) & set(first['watch_pids'])

    whole_demo.run('down')
    assert not any(process_start_time(pid) for pid in [second['server_pid'], *second['watch_pids']]), 'Gone by the time it said Stopped'
    said = whole_demo.run('up')
    assert 'running at' in said, 'An immediate `up` works'

    third = whole_demo.state()
    whole_demo.run('down', '--reset')
    assert not any(process_start_time(pid) for pid in [third['server_pid'], *third['watch_pids']])
    assert not (whole_demo.root / '.demo').exists()


def test_kept_data_stays_on_its_port_and_up_says_what_a_rehearsal_left_behind(whole_demo):
    whole_demo.run('up')
    whole_demo.run('down')
    assert f"Its kept data stays on port {whole_demo.port}" in whole_demo.run('status')

    elsewhere = free_port()
    said = whole_demo.run('up', port=elsewhere)
    assert f'Kept demo data stays on port {whole_demo.port}' in said and f'running at http://127.0.0.1:{whole_demo.port}' in said
    assert f'running at http://127.0.0.1:{whole_demo.port}' in whole_demo.run('status', port=elsewhere)
    assert whole_demo.state()['port'] == whole_demo.port
    assert 'Sync design' in whole_demo.connector('weiwei-macbook', 'status'), 'Its connectors reach it'

    whole_demo.connector('weiwei-macbook', 'delete', 'Sync design', '--yes')
    whole_demo.connector('sophia-imac', 'pause', 'Sign-in')
    said = whole_demo.run('up')
    assert 'already running' in said
    assert 'not a clean start' in said and '"Sync design · synthetic demo" is missing.' in said and '"Sign-in and invitations · synthetic demo" is paused.' in said
    assert 'down --reset' in said
    whole_demo.connector('sophia-imac', 'unshare', 'Sign-in')
    whole_demo.run('down')
    said = whole_demo.run('up')
    assert 'is missing.' in said and '"Sign-in and invitations · synthetic demo" is unshared.' in said

    whole_demo.run('down', '--reset')
    said = whole_demo.run('up')
    assert 'not a clean start' not in said and 'Kept demo data' not in said
    assert f'running at http://127.0.0.1:{whole_demo.port}' in said
    whole_demo.run('down', '--reset')


def test_the_port_in_use_message_offers_what_works(whole_demo):
    whole_demo.run('up')
    whole_demo.run('down')
    with socket.socket() as holder:
        holder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        holder.bind(('127.0.0.1', whole_demo.port))
        holder.listen()
        result = subprocess.run([sys.executable, str(whole_demo.root / 'scripts/demo.py'), 'up'], env={'PATH': os.environ['PATH'], 'HOME': str(whole_demo.home), 'COFORGE_DEMO_PORT': str(free_port())},
                                text=True, capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
    assert result.returncode != 0
    assert f'Port {whole_demo.port} is in use' in result.stderr and 'down --reset' in result.stderr and 'Nothing was stopped' in result.stderr
