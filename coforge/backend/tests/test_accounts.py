"""Real sign-in for a server other computers can reach."""
import concurrent.futures
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from app import accounts, answering, db, main
from app.main import app


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', str(tmp_path / 'team.db'))
    monkeypatch.setenv('COFORGE_AUTH', 'accounts')
    monkeypatch.delenv('COFORGE_SIGNUP_CODE', raising=False)
    accounts._FAILURES.clear()
    with TestClient(app) as client:
        yield client


def founder(client):
    response = client.post('/auth/register', json={'name': 'Weiwei Wu', 'email': 'weiwei@example.com', 'password': 'correct horse'})
    assert response.status_code == 201, response.text
    return {'Authorization': 'Bearer ' + response.json()['token']}


def project(client, auth):
    return client.post('/workspaces', json={'name': 'Team'}, headers=auth).json()['id']


def test_demo_identities_do_not_exist_on_a_team_server(server):
    assert server.get('/auth/config').json()['mode'] == 'accounts'
    assert server.post('/auth/demo-session', json={'user_id': 'sophia'}).status_code == 404
    assert server.get('/me', headers={'Authorization': 'Bearer local-demo-token'}).status_code == 401
    assert server.get('/auth/demo-users').json() == []


def test_a_team_server_never_exposes_its_own_chat_logs(server):
    auth = founder(server)
    wid = project(server, auth)
    assert server.get(f'/workspaces/{wid}/local-conversations', headers=auth).status_code == 404
    assert server.get(f'/workspaces/{wid}/local-conversations/x/preview', headers=auth).status_code == 404
    assert server.post(f'/workspaces/{wid}/conversations/attach', headers=auth, json={'source_id': 'x', 'share_with_project': True}).status_code == 404


def test_registration_creates_account_without_project_access(server, monkeypatch):
    owner = founder(server)
    wid = project(server, owner)
    monkeypatch.setenv('COFORGE_BRIEF_WORKSPACE_ID', wid)
    monkeypatch.setenv('COFORGE_BRIEF_MODEL', 'synthetic-model')
    monkeypatch.setenv('COFORGE_BRIEF_OPENROUTER_KEY', 'unused-synthetic-key')
    monkeypatch.setattr(answering, 'structured_request', lambda *_: pytest.fail('An unrelated project reached the model'))
    assert server.get('/auth/config').json() == {'mode': 'accounts', 'signup_code_required': False}
    body = {'name': 'New person', 'email': 'new@example.test', 'password': 'long enough password'}
    registered = server.post('/auth/register', json=body)
    assert registered.status_code == 201 and registered.json()['workspace_id'] is None
    auth = {'Authorization': 'Bearer ' + registered.json()['token']}
    assert server.get('/me', headers=auth).json()['name'] == body['name']
    assert server.get('/workspaces', headers=auth).json() == []
    for path in ('members', 'conversations', 'device/chats', 'history/export', 'answering'):
        assert server.get(f'/workspaces/{wid}/{path}', headers=auth).status_code == 403
    assert server.post(f'/workspaces/{wid}/agent-pairings', headers=auth).status_code == 403
    assert server.get(f'/workspaces/{wid}/answering', headers=owner).json()['brief_model'] == 'synthetic-model'
    assert server.post(f'/workspaces/{wid}/brief', headers=auth).status_code == 403
    own_project = project(server, auth)
    settings = server.get(f'/workspaces/{own_project}/answering', headers=auth).json()
    assert not settings['configured'] and 'brief_model' not in settings
    server.post(f'/workspaces/{own_project}/conversations/import', headers=auth, json={
        'title': 'Synthetic chat', 'share_with_project': True,
        'export_json': '{"messages":[{"role":"user","content":"We chose blue."}]}',
    }).raise_for_status()
    decisions = server.post(f'/workspaces/{own_project}/decisions', headers=auth)
    assert decisions.status_code == 409 and 'Choose an AI model' in decisions.json()['detail']
    assert server.post('/auth/register', json={**body, 'email': body['email'].upper()}).status_code == 409


