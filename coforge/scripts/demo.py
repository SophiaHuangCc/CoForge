#!/usr/bin/env python3
"""A reproducible demo of two teammates on two "computers". All content is synthetic.

  python3 scripts/demo.py up        Start the team server and two connectors.
  python3 scripts/demo.py continue  Add the next turn to Weiwei's Codex chat.
  python3 scripts/demo.py sophia    Add the next turn to Sophia's Claude Code chat.
  python3 scripts/demo.py status    Show what is running and how to sign in.
  python3 scripts/demo.py down      Stop everything. Add --reset to delete demo data.

Each computer is a separate home directory under .demo/, with its own synthetic logs
and its own credential, so neither connector can see the other's files. That is two
isolated homes on one machine, which proves the sharing path but not a real network
between two laptops. To run the real thing, see docs/shared-history.md.
"""
import argparse
import json
import os
from pathlib import Path
import secrets
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'clients'))
import coforge  # noqa: E402

DEMO = ROOT / '.demo'
STATE = DEMO / 'state.json'
PYTHON = ROOT / '.venv' / 'bin' / 'python'
PORT = int(os.getenv('COFORGE_DEMO_PORT', '8010'))
WEIWEI, SOPHIA = DEMO / 'computers' / 'weiwei-macbook', DEMO / 'computers' / 'sophia-imac'
CODEX_LOG = WEIWEI / '.codex/sessions/2026/11/04/rollout-2026-11-04T10-00-00-demo-sync-design.jsonl'
CLAUDE_LOG = SOPHIA / '.claude/projects/-work-coforge/demo-auth-plan.jsonl'
CODEX_ID, CLAUDE_ID = 'demo-sync-design', 'demo-auth-plan'
CODEX_TITLE, CLAUDE_TITLE = 'Sync design · synthetic demo', 'Sign-in and invitations · synthetic demo'
PASSWORD = 'demo-password-only'
STOP_SECONDS = 5


def stamp(minute, second=0):
    return f'2026-11-04T10:{minute:02d}:{second:02d}.000Z'


def codex_item(minute, text):
    return {'type': 'event_msg', 'timestamp': stamp(minute), 'payload': {'type': 'item_completed', 'item': {'id': f'u-{minute}', 'type': 'UserMessage', 'content': [{'type': 'text', 'text': text}]}}}


def codex_reply(minute, text, phase='final_answer'):
    return {'type': 'response_item', 'timestamp': stamp(minute, 40), 'payload': {'id': f'a-{minute}-{phase}', 'type': 'message', 'role': 'assistant', 'phase': phase, 'content': [{'type': 'output_text', 'text': text}]}}


def codex_call(minute, name, call, arguments, output):
    kind = 'custom_tool_call' if name == 'apply_patch' else 'function_call'
    field = {'input': arguments} if kind == 'custom_tool_call' else {'arguments': json.dumps({'cmd': arguments})}
    return [{'type': 'response_item', 'timestamp': stamp(minute, 10), 'payload': {'id': f'c-{call}', 'type': kind, 'name': name, 'namespace': '', 'call_id': call, **field}},
            {'type': 'response_item', 'timestamp': stamp(minute, 20), 'payload': {'id': f'o-{call}', 'type': kind + '_output', 'call_id': call, 'output': output}}]