def test_invalid_invite_never_falls_back_to_an_ordinary_signup(server):
    body = {'name': 'New person', 'email': 'new@example.test', 'password': 'long enough password'}
    response = server.post('/auth/register', json={**body, 'invite_code': 'wrong-invite', 'signup_code': 'old-config'})
    assert response.status_code == 403 and 'invitation' in response.json()['detail']
    assert server.post('/auth/register', json={**body, 'password': 'short'}).status_code == 422
    with db.connect() as connection:
        for table in ('users', 'auth_sessions', 'memberships'):
            assert connection.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] == 0


def test_invited_teammate_joins_and_reads_the_project(server):
    owner = founder(server)
    wid = project(server, owner)
    other = project(server, owner)
    invite = server.post(f'/workspaces/{wid}/invites', headers=owner).json()
    assert invite['link'] == '/?invite=' + invite['code']
    joined = server.post('/auth/register', json={'name': 'Sophia Huang', 'email': 'sophia@example.com', 'password': 'another long one', 'invite_code': invite['code']})
    assert joined.status_code == 201 and joined.json()['workspace_id'] == wid
    teammate = {'Authorization': 'Bearer ' + joined.json()['token']}
    assert server.get('/me', headers=teammate).json()['name'] == 'Sophia Huang'
    assert [row['id'] for row in server.get('/workspaces', headers=teammate).json()] == [wid]
    assert server.get(f'/workspaces/{other}/members', headers=teammate).status_code == 403
    assert [m['name'] for m in server.get(f'/workspaces/{wid}/members', headers=teammate).json()] == ['Weiwei Wu', 'Sophia Huang'] or \
           {m['name'] for m in server.get(f'/workspaces/{wid}/members', headers=teammate).json()} == {'Weiwei Wu', 'Sophia Huang'}
    # Single use, owner only.
    again = server.post('/auth/register', json={'name': 'Third', 'email': 'third@example.com', 'password': 'another long one', 'invite_code': invite['code']})
    assert again.status_code == 403
    assert server.post(f'/workspaces/{wid}/invites', headers=teammate).status_code == 403
    assert server.get(f'/workspaces/{wid}/invites', headers=teammate).status_code == 403
    used = server.get(f'/workspaces/{wid}/invites', headers=owner).json()[0]
    assert used['used_by_name'] == 'Sophia Huang' and 'code' not in used and 'code_hash' not in used


def test_existing_account_accepts_an_invitation_and_revocation_blocks_it(server):
    owner = founder(server)
    wid = project(server, owner)
    invite = server.post(f'/workspaces/{wid}/invites', headers=owner).json()
    other = server.post('/auth/register', json={'name': 'Other', 'email': 'other@example.com', 'password': 'long enough password'}).json()
    auth = {'Authorization': 'Bearer ' + other['token']}
    assert server.get(f'/workspaces/{wid}/members', headers=auth).status_code == 403
    assert server.post('/invites/accept', headers=auth, json={'code': invite['code']}).json()['id'] == wid
    assert server.get(f'/workspaces/{wid}/members', headers=auth).status_code == 200
    second = server.post(f'/workspaces/{wid}/invites', headers=owner).json()
    assert server.delete('/invites/' + second['id'], headers=owner).status_code == 200
    assert server.post('/invites/accept', headers=auth, json={'code': second['code']}).status_code == 403


def test_login_logout_and_expiry(server):
    founder(server)
    bad = server.post('/auth/login', json={'email': 'weiwei@example.com', 'password': 'wrong password'})
    assert bad.status_code == 401
    good = server.post('/auth/login', json={'email': 'WEIWEI@example.com', 'password': 'correct horse'})
    assert good.status_code == 200
    auth = {'Authorization': 'Bearer ' + good.json()['token']}
    assert server.get('/me', headers=auth).status_code == 200
    with db.connect() as connection:
        connection.execute("UPDATE auth_sessions SET expires_at='2000-01-01T00:00:00.000000Z'")
    assert server.get('/me', headers=auth).status_code == 401
    fresh = server.post('/auth/login', json={'email': 'weiwei@example.com', 'password': 'correct horse'}).json()['token']
    fresh_auth = {'Authorization': 'Bearer ' + fresh}
    assert server.post('/auth/logout', headers=fresh_auth).status_code == 200
    assert server.get('/me', headers=fresh_auth).status_code == 401


def test_repeated_wrong_passwords_lock_the_account_briefly(server):
    founder(server)
    for _ in range(accounts.MAX_FAILURES):
        assert server.post('/auth/login', json={'email': 'weiwei@example.com', 'password': 'wrong password'}).status_code == 401
    assert server.post('/auth/login', json={'email': 'weiwei@example.com', 'password': 'correct horse'}).status_code == 429



def test_tracking_failed_attempts_cannot_grow_forever(monkeypatch):
    monkeypatch.setattr(accounts, 'MAX_TRACKED_ATTEMPTS', 3)
    monkeypatch.setattr(accounts, '_FAILURES', {})
    for key in ('a', 'b', 'c', 'd', 'e'):
        accounts.reserve_attempt(key)
    assert list(accounts._FAILURES) == ['c', 'd', 'e']


def test_concurrent_guesses_cannot_outrun_the_limit(server, monkeypatch):
    founder(server)
    checks, original = [], accounts.verify_password

    def counted(*args):
        checks.append(1)
        time.sleep(0.01)  # Hold the race open, as a real password hash does.
        return original(*args)

    def guess(_):
        try:
            accounts.login(accounts.LoginInput(email='weiwei@example.com', password='wrong password'))
        except HTTPException as error:
            return error.status_code

    monkeypatch.setattr(accounts, 'verify_password', counted)
    with concurrent.futures.ThreadPoolExecutor(max_workers=32) as executor:
        statuses = list(executor.map(guess, range(120)))
    assert len(checks) == accounts.MAX_FAILURES
    assert statuses.count(401) == accounts.MAX_FAILURES and statuses.count(429) == 120 - accounts.MAX_FAILURES


def test_unknown_emails_are_limited_the_same_way(server):
    for _ in range(accounts.MAX_FAILURES):
        assert server.post('/auth/login', json={'email': 'nobody@example.com', 'password': 'wrong password'}).status_code == 401
    assert server.post('/auth/login', json={'email': 'nobody@example.com', 'password': 'wrong password'}).status_code == 429


def test_success_resets_the_count_and_can_be_the_last_allowed_attempt(server):
    founder(server)
    wrong, right = {'email': 'weiwei@example.com', 'password': 'wrong password'}, {'email': 'weiwei@example.com', 'password': 'correct horse'}
    for _ in range(accounts.MAX_FAILURES - 1):
        assert server.post('/auth/login', json=wrong).status_code == 401
    assert server.post('/auth/login', json=right).status_code == 200
    assert 'weiwei@example.com' not in accounts._FAILURES
    for _ in range(accounts.MAX_FAILURES - 1):
        assert server.post('/auth/login', json=wrong).status_code == 401
    assert server.post('/auth/login', json=right).status_code == 200


def test_an_expired_lockout_is_cleared(server):
    founder(server)
    wrong, right = {'email': 'weiwei@example.com', 'password': 'wrong password'}, {'email': 'weiwei@example.com', 'password': 'correct horse'}
    for _ in range(accounts.MAX_FAILURES):
        server.post('/auth/login', json=wrong)
    assert server.post('/auth/login', json=right).status_code == 429
    count, until = accounts._FAILURES['weiwei@example.com']
    assert count == 0 and until > time.monotonic()
    accounts._FAILURES['weiwei@example.com'] = (count, time.monotonic() - 1)
    assert server.post('/auth/login', json=wrong).status_code == 401
    assert accounts._FAILURES['weiwei@example.com'] == (1, 0)  # A fresh count, not one guess from another lockout.
    assert server.post('/auth/login', json=right).status_code == 200