def codex_session():
    return [
        {'type': 'session_meta', 'timestamp': stamp(0), 'payload': {'id': CODEX_ID, 'cwd': '/work/coforge', 'thread_source': 'user', 'source': 'vscode'}},
        {'type': 'response_item', 'timestamp': stamp(0), 'payload': {'id': 'ctx', 'type': 'message', 'role': 'user', 'content': [{'type': 'input_text', 'text': '<environment_context>This injected context must never reach the project.</environment_context>'}]}},
        codex_item(1, 'Synthetic demo chat. How should two laptops share chats without reaching into each other?'),
        {'type': 'response_item', 'timestamp': stamp(1, 5), 'payload': {'id': 'r1', 'type': 'reasoning', 'summary': [], 'encrypted_content': 'hidden-reasoning-never-shared'}},
        *codex_call(1, 'exec_command', 'call-1', "grep -rn 'source_locator' backend/app | head", 'backend/app/conversations.py:101:    path=Path(row["source_locator"])\nbackend/app/conversation_sources.py:15:ROOTS = {"codex": ...}'),
        codex_reply(1, 'Right now the server reads logs from **its own disk**, so it only works on one computer.\n\nI suggest a small connector on each laptop:\n\n1. It reads only the chats its owner selects.\n2. It pushes redacted events to one shared server.\n3. Teammates read the server, never each other\'s machines.'),
        codex_item(3, 'Agreed, use a connector on each computer. Should we keep tool calls or only text?'),
        *codex_call(3, 'exec_command', 'call-2', 'wc -l backend/tests/test_consultation.py && export DEMO_API_TOKEN=abc123456789', '292 backend/tests/test_consultation.py'),
        *codex_call(3, 'apply_patch', 'call-3', '*** Begin Patch\n*** Update File: backend/app/conversation_sources.py\n+def parse_events(records, provider, detail="full"):\n*** End Patch', 'Done'),
        codex_reply(3, 'Keep tool calls and results as typed events, because teammates need to see what actually ran.\n\nHidden reasoning and system instructions stay out. Secrets such as `API_TOKEN=abc123456789` are redacted before anything leaves the laptop.'),
    ]