def test_obsolete_signup_code_is_accepted_and_grants_no_access(server, monkeypatch):
    monkeypatch.setenv('COFORGE_SIGNUP_CODE', 'unused-legacy-setting')
    project(server, founder(server))
    body = {'name': 'New person', 'email': 'new@example.test', 'password': 'long enough password', 'signup_code': '任意'}
    assert server.post('/auth/register', json={**body, 'invite_code': '无效'}).status_code == 403
    result = server.post('/auth/register', json=body)
    assert result.status_code == 201 and result.json()['workspace_id'] is None
    assert server.get('/workspaces', headers={'Authorization': 'Bearer ' + result.json()['token']}).json() == []


def test_a_non_ascii_bearer_token_is_rejected_on_a_team_server(server):
    assert server.get('/me', headers={'Authorization': 'Bearer caf\u00e9'.encode('latin-1')}).status_code == 401


def test_passwords_and_tokens_are_never_stored_in_clear(server):
    auth = founder(server)
    wid = project(server, auth)
    invite = server.post(f'/workspaces/{wid}/invites', headers=auth).json()
    with db.connect() as connection:
        dump = '\n'.join(connection.iterdump())
    assert 'correct horse' not in dump and auth['Authorization'].split()[1] not in dump and invite['code'] not in dump


def test_extra_hosts_are_only_trusted_when_configured(server):
    assert server.get('/health', headers={'Host': 'attacker.example'}).status_code == 400


def test_readiness_requires_the_website_and_an_initialized_database(server, tmp_path, monkeypatch):
    site = tmp_path / 'site'
    site.mkdir()
    index = site / 'index.html'
    monkeypatch.setattr(main, '_SITE', site)
    for content in (None, ''):
        if content is not None:
            index.write_text(content)
        assert server.get('/api/ready').status_code == 503
    index.write_text('<!doctype html>')
    response = server.get('/api/ready')
    assert response.status_code == 200 and response.json() == {'status': 'ready'}
    assert response.headers['cache-control'] == 'no-store'

    missing_db = tmp_path / 'missing.db'
    monkeypatch.setattr(db, 'DB_PATH', str(missing_db))
    response = server.get('/api/ready')
    assert response.status_code == 503 and response.json() == {'status': 'unavailable'}
    assert not missing_db.exists()
    missing_db.touch()
    assert server.get('/api/ready').status_code == 503
    assert server.get('/api/health').status_code == 200


def test_busy_password_hashing_recovers_without_a_signup_lockout(server, monkeypatch):
    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(accounts, '_REGISTER_HASH_SLOTS', slots)
    body = {'name': 'New person', 'email': 'new@example.test', 'password': 'long enough password'}
    with slots:
        busy = server.post('/auth/register', json=body)
    assert busy.status_code == 429 and busy.headers['Retry-After'] == '1'
    assert server.post('/auth/register', json=body).status_code == 201


def test_invitation_revoked_during_password_hashing_cannot_create_or_enroll_account(server, monkeypatch):
    owner = founder(server)
    wid = project(server, owner)
    invite = server.post(f'/workspaces/{wid}/invites', headers=owner).json()
    real_hash = accounts.hash_password

    def revoke_during_hash(password):
        with db.connect() as connection:
            connection.execute("UPDATE invites SET revoked_at='2026-01-01' WHERE id=?", (invite['id'],))
        return real_hash(password)

    monkeypatch.setattr(accounts, 'hash_password', revoke_during_hash)
    body = {'name': 'New person', 'email': 'new@example.test', 'password': 'long enough password', 'invite_code': invite['code']}
    assert server.post('/auth/register', json=body).status_code == 403
    with db.connect() as connection:
        assert connection.execute('SELECT count(*) FROM users').fetchone()[0] == 1
        assert connection.execute('SELECT count(*) FROM auth_sessions').fetchone()[0] == 1
        assert connection.execute('SELECT count(*) FROM memberships').fetchone()[0] == 1
        assert connection.execute('SELECT used_by FROM invites WHERE id=?', (invite['id'],)).fetchone()[0] is None


def test_revoking_a_used_invitation_says_there_is_nothing_to_revoke(server):
    auth = founder(server)
    wid = project(server, auth)
    invite = server.post(f'/workspaces/{wid}/invites', headers=auth).json()
    joined = server.post('/auth/register', json={'name': 'Sophia', 'email': 's@example.com', 'password': 'long enough password', 'invite_code': invite['code']})
    assert joined.status_code == 201
    assert server.delete(f"/invites/{invite['id']}", headers=auth).status_code == 409
    fresh = server.post(f'/workspaces/{wid}/invites', headers=auth).json()
    assert server.delete(f"/invites/{fresh['id']}", headers=auth).json()['status'] == 'revoked'


def test_opening_your_own_used_invitation_again_is_not_an_error_while_you_are_a_member(server):
    auth = founder(server)
    wid = project(server, auth)
    code = server.post(f'/workspaces/{wid}/invites', headers=auth).json()['code']
    joined = server.post('/auth/register', json={'name': 'Sophia Huang', 'email': 'sophia@example.com', 'password': 'correct horse', 'invite_code': code}).json()
    sophia = {'Authorization': 'Bearer ' + joined['token']}
    again = server.post('/invites/accept', json={'code': code}, headers=sophia)
    assert again.status_code == 200 and again.json()['id'] == wid and again.json()['already_member'] is True
    # Nobody else can use it, and being removed is not undone by keeping the link.
    third = server.post('/auth/register', json={'name': 'Other', 'email': 'other@example.com', 'password': 'correct horse'}).json()
    assert server.post('/invites/accept', json={'code': code}, headers={'Authorization': 'Bearer ' + third['token']}).status_code == 403
    assert server.delete(f"/workspaces/{wid}/members/{joined['user_id']}", headers=auth).status_code == 200
    assert server.post('/invites/accept', json={'code': code}, headers=sophia).status_code == 403


def run_serve(tmp_path, **settings):
    # The script's own tree around a stand-in for the server, so nothing starts and nothing is built.
    (tmp_path / 'scripts').mkdir()
    shutil.copy(Path(__file__).resolve().parents[2] / 'scripts/serve.sh', tmp_path / 'scripts/serve.sh')
    (tmp_path / '.venv/bin').mkdir(parents=True)
    # Records that it ran so a refusal can be shown to come before the server.
    (tmp_path / '.venv/bin/python').write_text('#!/bin/sh\ntouch "$0.ran"\nexit 0\n')
    (tmp_path / '.venv/bin/python').chmod(0o755)
    (tmp_path / 'frontend/dist').mkdir(parents=True)
    (tmp_path / 'frontend/dist/index.html').write_text('x')
    (tmp_path / 'backend').mkdir()
    environment = {'PATH': os.environ['PATH'], **settings}
    return subprocess.run(['bash', str(tmp_path / 'scripts/serve.sh')], env=environment, capture_output=True, text=True, timeout=20)


def server_ran(tmp_path):
    return (tmp_path / '.venv/bin/python.ran').exists()


@pytest.mark.parametrize('host,allowed,shown', [('0.0.0.0', '192.168.1.20,a.example.com', 'http://192.168.1.20:8010'), ('::', ' 192.168.1.20 ', 'http://192.168.1.20:8010'), ('127.0.0.1', '', 'http://127.0.0.1:8010')])
def test_serve_prints_an_address_that_can_be_opened(tmp_path, host, allowed, shown):
    result = run_serve(tmp_path, COFORGE_HOST=host, COFORGE_ALLOWED_HOSTS=allowed)
    assert result.returncode == 0 and shown in result.stdout and '0.0.0.0' not in result.stdout and server_ran(tmp_path)


@pytest.mark.parametrize('host', ['0.0.0.0', '::'])
@pytest.mark.parametrize('allowed', ['', ' , '])
def test_serve_refuses_to_listen_widely_with_no_allowed_hosts(tmp_path, host, allowed):
    result = run_serve(tmp_path, COFORGE_HOST=host, COFORGE_ALLOWED_HOSTS=allowed)
    assert result.returncode == 1 and 'COFORGE_ALLOWED_HOSTS is empty' in result.stderr and not server_ran(tmp_path)