def codex_continuation(step):
    turns = [
        (5, 'Good. How will the summary stay honest about what is unverified?', [('exec_command', 'call-4', 'pytest -q tests/test_shared_history.py', '26 passed in 2.31s')],
         'Two layers: a digest computed from the events, which needs no model, and an optional AI summary where each claim must quote the event it came from. Quotes that do not match are removed.'),
        (7, 'What happens if I pause sharing while the connector is running?', [('apply_patch', 'call-5', '*** Begin Patch\n*** Update File: clients/coforge.py\n+    def apply_state(self, cid, share, memo, state):\n*** End Patch', 'Done')],
         'The server refuses further uploads and the connector stops sending within seconds. When you resume, it catches up from your local log, so nothing is lost.'),
        (9, 'Open question: where should the shared server run for the real demo?', [],
         'That is still undecided. It needs an address both laptops can reach, for example a trusted network or an HTTPS tunnel.'),
    ]
    minute, question, tools, answer = turns[step % len(turns)]
    minute += 10 * (step // len(turns))
    records = [codex_item(minute, question)]
    for name, call, arguments, output in tools:
        records += codex_call(minute, name, f'{call}-{step}', arguments, output)
    records.append(codex_reply(minute, answer))
    return records


def claude_common(minute):
    return {'sessionId': CLAUDE_ID, 'cwd': '/work/coforge', 'gitBranch': 'main', 'timestamp': stamp(minute)}


def claude_user(minute, uid, text):
    return {**claude_common(minute), 'type': 'user', 'uuid': uid, 'origin': {'kind': 'human'}, 'message': {'role': 'user', 'content': text}}


def claude_text(minute, uid, text):
    return {**claude_common(minute), 'type': 'assistant', 'uuid': uid, 'message': {'role': 'assistant', 'model': 'claude-demo', 'content': [{'type': 'text', 'text': text}]}}


def claude_tool(minute, uid, tool_id, name, arguments, result, error=False):
    return [{**claude_common(minute), 'type': 'assistant', 'uuid': uid, 'message': {'role': 'assistant', 'content': [{'type': 'tool_use', 'id': tool_id, 'name': name, 'input': arguments}]}},
            {**claude_common(minute), 'type': 'user', 'uuid': uid + '-r', 'message': {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': tool_id, 'is_error': error, 'content': result}]}}]


def claude_session():
    return [
        {'type': 'custom-title', 'customTitle': CLAUDE_TITLE, 'sessionId': CLAUDE_ID},
        claude_user(2, 'cu-1', 'Synthetic demo chat. How should teammates sign in once this runs on a shared server?'),
        {**claude_common(2), 'type': 'assistant', 'uuid': 'think', 'message': {'role': 'assistant', 'content': [{'type': 'thinking', 'thinking': 'hidden-thinking-never-shared', 'signature': 'x'}]}},
        *claude_tool(2, 'ca-1', 'toolu_1', 'Read', {'file_path': '/work/coforge/backend/app/auth.py'}, 'DEMO_USERS = {"sophia": "Sophia Huang", "weiwei": "Weiwei Wu"}'),
        claude_text(3, 'ca-2', 'Demo identities cannot go on a shared server, since anyone could pick a name. I suggest **email and password accounts**, with invitation links for teammates.'),
        claude_user(4, 'cu-2', 'Yes, go with invitation links. Agents must never be able to add people.'),
        *claude_tool(4, 'ca-3', 'toolu_2', 'Edit', {'file_path': '/work/coforge/backend/app/accounts.py', 'old_string': 'x', 'new_string': 'y'}, 'String to replace not found in file.', error=True),
        *claude_tool(4, 'ca-4', 'toolu_3', 'Write', {'file_path': '/work/coforge/backend/app/accounts.py', 'content': 'def create_invite(wid, uid): ...'}, 'File created'),
        *claude_tool(5, 'ca-5', 'toolu_4', 'Bash', {'command': 'pytest -q tests/test_accounts.py', 'description': 'Run the account tests'}, '10 passed in 0.9s'),
        claude_text(6, 'ca-6', 'Done. Invitations work once and expire in 7 days. Device credentials are limited to one project and cannot manage people.'),
    ]


def claude_continuation(step):
    minute = 8 + step
    return [claude_user(minute, f'cu-more-{step}', 'What should we still decide before real chats go on the server?'),
            claude_text(minute, f'ca-more-{step}', 'Retention and who may delete a shared copy are the main ones. Right now the sharer or project owner can permanently delete a shared copy.')]


def write_jsonl(path, records, mode='w'):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open(mode) as handle:
        for record in records:
            handle.write(json.dumps(record) + '\n')


def address(state):
    # Kept data stays on its port: its connectors saved that address.
    return f"http://127.0.0.1:{state.get('port') or PORT}"


def http(method, path, body=None, token=None):
    request = urllib.request.Request(address(load_state()) + path, data=None if body is None else json.dumps(body).encode(), method=method,
                                     headers={'Content-Type': 'application/json', **({'Authorization': 'Bearer ' + token} if token else {})})
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.load(response)


def load_state():
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def save_state(state):
    DEMO.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, indent=2))
    os.chmod(STATE, 0o600)


def start_time(pid):
    """When the process with this PID started, as `ps` says it, or None if there is no such process."""
    try:
        result = subprocess.run(['ps', '-o', 'lstart=', '-p', str(pid)], env={**os.environ, 'LC_ALL': 'C'}, text=True, capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() or None


def remember(state, pid):
    state.setdefault('started', {})[str(pid)] = start_time(pid)
    return pid


def ours(state, pid):
    """Is this PID still the process this script started? After a reboot or a crash its number can belong to
    anything, so a different start time, or none on record, means it is gone: never trusted, never signaled."""
    recorded = state.get('started', {}).get(str(pid))
    return isinstance(pid, int) and pid > 1 and bool(recorded) and recorded == start_time(pid)


def stop(state, pids):
    """Stop the ones that are still ours and wait for them to exit. Returns any that have not."""
    running = [pid for pid in pids if ours(state, pid)]
    for pid in running:
        try:
            os.killpg(pid, signal.SIGTERM)  # Each was started in its own session, so its group has its PID.
        except OSError:
            pass
    deadline = time.monotonic() + STOP_SECONDS
    while running and time.monotonic() < deadline:
        time.sleep(0.1)
        running = [pid for pid in running if ours(state, pid)]
    return running


def unverified(state):
    """Recorded PIDs something is running under, with no start time on record, as an older version of this script left them."""
    return [pid for pid in (*state.get('watch_pids', []), state.get('server_pid')) if pid and not state.get('started', {}).get(str(pid)) and start_time(pid)]


def warn_unverified(state):
    pids = unverified(state)
    if pids:
        print(f"Left alone: PID {', '.join(map(str, pids))}. An older version of this script recorded no start time, so these can't be told from unrelated processes.")
        print('If `ps -p <PID>` shows one is the demo, stop it yourself with `kill <PID>`.')


def connector(home, *args, token=None):
    environment = {'PATH': os.environ['PATH'], 'HOME': str(home)}
    if token:
        environment['CONTEXT_AGENT_TOKEN'] = token
    result = subprocess.run([sys.executable, str(ROOT / 'clients/coforge.py'), *args], env=environment, text=True, capture_output=True, timeout=60)
    if result.returncode:
        raise SystemExit(f'Connector failed: {" ".join(args)}\n{result.stdout}{result.stderr}')
    return result.stdout


def start_watch(home, name):
    log = open(DEMO / f'{name}.log', 'a')
    environment = {'PATH': os.environ['PATH'], 'HOME': str(home), 'PYTHONUNBUFFERED': '1'}
    return subprocess.Popen([sys.executable, str(ROOT / 'clients/coforge.py'), 'watch'], env=environment, stdout=log, stderr=subprocess.STDOUT, start_new_session=True).pid


def warn_about_demo_chats():
    """A rehearsal can delete, unshare or pause a demo chat, and kept data brings it back that way."""
    problems = []
    for home, title, external_id in ((WEIWEI, CODEX_TITLE, CODEX_ID), (SOPHIA, CLAUDE_TITLE, CLAUDE_ID)):
        try:
            token = json.loads((home / '.coforge/config.json').read_text())['token']
            state = next((row.get('state') for row in http('GET', '/sync/conversations', token=token) if row.get('external_id') == external_id), 'missing')
        except (OSError, ValueError, KeyError):
            problems.append(f'"{title}" could not be checked.')
            continue
        word = {'missing': 'missing', 'detached': 'unshared', 'paused': 'paused'}.get(state)
        if word:
            problems.append(f'"{title}" is {word}.')
    if problems:
        print('\nThis is not a clean start. The kept demo data has:')
        for problem in problems:
            print(f'  {problem}')
        print('For a clean start, run `python3 scripts/demo.py down --reset`, then `python3 scripts/demo.py up`.')


def cmd_up(_args):
    state = load_state()
    if ours(state, state.get('server_pid')):
        print('The demo is already running.\n')
        cmd_status(_args)
        warn_about_demo_chats()
        return
    warn_unverified(state)
    port = state.get('port') or PORT
    if port != PORT:
        print(f'Kept demo data stays on port {port}, because its connectors saved that address. Port {PORT} is not used. For another port, run `down --reset` first.\n')
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(('127.0.0.1', port))
        except OSError:
            other_port = 'run `down --reset` and set COFORGE_DEMO_PORT' if state.get('port') else 'set COFORGE_DEMO_PORT'
            raise SystemExit(f'Port {port} is in use. Stop that process or {other_port}. Nothing was stopped.')
    if not PYTHON.exists() or not (ROOT / 'frontend/dist/index.html').exists():
        raise SystemExit('Set up first: scripts/setup.sh, then `npm run build` in frontend/.')
    DEMO.mkdir(parents=True, exist_ok=True)
    # After a crash, the connectors it started can still be running. New ones would leave them orphaned.
    stuck = stop(state, state.get('watch_pids', []))
    if stuck:
        raise SystemExit(f"Old connector PID {', '.join(map(str, stuck))} has not exited after {STOP_SECONDS} seconds. Nothing was started. Stop it yourself with `kill -9 <PID>`, then run `up` again.")
    state.pop('watch_pids', None)
    state['started'] = {}
    fresh = not state.get('workspace_id')
    code = state.get('signup_code') or secrets.token_urlsafe(12)
    environment = {**os.environ, 'COFORGE_AUTH': 'accounts', 'COFORGE_SIGNUP_CODE': code, 'DATABASE_PATH': str(DEMO / 'demo.db'), 'COFORGE_ALLOWED_HOSTS': os.getenv('COFORGE_ALLOWED_HOSTS', '')}
    log = open(DEMO / 'server.log', 'a')
    server = subprocess.Popen([str(PYTHON), '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', str(port), '--no-access-log'],
                              cwd=ROOT / 'backend', env=environment, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    # Saved at once, so `down` can stop it even if something below fails.
    state.update(server_pid=remember(state, server.pid), signup_code=code, port=port)
    save_state(state)
    for _ in range(100):
        try:
            http('GET', '/health')
            break
        except (urllib.error.URLError, OSError):
            time.sleep(0.1)
    else:
        raise SystemExit(f'The server did not start. See {DEMO / "server.log"}')
    if fresh:
        write_jsonl(CODEX_LOG, codex_session())
        (WEIWEI / '.codex/session_index.jsonl').write_text(json.dumps({'id': CODEX_ID, 'thread_name': CODEX_TITLE, 'updated_at': stamp(0)}) + '\n')
        write_jsonl(CLAUDE_LOG, claude_session())
        weiwei = http('POST', '/auth/register', {'name': 'Weiwei Wu', 'email': 'weiwei@demo.coforge', 'password': PASSWORD, 'signup_code': code})
        workspace = http('POST', '/workspaces', {'name': 'CoForge · synthetic demo', 'description': 'Synthetic demo content. No real teammate activity.'}, weiwei['token'])
        invite = http('POST', f"/workspaces/{workspace['id']}/invites", None, weiwei['token'])
        sophia = http('POST', '/auth/register', {'name': 'Sophia Huang', 'email': 'sophia@demo.coforge', 'password': PASSWORD, 'invite_code': invite['code']})
        for person, home, name in ((weiwei, WEIWEI, "Weiwei's MacBook · demo"), (sophia, SOPHIA, "Sophia's iMac · demo")):
            credential = http('POST', f"/workspaces/{workspace['id']}/connections", {'name': name, 'provider': 'CoForge connector', 'read_context': False, 'can_capture': True, 'can_read_history': True}, person['token'])
            connector(home, 'connect', '--server', address(state), token=credential['token'])
        connector(WEIWEI, 'share', CODEX_TITLE, '--yes')
        connector(SOPHIA, 'share', CLAUDE_TITLE, '--yes')
        state.update(workspace_id=workspace['id'], codex_step=0, claude_step=0)
    state['watch_pids'] = [remember(state, start_watch(WEIWEI, 'weiwei-connector')), remember(state, start_watch(SOPHIA, 'sophia-connector'))]
    save_state(state)
    cmd_status(_args)
    warn_about_demo_chats()


QUESTION = 'Use the CoForge tools to find out what my teammate Sophia decided about how teammates sign in, and who actually decided it. Cite event numbers.'
PUBLISH_PROMPT = 'Summarize "Sync design" from CoForge and publish the summary.'


def assistant_commands(home, prompt=QUESTION):
    """One run of each assistant with the demo's credential. Nothing is written to anyone's real config."""
    script = str(ROOT / 'clients/context_mcp.py')
    # `codex exec` has no one to ask, so it refuses a tool that writes unless that tool is approved here.
    settings = (f'mcp_servers.coforge.command={json.dumps("python3")}', f'mcp_servers.coforge.args=[{json.dumps(script)}]', f'mcp_servers.coforge.env={{HOME={json.dumps(str(home))}}}',
                'mcp_servers.coforge.tools.publish_conversation_summary.approval_mode="approve"')
    codex = coforge.codex_command() + ' exec --ephemeral --skip-git-repo-check -s read-only ' + ' '.join('-c ' + shlex.quote(setting) for setting in settings) + ' ' + shlex.quote(prompt)
    config = json.dumps({'mcpServers': {'coforge': {'command': 'python3', 'args': [script], 'env': {'HOME': str(home)}}}})
    claude = 'claude -p ' + shlex.quote(prompt) + " --no-session-persistence --allowedTools 'mcp__coforge__*' --strict-mcp-config --mcp-config " + shlex.quote(config)
    return codex, claude


def cmd_status(_args):
    state = load_state()
    running = ours(state, state.get('server_pid'))
    if running:
        print(f'Server: running at {address(state)}')
        print(f"Connectors: {sum(ours(state, pid) for pid in state.get('watch_pids', []))} of 2 running")
    elif state.get('server_pid') in unverified(state):
        print('Server: cannot be verified')
    else:
        print('Server: stopped' + (f". Its kept data stays on port {state['port']}." if state.get('port') else ''))
    warn_unverified(state)
    print('\nAll content in this demo is synthetic. Sign in with two separate browser windows:')
    print(f'  Weiwei Wu     weiwei@demo.coforge   {PASSWORD}')
    print(f'  Sophia Huang  sophia@demo.coforge   {PASSWORD}')
    print('\nThen:')
    print('  python3 scripts/demo.py continue     adds a turn to the Codex chat; watch it appear for Sophia')
    print('  python3 scripts/demo.py sophia       adds a turn to the Claude Code chat; watch it appear for Weiwei')
    print(f'  HOME="{SOPHIA}" python3 clients/coforge.py status')
    print(f'  HOME="{WEIWEI}" python3 clients/coforge.py list')
    codex, claude = assistant_commands(WEIWEI)
    print("\nGive an assistant the shared history for one run, as Weiwei's computer. This changes nothing in your own config:")
    print(f'  {codex}')
    print(f'  {claude}')
    print('\nTo see a summary published, run one of these instead:')
    for command in assistant_commands(WEIWEI, PUBLISH_PROMPT):
        print(f'  {command}')
    print('Not `coforge.py mcp-setup` here: what it prints changes your own assistant settings, and those would read your own ~/.coforge.')
    print('\nStop with: python3 scripts/demo.py down')


def cmd_continue(_args):
    state = load_state()
    step = state.get('codex_step', 0)
    records = codex_continuation(step)
    write_jsonl(CODEX_LOG, records, 'a')
    state['codex_step'] = step + 1
    save_state(state)
    print('Weiwei continued the Codex chat: ' + records[0]['payload']['item']['content'][0]['text'])


def cmd_sophia(_args):
    state = load_state()
    step = state.get('claude_step', 0)
    records = claude_continuation(step)
    write_jsonl(CLAUDE_LOG, records, 'a')
    state['claude_step'] = step + 1
    save_state(state)
    print('Sophia continued the Claude Code chat: ' + records[0]['message']['content'])


def cmd_down(args):
    state = load_state()
    warn_unverified(state)
    left_alone = unverified(state)
    stuck = stop(state, [*state.get('watch_pids', []), state.get('server_pid')])
    if stuck:
        raise SystemExit(f"PID {', '.join(map(str, stuck))} has not exited after {STOP_SECONDS} seconds. Nothing was deleted. Run `down` again, or stop it yourself with `kill -9 <PID>`.")
    stopped = 'Stopped what could be verified.' if left_alone else 'Stopped.'
    if not left_alone:  # Otherwise `status` keeps naming them until they are gone.
        for key in ('server_pid', 'watch_pids', 'started'):
            state.pop(key, None)
    if args.reset:
        shutil.rmtree(DEMO, ignore_errors=True)
        print(f'{stopped} Demo data deleted.')
    else:
        save_state(state)
        print(f'{stopped} Demo data kept; `up` resumes it, `down --reset` deletes it.')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('up', 'continue', 'sophia', 'status'):
        commands.add_parser(name)
    commands.add_parser('down').add_argument('--reset', action='store_true')
    args = parser.parse_args()
    {'up': cmd_up, 'continue': cmd_continue, 'sophia': cmd_sophia, 'status': cmd_status, 'down': cmd_down}[args.command](args)


if __name__ == '__main__':
    main()