def test_serve_says_to_open_the_tunnel_not_this_computer(tmp_path):
    result = run_serve(tmp_path, COFORGE_ALLOWED_HOSTS='your.host.example,*.example.test')
    assert result.returncode == 0 and server_ran(tmp_path)
    assert 'CoForge team server: https://your.host.example ' in result.stdout and 'Open https://your.host.example, not 127.0.0.1' in result.stdout


def test_serve_prints_the_first_address_that_can_be_opened_and_a_wildcard_is_not_one(tmp_path):
    result = run_serve(tmp_path, COFORGE_ALLOWED_HOSTS='*.example.test,your.host.example')
    assert result.returncode == 0 and 'Open https://your.host.example, not 127.0.0.1' in result.stdout


def test_serve_with_only_a_wildcard_names_it_instead_of_an_address(tmp_path):
    result = run_serve(tmp_path, COFORGE_ALLOWED_HOSTS='*.example.test')
    assert result.returncode == 0 and 'http://' not in result.stdout and 'Open the address that matches *.example.test, not 127.0.0.1' in result.stdout


BAD_ALLOWED_HOSTS = [('https://team.example.test', 'scheme'), ('team.example.test/path', 'scheme or a path'), ('192.168.1.20:8010', 'port'), ('team.example.test,192.168.1.20:8010', 'port'),
                     ('*', 'malformed wildcard'), ('*example.test', 'malformed wildcard'), ('*.', 'malformed wildcard'), ('**.example.test', 'malformed wildcard'),
                     ('*.*.example.test', 'malformed wildcard'), ('team.*.test', 'malformed wildcard'), ('team.example.*', 'malformed wildcard')]


@pytest.mark.parametrize('allowed,why', BAD_ALLOWED_HOSTS)
def test_serve_refuses_an_allowed_host_that_could_never_match(tmp_path, allowed, why):
    result = run_serve(tmp_path, COFORGE_ALLOWED_HOSTS=allowed)
    assert result.returncode == 1 and why in result.stderr and 'COFORGE_ALLOWED_HOSTS' in result.stderr and not server_ran(tmp_path)


@pytest.mark.parametrize('allowed,why', BAD_ALLOWED_HOSTS)
def test_the_server_itself_refuses_the_same_allowed_hosts(monkeypatch, allowed, why):
    monkeypatch.setenv('COFORGE_AUTH', 'accounts')
    monkeypatch.setenv('COFORGE_ALLOWED_HOSTS', allowed)
    with pytest.raises(SystemExit, match=why):
        main.allowed_hosts()
    monkeypatch.setenv('COFORGE_AUTH', 'demo')  # Demo mode ignores the setting, so it has nothing to refuse.
    assert main.allowed_hosts() == ['127.0.0.1', 'localhost', 'testserver']


@pytest.mark.parametrize('allowed', ['team.example.test', '*.example.test', '192.168.1.20', ' team.example.test , *.example.test '])
def test_the_allowed_hosts_people_should_use_are_accepted(monkeypatch, allowed):
    monkeypatch.setenv('COFORGE_AUTH', 'accounts')
    monkeypatch.setenv('COFORGE_ALLOWED_HOSTS', allowed)
    assert [host.strip() for host in allowed.split(',')] == main.allowed_hosts()[3:]


def test_a_malformed_wildcard_stops_uvicorn_instead_of_answering_500(tmp_path):
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    environment = {**os.environ, 'COFORGE_AUTH': 'accounts', 'COFORGE_ALLOWED_HOSTS': '*example.test', 'DATABASE_PATH': str(tmp_path / 'hosts.db')}
    server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', str(port), '--log-level', 'warning'],
                              cwd=Path(__file__).resolve().parents[1], env=environment, stderr=subprocess.PIPE, text=True)
    try:
        _, said = server.communicate(timeout=30)
        assert server.returncode == 1 and 'malformed wildcard' in said and 'Traceback' not in said
    finally:
        if server.poll() is None:
            server.terminate()
            server.wait(timeout=5)


@pytest.mark.parametrize('settings', [{}, {'COFORGE_SIGNUP_CODE': ' '}, {'COFORGE_SIGNUP_CODE': 'pick-something-private'}])
def test_serve_can_start_without_a_signup_secret(tmp_path, settings):
    assert run_serve(tmp_path, **settings).returncode == 0 and server_ran(tmp_path)


def test_direct_start_ignores_legacy_signup_setting_and_demo_mode_has_no_registration(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', str(tmp_path / 'team.db'))
    monkeypatch.setenv('COFORGE_SIGNUP_CODE', ' ')
    body = {'name': 'New person', 'email': 'new@example.test', 'password': 'long enough password'}
    monkeypatch.setenv('COFORGE_AUTH', 'demo')
    with TestClient(app) as client:
        assert client.post('/auth/register', json=body).status_code == 404
    monkeypatch.setenv('COFORGE_AUTH', 'accounts')
    with TestClient(app) as client:
        assert client.post('/auth/register', json=body).status_code == 201


def test_someone_already_in_a_project_does_not_spend_its_invitation(server):
    owner = founder(server)
    wid = project(server, owner)
    code = server.post(f'/workspaces/{wid}/invites', headers=owner).json()['code']
    checked = server.post('/invites/accept', json={'code': code}, headers=owner)
    assert checked.status_code == 200 and checked.json()['already_member'] is True and checked.json()['id'] == wid
    row = next(i for i in server.get(f'/workspaces/{wid}/invites', headers=owner).json())
    assert row['used_at'] is None and row['used_by'] is None
    joined = server.post('/auth/register', json={'name': 'Sophia Huang', 'email': 'sophia@example.com', 'password': 'correct horse', 'invite_code': code})
    assert joined.status_code == 201 and joined.json()['workspace_id'] == wid
    sophia = {'Authorization': 'Bearer ' + joined.json()['token']}
    second = server.post(f'/workspaces/{wid}/invites', headers=owner).json()['code']
    assert server.post('/invites/accept', json={'code': second}, headers=sophia).json()['already_member'] is True
    members = {m['user_id']: m['role'] for m in server.get(f'/workspaces/{wid}/members', headers=owner).json()}
    assert sorted(members.values()) == ['member', 'owner'], 'Nobody changed role'
    other = server.post('/auth/register', json={'name': 'Other', 'email': 'other@example.com', 'password': 'correct horse', 'invite_code': second})
    assert other.status_code == 201, 'The second link still works for the teammate it was for'
    assert server.post('/invites/accept', json={'code': second}, headers=sophia).status_code == 403, 'A link someone else spent is dead, for a member too'


def test_after_being_removed_a_live_link_is_a_new_join_again_and_is_spent(server):
    owner = founder(server)
    wid = project(server, owner)
    first = server.post(f'/workspaces/{wid}/invites', headers=owner).json()['code']
    joined = server.post('/auth/register', json={'name': 'Sophia Huang', 'email': 'sophia@example.com', 'password': 'correct horse', 'invite_code': first}).json()
    sophia = {'Authorization': 'Bearer ' + joined['token']}
    spare = server.post(f'/workspaces/{wid}/invites', headers=owner).json()['code']
    assert server.post('/invites/accept', json={'code': spare}, headers=sophia).json()['already_member'] is True
    assert server.delete(f"/workspaces/{wid}/members/{joined['user_id']}", headers=owner).status_code == 200
    # Removal doesn't revoke a link. Using a live one is a new join and spends it, as for anyone.
    rejoined = server.post('/invites/accept', json={'code': spare}, headers=sophia)
    assert rejoined.status_code == 200 and 'already_member' not in rejoined.json()
    assert server.post('/invites/accept', json={'code': spare}, headers=owner).status_code == 403


def test_capitals_in_an_allowed_host_still_match(monkeypatch):
    from app.main import allowed_hosts
    monkeypatch.setenv('COFORGE_AUTH', 'accounts')
    monkeypatch.setenv('COFORGE_ALLOWED_HOSTS', 'Team.Example.COM')
    assert 'team.example.com' in allowed_hosts()
