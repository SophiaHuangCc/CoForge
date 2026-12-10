"""What the adapters capture from real log shapes, and what they must never capture."""
import json
import os
import random
import time
import pytest
from fixtures_logs import AGENTS_FILE, ANNOTATIONS, BROWSER_CONTEXT, HEARTBEAT, append_log, claude_records, claude_user_records, codex_records, codex_subthread, codex_turn, codex_user_records, write_log
from app import conversation_sources as sources


def by_kind(events, kind):
    return [event for event in events if event['kind'] == kind]


def test_codex_keeps_what_people_typed_and_the_visible_tool_trail():
    events = sources.parse_events(codex_records(), 'codex')
    text = json.dumps(events)
    assert [e['content'] for e in by_kind(events, 'message') if e['role'] == 'user'] == ['Which database should we use for sync?']
    for private in ('private machine details', 'Hidden developer instruction', 'opaque-private-reasoning', 'AAAA', 'opaque"'):
        assert private not in text
    calls, results = by_kind(events, 'tool_call'), by_kind(events, 'tool_result')
    assert [c['tool_name'] for c in calls] == ['exec_command', 'apply_patch']
    assert [r['tool_name'] for r in results] == ['exec_command', 'apply_patch']
    assert results[0]['call_id'] == calls[0]['call_id'] == 'call-1'
    assert '[image not synced]' in results[0]['content']
    assert calls[1]['meta']['files'] == ['backend/app/history.py']
    assert 'abc123456789' not in text and 'grep -rn sqlite' in calls[0]['meta']['command']
    assert any('compacted' in e['content'] for e in by_kind(events, 'event')) and any('interrupted' in e['content'] for e in by_kind(events, 'event'))


def test_codex_without_user_items_falls_back_but_still_drops_injected_context():
    records = [record for record in codex_records() if record.get('type') != 'event_msg']
    records.append({'type': 'response_item', 'payload': {'id': 'plain', 'type': 'message', 'role': 'user', 'content': [{'type': 'input_text', 'text': 'A typed question'}]}})
    humans = [e['content'] for e in sources.parse_events(records, 'codex') if e['role'] == 'user']
    assert humans == ['A typed question']


def test_claude_separates_people_from_automation_and_never_stores_thinking():
    events = sources.parse_events(claude_records(), 'claude')
    text = json.dumps(events)
    humans = [e['content'] for e in events if e['kind'] == 'message' and e['role'] == 'user']
    assert humans == ['How should teammates sign in?', 'Also keep demo sign-in local.']
    for private in ('Private thinking', 'Injected reminder', 'Skill instructions', 'private environment', 'Subagent internal step', 'QUJD'):
        assert private not in text
    call = by_kind(events, 'tool_call')[0]
    result = by_kind(events, 'tool_result')[0]
    assert call['tool_name'] == result['tool_name'] == 'Edit' and call['meta']['files'] == ['/work/coforge/auth.py']
    assert result['meta']['is_error'] is True and result['call_id'] == 'toolu_1'
    markers = ' '.join(e['content'] for e in by_kind(events, 'event'))
    assert 'Background job finished' in markers and '/review' in markers and 'compacted' in markers


def test_messages_only_detail_leaves_no_tool_activity():
    events = sources.parse_events(claude_records(), 'claude', detail='messages')
    assert {e['kind'] for e in events} == {'message'}


def test_oversized_output_records_exactly_what_was_cut():
    record = {'type': 'response_item', 'payload': {'id': 'big', 'type': 'function_call_output', 'call_id': 'c', 'output': 'START' + 'x' * 2_000_000 + 'END'}}
    event = sources.parse_events([record], 'codex')[0]
    assert event['truncated'] is True and event['full_chars'] == 2_000_008
    assert len(event['content']) < sources.MAX_EVENT_CHARS + 100
    assert event['content'].startswith('START') and event['content'].endswith('END') and 'characters not synced' in event['content']


def test_broken_unicode_in_a_log_cannot_break_hashing_or_storage():
    record = {'type': 'response_item', 'payload': {'id': 'u', 'type': 'function_call_output', 'call_id': 'c', 'output': 'half an emoji \ud83d here'}}
    event = sources.parse_events([record], 'codex')[0]
    assert sources.event_hash(event) and event['content'].encode('utf-8')


def test_redaction_covers_more_credentials_and_is_stable_for_hashing():
    values = ['ghp_' + 'a' * 36, 'github_pat_' + 'b' * 30, 'hf_' + 'c' * 30, 'xoxb-' + '1' * 20, 'AKIA' + 'D' * 16, 'AIza' + 'e' * 35,
              'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.c2lnbmF0dXJlMTIz', 'sk-proj-' + 'f' * 30, 'cf_session_' + 'g' * 30,
              'postgres://admin:hunter2secret@db.example.com/app', '-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----']
    for value in values:
        once = sources.redact('value ' + value)
        assert value not in once and sources.redact(once) == once
    assert 'hunter2secret' not in sources.redact(values[9]) and 'db.example.com' in sources.redact(values[9])


def test_redaction_leaves_surrounding_punctuation_intact():
    assert sources.redact('such as `API_TOKEN=abc123456789` are hidden') == 'such as `API_TOKEN=[REDACTED]` are hidden'
    assert sources.redact('call(PASSWORD=hunter2hunter2); next') == 'call(PASSWORD=[REDACTED]); next'


CANARY = 'canary9value'


def test_redaction_consumes_quoted_and_escaped_values_through_the_closing_quote():
    for text, expected in [
        ('export API_KEY="abc"', 'export API_KEY="[REDACTED]"'),
        ('export API_KEY=\\"abc\\"', 'export API_KEY=\\"[REDACTED]\\"'),
        ('export API_KEY=\\\\"abc\\\\"', 'export API_KEY=\\\\"[REDACTED]\\\\"'),
        ('\\"password\\":\\"x\\"', '\\"password\\":\\"[REDACTED]\\"'),
        ('\\\\\\"password\\\\\\":\\\\\\"x\\\\\\"', '\\\\\\"password\\\\\\":\\\\\\"[REDACTED]\\\\\\"'),
        ('PASSWORD="two words" next', 'PASSWORD="[REDACTED]" next'),
        ("PASSWORD='two words' next", "PASSWORD='[REDACTED]' next"),
        ('{"password": "has \\" inside", "user": "bob"}', '{"password": "[REDACTED]", "user": "bob"}'),
        ('TOKEN="no closing quote at all', 'TOKEN="[REDACTED]'),
        ('token = b"abc"', 'token = b"[REDACTED]"'),
        ('the token: `abc123` here', 'the token: `[REDACTED]` here'),
        ('**Password:** hunter2', '**Password:** [REDACTED]'),
        ("env['API_KEY'] = 'abc'", "env['API_KEY'] = '[REDACTED]'"),
        ('password: str = "hunter2"', 'password: str = "[REDACTED]"'),
        ('token: Optional[str] = "hunter2"', 'token: Optional[str] = "[REDACTED]"'),
        ('{"cmd": "export TOKEN=abc\\nnext line"}', '{"cmd": "export TOKEN=[REDACTED]\\nnext line"}'),
        ('redis://:pass9word@cache:6379/0', 'redis://:[REDACTED]@cache:6379/0'),
        ('postgres://u:p@ss@db/app', 'postgres://u:[REDACTED]@db/app'),
        ('Authorization: Basic dXNlcjpwYXNzd29yZA==', 'Authorization: Basic [REDACTED]'),
    ]:
        assert sources.redact(text) == expected


def test_redaction_covers_every_secret_name_in_every_written_form():
    names = ['AWS_SECRET_ACCESS_KEY', 'SECRET_KEY', 'STRIPE_SECRET_KEY', 'client_secret', 'clientSecret', 'access_token', 'accessToken', 'refresh_token', 'auth_token', 'private_key', 'privateKey',
             'access_key', 'apikey', 'apiKey', 'api-key', 'x-api-key', 'api_key', 'passwd', 'DB_PASSWD', 'pwd', 'PGPASSWORD', 'password', 'secret', 'token', 'DB_PASS', 'API_KEY_2']
    forms = ['{name}={value}', '{name} = {value}', '{name}: {value}', '{name}="{value} second9"', "{name}='{value} second9'", '"{name}": "{value} second9"', "'{name}': '{value} second9'",
             '\\"{name}\\":\\"{value} second9\\"', 'export {name}=\\"{value} second9\\"', '{{"cmd": "export {name}={value}"}}', '--{name}={value}', '{name}:={value}', '{name} => "{value}"']
    for name in names:
        for form in forms:
            text = form.format(name=name, value=CANARY)
            assert CANARY not in sources.redact(text) and 'second9' not in sources.redact(text), text


def test_redaction_catches_more_token_shapes():
    for value in ['sk_live_' + 'a1' * 12, 'sk_test_' + 'b2' * 12, 'rk_live_' + 'c3' * 12, 'npm_' + 'd4' * 18, 'glpat-' + 'e5' * 10, 'ya29.' + 'f6' * 15, 'ASIA' + 'G' * 16, 'AKIA' + 'H' * 16]:
        for text in (value, f'see {value} here', f'"{value}"', f'x={value},'):
            assert value not in sources.redact(text)


def test_only_names_that_end_in_a_secret_word_count():
    for text in ['token_count=5', 'max_tokens: 100', 'tokens=3', 'secret_santa: bob', 'tokenizer=abc', 'passwordless: yes', 'token-based: yes', 'secretary: Ann',
                 'input_tokens = 12', 'password_hint: blue', 'bash: /etc/passwd: Permission denied', 'Token::new(abc)']:
        assert sources.redact(text) == text


def test_secrets_in_real_tool_call_shapes_leave_no_trace():
    command = 'export API_KEY="abc 123" && mysql --password="hun ter2" && TOKEN=\'tok_abc\' curl -d \'{"password":"pw_one","api_key":"pw_two"}\' https://x'
    codex = [{'type': 'response_item', 'payload': {'id': 'c', 'type': 'function_call', 'name': 'exec', 'call_id': '1', 'arguments': json.dumps({'cmd': command})}}]
    claude = [{'type': 'assistant', 'uuid': 'a', 'message': {'content': [{'type': 'tool_use', 'id': 't', 'name': 'Bash', 'input': {'command': command}}]}}]
    for events in (sources.parse_events(codex, 'codex'), sources.parse_events(claude, 'claude')):
        text = json.dumps(events)
        for secret in ('abc 123', 'hun ter2', 'tok_abc', 'pw_one', 'pw_two'):
            assert secret not in text
        assert events[0]['content'] == sources.redact(events[0]['content'])


def test_redaction_leaves_ordinary_code_and_prose_alone():
    for text in [
        'def login(password: str, token: str) -> Session:',
        'interface Creds { password: string; token?: string; secret: string }',
        'def f(password: str = None, token: Optional[str] = None, secret: optional[Dict[str, str]] = None): pass',
        'password: int', 'password: bool', 'password: bytes', 'password: none', 'token = null', 'secret: true', 'secret: false', 'token: undefined', 'token: any', 'token: str | None', 'password: &str',
        'password: <your-password>', 'password: <your password here>', 'token=...', 'password: ***', 'pwd=xxx', '"token": "<token>"', '"password": "..."',
        'TOKEN=$TOKEN', 'TOKEN=${TOKEN}', '"password": "${PASSWORD}"', 'password=%s', 'password=%(password)s', 'secret={secret}', 'secret={...}', 'password = f"{password}"', '"token": "{{ secrets.TOKEN }}"',
        'token = get_token()', 'token = request.headers.get("x")', 'password = getpass.getpass()', 'token = self.token', 'api_key = os.environ["KEY"]', 'secret = os.environ', 'token = process.env.TOKEN', 'token = config["token"]',
        'client = Client(api_key=api_key, token=token)', 'if not token: return None', 'token = await fetch_it()', 'token: {', '"token": [',
        'Password:\nPlease enter it on the next page', '"Password:\\nPlease enter"', 'Secret:\n\nThe next line',
        'The Bearer authentication scheme is standard.', 'Bearer tokens are short-lived', 'bearer authentication', 'use sk-learn-contrib-imbalanced here',
        'We agreed on invitations and passwords.', 'token_count', 'an API key is required',
    ]:
        assert sources.redact(text) == text, text


def test_literal_values_are_still_redacted_where_doubt_remains():
    for text, expected in [
        ('password: hunter2', 'password: [REDACTED]'), ('Password: hunter', 'Password: [REDACTED]'), ('password=hunter2.', 'password=[REDACTED]'),
        ('"password": "str(ing"', '"password": "[REDACTED]"'), ('"password": "a.b"', '"password": "[REDACTED]"'), ('token=hunter2.secret', 'token=[REDACTED]'),
        ('Authorization: Bearer abc.def-123', 'Authorization: Bearer [REDACTED]'), ('Bearer ' + 'a' * 32, 'Bearer [REDACTED]'), ('Bearer abc_def', 'Bearer [REDACTED]'),
    ]:
        assert sources.redact(text) == expected


def test_a_mention_of_the_reminder_tag_does_not_eat_the_conversation():
    mention = 'if "<system-reminder>" in text:\n    print("the real code stays")\n'
    assert sources.redact(mention) == mention
    assert sources.redact(mention + 'more\n<system-reminder>injected</system-reminder>\nend') == mention + 'more\n\nend'
    assert sources.redact('a <system-reminder>one</system-reminder> b <system-reminder>two</system-reminder> c') == 'a  b  c'
    assert sources.redact('<system-reminder>' + 'x' * 58_000 + '</system-reminder>kept') == 'kept'
    too_long = '<system-reminder> ' + 'prose ' * 30_000 + '</system-reminder>'
    assert sources.redact(too_long) == too_long


def test_removing_a_reminder_cannot_leave_another_behind():
    joined = '<system-<system-reminder>x</system-reminder>reminder>y</system-reminder>end'
    assert sources.redact(joined) == 'end'
    deep = '<system-' * 30 + '<system-reminder>x</system-reminder>' + 'reminder>y</system-reminder>' * 30 + 'end'
    once = sources.redact(deep)
    assert sources.redact(once) == once and 'end' in once


ADVERSARIAL_UNITS = ['a-', 'A', 'eyJ-', 'eyJ', '-eyJ', 'eyJaaaaaaaaaaaaa.', 'eyJaaaaaaaaaaaaa.-', ':', '/', ':/', '://', 'a://', 'a://b:', '@', 'x@', '.', '_', '-', ' ', '\n', '"', "'", '`', '\\', '<', '< ', '{', '${', '$',
                     '<system-reminder>', '</system-reminder>', '<system-reminder>' + 'x' * 64, '-----BEGIN PRIVATE KEY-----', 'Bearer ', 'Bearer a', 'bearer\t', 'token', 'token ', 'token=', 'token:', 'token:\n', 'token\t=', 'password:',
                     'token="', 'token=\'"', 'token=\\"', 'token=\\', 'token: str = ', 'token: optional[', 'token: bearer ', 'authorization: basic ', 'sk-', 'sk-a-', 'sk_live_', 'rk_test_', 'cf_agent_', 'ghp_', 'github_pat_', 'hf_',
                     'xoxb-', 'npm_', 'glpat-', 'ya29.', 'AKIA', 'ASIA', 'AIza',
                     'curl ', 'curl -u "', 'curl -u "a:', 'curl \\\n', 'http -a ', 'mysql ', 'redis-cli ', 'sshpass ', 'sshpass ;', 'docker login \\\n', "PASSWORD '", 'PASSWORD(', 'SET PASSWORD ', 'IDENTIFIED BY "',
                     'machine x login ', 'machine x login y password ', 'LS0tLS1CRUdJTi aaaaaaaaaaaaaaaa ', '"auth":"a', 'client-key-data: ', '_auth=', 'a:1:b:c:', 'a:1:', 'x("', 'f("token", "a', 'token: A<', 'token: &', 'TOKEN_TOKEN_', 'SECRET_A_B_C_D_E_F', 'token:-', 'token="{', 'data:image/png;base64,']


def test_redaction_stays_linear_on_adversarial_events():
    size = 200_000
    texts = [(unit * (size // len(unit) + 1))[:size] for unit in ADVERSARIAL_UNITS]
    texts += ['<system-reminder>' + 'x' * size, '-----BEGIN PRIVATE KEY-----' + 'x' * size, 'token="' + 'x' * size, 'eyJ' + 'a' * size, 'eyJaaaaaaaaaaaaa.' + 'a' * size, 'a://b:' + 'x' * size,
              ('token="' + 'x' * 5000 + '\n') * 39, ('<system-reminder>' + 'x' * 119_000) * 2, ('a' * 1000 + '-') * 199]
    for text in texts:
        started = time.perf_counter()
        once = sources.redact(text)
        elapsed = time.perf_counter() - started
        assert elapsed < 1, (text[:40], elapsed)
        assert sources.redact(once) == once, text[:40]


def test_tag_stripping_on_markers_stays_linear():
    record = {'type': 'user', 'uuid': 'u', 'origin': {'kind': 'task-notification'}, 'message': {'content': '<' * 200_000}}
    started = time.perf_counter()
    sources.parse_events([record], 'claude')
    assert time.perf_counter() - started < 1


INJECTED_THEN_TYPED = [
    (HEARTBEAT, None),
    (AGENTS_FILE, None),
    ('<environment_context>\n<cwd>/work</cwd>\n</environment_context>', None),
    ('<user_instructions>Synthetic rules</user_instructions>', None),
    ('<turn_aborted>Synthetic note</turn_aborted>', None),
    ('<external_browser_tabs>a tab</external_browser_tabs>', None),
    ('<external_codex_apps_open_page>page</external_codex_apps_open_page>', None),
    (BROWSER_CONTEXT, None),
    (BROWSER_CONTEXT + '\n\n## My request:\n', None),
    (BROWSER_CONTEXT + '\n\n## My request:\nWhat does this page do?', 'What does this page do?'),
    (BROWSER_CONTEXT + '\n\nNo heading this time', 'No heading this time'),
    ('<user_instructions>Synthetic rules</user_instructions>\nTyped after it', 'Typed after it'),
    ('  \n<environment_context>a</environment_context>\n<external_browser_tabs>b</external_browser_tabs>\n' + BROWSER_CONTEXT + '\n\n## My request:\nStill typed\n', 'Still typed'),
    ('A question about <heartbeat>x</heartbeat> in the middle', 'A question about <heartbeat>x</heartbeat> in the middle'),
    ('<heartbeat> is that tag new?', '<heartbeat> is that tag new?'),
    ('<div>pasted markup</div> what is this?', '<div>pasted markup</div> what is this?'),
    ('<environment_contexts>not the same tag</environment_contexts>', '<environment_contexts>not the same tag</environment_contexts>'),
    ('<send_user_message_question_reply>\nYes, go ahead\n</send_user_message_question_reply>', '<send_user_message_question_reply>\nYes, go ahead\n</send_user_message_question_reply>'),
    ('\n# Files mentioned by the user:\n\n## a.py: /work/a.py\n\n## My request:\nreview it', '\n# Files mentioned by the user:\n\n## a.py: /work/a.py\n\n## My request:\nreview it'),
    (ANNOTATIONS + '\n\n## My request:\n', ANNOTATIONS + '\n\n## My request:\n'),
    (ANNOTATIONS + '\n\n' + BROWSER_CONTEXT + '\n\n## My request:\nfix it', ANNOTATIONS + '\n\n## My request:\nfix it'),
    ('# AGENTS is a file I wrote, what should go in it?', '# AGENTS is a file I wrote, what should go in it?'),
    ('## My request is simple', '## My request is simple'),
]


def test_injected_blocks_leave_only_what_was_typed_on_every_codex_path():
    for path in ('item', 'legacy', 'response'):
        for text, typed in INJECTED_THEN_TYPED:
            events = sources.parse_events(codex_user_records([text], path), 'codex')
            assert [e['content'] for e in events] == ([typed] if typed else []), (path, text)
            assert all(e['role'] == 'user' and e['kind'] == 'message' for e in events)


def test_injected_blocks_are_stripped_from_claude_messages_too():
    for text, typed in INJECTED_THEN_TYPED + [
        ('<system-reminder>Injected</system-reminder>\nTyped', 'Typed'),
        ('<system-reminder>Injected</system-reminder>', None),
        ('<local-command-caveat>Generated</local-command-caveat>', None),
        ('<launch-selected-element>\n<element><div>x</div></element>\n</launch-selected-element>\nMove this', 'Move this'),
        ('<pasted_content id="1">', '<pasted_content id="1">'),
    ]:
        humans = [e['content'] for e in sources.parse_events(claude_user_records([text]), 'claude') if e['kind'] == 'message']
        assert humans == ([typed] if typed else []), text


def test_claude_markers_behind_a_reminder_and_interruptions_are_not_human_messages():
    events = sources.parse_events(claude_user_records(['<system-reminder>Injected</system-reminder><command-name>/review</command-name>', '[Request interrupted by user]', '[Request interrupted by user for tool use]']), 'claude')
    assert {e['kind'] for e in events} == {'event'} and {e['role'] for e in events} == {'system'}
    assert [e['content'] for e in events] == ['/review', '[Request interrupted by user]', '[Request interrupted by user for tool use]']
    assert [e['content'] for e in sources.parse_events(claude_user_records(['[Request interrupted by user] but I also typed this']), 'claude') if e['kind'] == 'message'] == ['[Request interrupted by user] but I also typed this']


def test_queued_claude_prompts_and_exports_get_the_same_treatment():
    queued = [{'type': 'attachment', 'uuid': 'q1', 'attachment': {'type': 'queued_command', 'commandMode': 'prompt', 'prompt': '<system-reminder>Injected</system-reminder>Typed while busy'}},
              {'type': 'attachment', 'uuid': 'q2', 'attachment': {'type': 'queued_command', 'commandMode': 'prompt', 'prompt': '<task-notification>Job done</task-notification>'}},
              {'type': 'attachment', 'uuid': 'q3', 'attachment': {'type': 'queued_command', 'commandMode': 'prompt', 'prompt': HEARTBEAT}}]
    assert [e['content'] for e in sources.parse_events(queued, 'claude')] == ['Typed while busy']
    exported = json.dumps([{'role': 'user', 'content': BROWSER_CONTEXT + '\n\n## My request:\nA real question'}, {'role': 'user', 'content': HEARTBEAT}, {'role': 'assistant', 'content': HEARTBEAT}])
    assert [m['content'] for m in sources.parse_export(exported)][0] == 'A real question' and len(sources.parse_export(exported)) == 2


def test_text_with_no_injected_block_keeps_its_exact_bytes_and_hash():
    text = '  Plain text\n\nwith spacing   \n'
    event = sources.parse_events(codex_user_records([text]), 'codex')[0]
    assert event['content'] == text


def test_redaction_catches_flags_logins_sql_repeated_quotes_and_more_names():
    for text, secret in [
        ('mysql --password hunter2 db', 'hunter2'), ('tool --token abc123def', 'abc123def'), ('run --api-key k3y9 now', 'k3y9'), ('gh auth login --with-token abc123def', 'abc123def'),
        ('deploy --client-secret "two words" --x', 'two words'), ('deploy --db-password \'pa ss\'', 'pa ss'), ('{"cmd": "tool --token \\"abc123\\""}', 'abc123'),
        ('sshpass -p hunter2 ssh host', 'hunter2'), ('docker login -u me -p hunter2 registry.io', 'hunter2'), ('podman login registry.io -p "two words"', 'two words'),
        ('curl -u me:hunter2 https://x', 'hunter2'), ('curl -s --user me:hunter2 https://x', 'hunter2'), ('curl --user=me:hunter2 https://x', 'hunter2'), ('curl -u "me:hunter2" https://x', 'hunter2'), ('curl -u :hunter2 https://x', 'hunter2'),
        ("CREATE USER x IDENTIFIED BY 'hunter2';", 'hunter2'), ("ALTER USER x IDENTIFIED WITH mysql_native_password BY 'hunter2'", 'hunter2'), ("ALTER USER x WITH PASSWORD 'hunter2'", 'hunter2'), ("CREATE ROLE x WITH ENCRYPTED PASSWORD 'hunter2'", 'hunter2'),
        ('password = """hunter2"""', 'hunter2'), ("password = \'\'\'hunter2\'\'\'", 'hunter2'), ("PASSWORD=\'\'hunter2\'\'", 'hunter2'), ('password=""hunter2""', 'hunter2'),
        ('STRIPE_KEY=abc123', 'abc123'), ('OPENAI_KEY=abc123', 'abc123'), ('AWS_KEY: abc123', 'abc123'), ('AUTH_KEY=abc123', 'abc123'), ('client_key: abc123', 'abc123'), ('auth-key=abc123', 'abc123'),
        ('DB_PASSWORD_PROD=abc123', 'abc123'), ('FOO_SECRET_VALUE=abc123', 'abc123'), ('API_TOKEN_2=abc123', 'abc123'), ('SESSION_COOKIE=abc123', 'abc123'), ('auth_cookie: abc123', 'abc123'),
    ]:
        cleaned = sources.redact(text)
        assert secret not in cleaned and '[REDACTED' in cleaned, text
        assert sources.redact(cleaned) == cleaned, text


def test_those_rules_leave_prose_placeholders_and_settings_alone():
    for text in [
        'Pass --token flag to enable it.', 'The --password option is required.', '--password is required', 'Set --api-key and --token here', '--token value',
        '--token $TOKEN', '--token "$TOKEN"', '--token ${TOKEN}', '--token <value>', '--token TOKEN', '--api-key API_KEY', '--password PASSWORD', '--token-file /tmp/a', 'docker login --password-stdin registry.io',
        "parser.add_argument('--token', help='x')", 'sshpass -f file ssh host', 'sshpass -p "$PW" ssh host', 'docker login -u me registry.io', 'curl -u me https://x', 'curl -o out.txt https://x', 'grep -u me:x file',
        'password == "" or token == ""', "password = '' and token = ''", 'password = ""', 'TOKEN_COUNT=5', 'PASSWORD_MIN_LENGTH=8', 'MAX_TOKEN_LENGTH=100', 'TOKEN_LIMIT=3', 'SECRET_NAME=prod', 'token_key_name',
        'keyboard=abc', 'monkey: abc', 'hotkey=abc', 'client key rotation', 'WITH PASSWORD', 'identified by the team',
    ]:
        assert sources.redact(text) == text, text


def test_a_delegation_from_another_thread_is_not_what_a_person_typed():
    block = '<codex_delegation>\n<source_thread_id>abc</source_thread_id>\n<input>Do the thing</input>\n</codex_delegation>'
    assert sources.parse_events(codex_user_records([block]), 'codex') == []
    assert sources.parse_events(codex_user_records([block + '\nAnd also this']), 'codex')[0]['content'] == 'And also this'


LONG_CURL = ("curl -X POST https://api.example.com/v1/things/long/path/that/keeps/going -H 'Accept: application/json' -H 'Content-Type: application/json' "
             "-H 'X-Request-Id: 1234567890' -d '{\"name\":\"a fairly long synthetic payload here\",\"count\":3}'")
GITHUB_TOKEN = 'ghp_' + 'a1B2' * 9
OPENAI_TOKEN = 'sk-proj-' + 'Ab1' * 10
PEM_IN_BASE64 = 'LS0tLS1CRUdJTiBQUklWQVRFIEtFWS0tLS0tCk1JSUV2Z0lCQURBTkJna3Fo'
# Each input with exactly what must come out, so a rule can neither miss the value nor take its neighbors with it.
REDACTED_EXACTLY = [
    # A command continued onto more lines, with real line breaks as meta.command holds them.
    ("curl -X POST https://x \\\n  -H 'Accept: application/json' \\\n  -u me:hunter2", "curl -X POST https://x \\\n  -H 'Accept: application/json' \\\n  -u me:[REDACTED]"),
    ('curl https://x \\\n--user me:hunter2', 'curl https://x \\\n--user me:[REDACTED]'),
    ('curl https://x \\\\\\n-u me:hunter2', 'curl https://x \\\\\\n-u me:[REDACTED]'),
    ('http https://x \\\n  --auth me:hunter2', 'http https://x \\\n  --auth me:[REDACTED]'),
    ('mysql -h db \\\n  -u root \\\n  -phunter2 app', 'mysql -h db \\\n  -u root \\\n  -p[REDACTED] app'),
    ('mysqldump \\\n  -phunter2 db', 'mysqldump \\\n  -p[REDACTED] db'),
    ('docker login ghcr.io \\\n  -u me \\\n  -p hunter2', 'docker login ghcr.io \\\n  -u me \\\n  -p [REDACTED]'),
    ('podman login \\\n  -p hunter2 r.io', 'podman login \\\n  -p [REDACTED] r.io'),
    ('helm registry login r.io \\\n  -u me \\\n  -p hunter2', 'helm registry login r.io \\\n  -u me \\\n  -p [REDACTED]'),
    ('sshpass \\\n  -p hunter2 ssh h', 'sshpass \\\n  -p [REDACTED] ssh h'),
    ('redis-cli -h host \\\n  -a hunter2 ping', 'redis-cli -h host \\\n  -a [REDACTED] ping'),
    # curl and HTTPie.
    ('curl -su me:hunter2 https://x', 'curl -su me:[REDACTED] https://x'),
    ('curl -sSu me:hunter2 https://x', 'curl -sSu me:[REDACTED] https://x'),
    ('curl -fsSLu admin:S3cret-Value https://x', 'curl -fsSLu admin:[REDACTED] https://x'),
    ('curl -uuser:pass https://x', 'curl -uuser:[REDACTED] https://x'),
    ('curl -uuser:hunter2 https://x', 'curl -uuser:[REDACTED] https://x'),
    ('curl -u"me:hunter2" https://x', 'curl -u"me:[REDACTED]" https://x'),
    ('curl -u "me:two words" https://x', 'curl -u "me:[REDACTED]" https://x'),
    ("curl -u 'me:two words' https://x", "curl -u 'me:[REDACTED]' https://x"),
    ('curl --user="me:two words" https://x', 'curl --user="me:[REDACTED]" https://x'),
    ('curl -u "me:no closing quote', 'curl -u "me:[REDACTED]'),
    ('{"cmd":"curl -su me:hunter2 https://x"}', '{"cmd":"curl -su me:[REDACTED] https://x"}'),
    ('{"cmd":"curl -u \\"me:two words\\" https://x"}', '{"cmd":"curl -u \\"me:[REDACTED]\\" https://x"}'),
    (LONG_CURL + ' -u me:hunter2', LONG_CURL + ' -u me:[REDACTED]'),
    ('curl ' + 'x' * 5000 + ' -u me:hunter2', 'curl ' + 'x' * 5000 + ' -u me:[REDACTED]'),
    ('http -a me:hunter2 https://x', 'http -a me:[REDACTED] https://x'),
    ('http --auth me:hunter2 https://x', 'http --auth me:[REDACTED] https://x'),
    ('https --auth=me:hunter2 https://x', 'https --auth=me:[REDACTED] https://x'),
    ('http -a "me:two words" https://x', 'http -a "me:[REDACTED]" https://x'),
    # SQL.
    ("CREATE ROLE app WITH LOGIN PASSWORD 'hunter2';", "CREATE ROLE app WITH LOGIN PASSWORD '[REDACTED]';"),
    ("ALTER USER postgres PASSWORD 'hunter2';", "ALTER USER postgres PASSWORD '[REDACTED]';"),
    ("CREATE USER app PASSWORD 'hunter2';", "CREATE USER app PASSWORD '[REDACTED]';"),
    ("CREATE USER app ENCRYPTED PASSWORD 'hunter2';", "CREATE USER app ENCRYPTED PASSWORD '[REDACTED]';"),
    ("CREATE USER app WITH SUPERUSER ENCRYPTED PASSWORD 'hunter2';", "CREATE USER app WITH SUPERUSER ENCRYPTED PASSWORD '[REDACTED]';"),
    ("alter role app login password 'hunter2'", "alter role app login password '[REDACTED]'"),
    ('{"cmd":"psql -c \\"ALTER USER postgres PASSWORD \'hunter2\';\\""}', '{"cmd":"psql -c \\"ALTER USER postgres PASSWORD \'[REDACTED]\';\\""}'),
    ('CREATE USER \'me\'@\'%\' IDENTIFIED BY "hunter2";', 'CREATE USER \'me\'@\'%\' IDENTIFIED BY "[REDACTED]";'),
    ('CREATE USER me IDENTIFIED BY hunter2;', 'CREATE USER me IDENTIFIED BY [REDACTED];'),
    ('CREATE USER me IDENTIFIED BY secretish;', 'CREATE USER me IDENTIFIED BY [REDACTED];'),
    ('create user me identified by hunter2;', 'create user me identified by [REDACTED];'),
    ("CREATE USER me IDENTIFIED BY PASSWORD 'hunter2';", "CREATE USER me IDENTIFIED BY PASSWORD '[REDACTED]';"),
    ("SET PASSWORD FOR 'root'@'localhost' = 'hunter2';", "SET PASSWORD FOR 'root'@'localhost' = '[REDACTED]';"),
    ('SET PASSWORD FOR me = "hunter2";', 'SET PASSWORD FOR me = "[REDACTED]";'),
    ("SET PASSWORD FOR 'root'@'localhost' = PASSWORD('hunter2');", "SET PASSWORD FOR 'root'@'localhost' = PASSWORD('[REDACTED]');"),
    ("UPDATE mysql.user SET authentication_string=PASSWORD('hunter2') WHERE User='root';", "UPDATE mysql.user SET authentication_string=PASSWORD('[REDACTED]') WHERE User='root';"),
    # Credential files.
    ('machine api.example.com login me password hunter2', 'machine api.example.com login me password [REDACTED]'),
    ('machine api.example.com\n  login me\n  password hunter2\n', 'machine api.example.com\n  login me\n  password [REDACTED]\n'),
    ('machine a\\nlogin me\\npassword hunter2\\nmachine b', 'machine a\\nlogin me\\npassword [REDACTED]\\nmachine b'),
    ('{"auths":{"https://index.docker.io/v1/":{"auth":"dXNlcjpodW50ZXIy"}}}', '{"auths":{"https://index.docker.io/v1/":{"auth":"[REDACTED]"}}}'),
    ('"auth": "dXNlcjpwYXNz"', '"auth": "[REDACTED]"'),
    ('\\"auth\\":\\"dXNlcjpodW50ZXIy\\"', '\\"auth\\":\\"[REDACTED]\\"'),
    ('//registry.npmjs.org/:_auth=dXNlcjpodW50ZXIy', '//registry.npmjs.org/:_auth=[REDACTED]'),
    ('_auth = "dXNlcjpodW50ZXIy"', '_auth = "[REDACTED]"'),
    ('    client-key-data: LS0tLS1CRUdJTiBSU0EgUFJJVkFURSBLRVktLS0tLQo=', '    client-key-data: [REDACTED PEM]'),
    ('client-key-data: QUJDREVGR0hJSktMTU5PUA==', 'client-key-data: [REDACTED]'),
    ('tls.key: ' + PEM_IN_BASE64, 'tls.key: [REDACTED PEM]'),
    ('tls.key: QUJDREVGR0hJSktMTU5PUA==', 'tls.key: [REDACTED]'),
    ('"tls.key": "QUJDREVGR0hJSktMTU5PUA=="', '"tls.key": "[REDACTED]"'),
    ('.dockerconfigjson: eyJhdXRocyI6eyJodHRwczovL2luZGV4LmRvY2tlci5pbyI6e319fQ==', '.dockerconfigjson: [REDACTED]'),
    (PEM_IN_BASE64, '[REDACTED PEM]'),
    ('echo ' + PEM_IN_BASE64 + '== | base64 -d', 'echo [REDACTED PEM] | base64 -d'),
    (PEM_IN_BASE64 + '\n' + 'CAFEBABE' * 8 + '\nnext line', '[REDACTED PEM]\nnext line'),
    ('db.example.com:5432:app:me:hunter2', 'db.example.com:5432:app:me:[REDACTED]'),
    ('localhost:*:*:postgres:hunter2\n', 'localhost:*:*:postgres:[REDACTED]\n'),
    ('  db:5432:app:me:pa\\:ss\nnext', '  db:5432:app:me:[REDACTED]\nnext'),
    ('echo "db:5432:app:me:hunter2" >> ~/.pgpass', 'echo "db:5432:app:me:[REDACTED]" >> ~/.pgpass'),
    ('{"output":"a:5432:b:c:hunter1\\nd:5432:e:f:hunter2\\n"}', '{"output":"a:5432:b:c:[REDACTED]\\nd:5432:e:f:[REDACTED]\\n"}'),
    # Other command lines.
    ('./server -token Xy7Qk2Lm9Tz4', './server -token [REDACTED]'),
    ('./server -api-key Xy7Qk2Lm9Tz4', './server -api-key [REDACTED]'),
    ('./server -password hunter2', './server -password [REDACTED]'),
    ('Connect-Thing -Password hunter2 -Token Xy7Qk2Lm9Tz4', 'Connect-Thing -Password [REDACTED] -Token [REDACTED]'),
    ('sshpass -phunter2 ssh me@host', 'sshpass -p[REDACTED] ssh me@host'),
    ('sshpass -p"two words" ssh h', 'sshpass -p"[REDACTED]" ssh h'),
    ('mysqladmin -u root -phunter2 status', 'mysqladmin -u root -p[REDACTED] status'),
    ('mysqlimport -u root -phunter2 db file.sql', 'mysqlimport -u root -p[REDACTED] db file.sql'),
    ('mysqlsh -u root -phunter2', 'mysqlsh -u root -p[REDACTED]'),
    ('mariadb-dump -phunter2 db', 'mariadb-dump -p[REDACTED] db'),
    ('mysql -u root -p"two words" db', 'mysql -u root -p"[REDACTED]" db'),
    ('redis-cli -h host -p 6379 -a hunter2 ping', 'redis-cli -h host -p 6379 -a [REDACTED] ping'),
    ('redis-cli -a "two words" ping', 'redis-cli -a "[REDACTED]" ping'),
    # A name and a value as two arguments.
    ("define('DB_PASSWORD', 'hunter2');", "define('DB_PASSWORD', '[REDACTED]');"),
    ("define( 'AUTH_KEY', 'Xy7Qk2Lm9Tz4' );", "define( 'AUTH_KEY', '[REDACTED]' );"),
    ('os.environ.setdefault("API_KEY", "Xy7Qk2Lm9Tz4")', 'os.environ.setdefault("API_KEY", "[REDACTED]")'),
    ('.header("X-Api-Key", "Xy7Qk2Lm9Tz4")', '.header("X-Api-Key", "[REDACTED]")'),
    ('localStorage.setItem("token", "Xy7Qk2Lm9Tz4")', 'localStorage.setItem("token", "[REDACTED]")'),
    ('setItem(\\"token\\", \\"Xy7Qk2Lm9Tz4\\")', 'setItem(\\"token\\", \\"[REDACTED]\\")'),
    ('.header("Authorization", "Basic dXNlcjpodW50ZXIy")', '.header("Authorization", "[REDACTED]")'),
    ('headers["Authorization"] = "Basic dXNlcjpodW50ZXIy"', 'headers["Authorization"] = "Basic [REDACTED]"'),
    ('headers["Authorization"] = "Token Xy7Qk2Lm9Tz4"', 'headers["Authorization"] = "Token [REDACTED]"'),
    ("headers['authorization'] = 'Basic dXNlcjpodW50ZXIy'", "headers['authorization'] = 'Basic [REDACTED]'"),
    # A type between the name and its value.
    ('const API_KEY: &str = "Xy7Qk2Lm9Tz4";', 'const API_KEY: &str = "[REDACTED]";'),
    ('let token: &str = "hunter2";', 'let token: &str = "[REDACTED]";'),
    ('const PASSWORD: &\'static str = "hunter2";', 'const PASSWORD: &\'static str = "[REDACTED]";'),
    ('val token: String? = "hunter2"', 'val token: String? = "[REDACTED]"'),
    ('let password: String? = "hunter2"', 'let password: String? = "[REDACTED]"'),
    ('var token: string? = "hunter2"', 'var token: string? = "[REDACTED]"'),
    ('API_KEY: Final[str] = "Xy7Qk2Lm9Tz4"', 'API_KEY: Final[str] = "[REDACTED]"'),
    ('API_KEY: Final = "Xy7Qk2Lm9Tz4"', 'API_KEY: Final = "[REDACTED]"'),
    ('API_KEY: Dict[str, str] = "Xy7Qk2Lm9Tz4"', 'API_KEY: Dict[str, str] = "[REDACTED]"'),
    ('password: SecretStr = "hunter2"', 'password: SecretStr = "[REDACTED]"'),
    ('const secret: Secret = "hunter2"', 'const secret: Secret = "[REDACTED]"'),
    ('password: abc=def', 'password: [REDACTED]'),
    ('token: QUJDREVG=', 'token: [REDACTED]'),
    ('token: QUJDREVG= next', 'token: [REDACTED] next'),
    # The R operator and keys named after a provider.
    ('password <- "hunter2"', 'password <- "[REDACTED]"'),
    ("api_key <- 'Xy7Qk2Lm9Tz4'", "api_key <- '[REDACTED]'"),
    ('openai_key = "Xy7Qk2Lm9Tz4"', 'openai_key = "[REDACTED]"'),
    ('stripe_key: hunter', 'stripe_key: [REDACTED]'),
    ('stripeKey: "Xy7Qk2Lm9Tz4"', 'stripeKey: "[REDACTED]"'),
    ('openaiKey = "Xy7Qk2Lm9Tz4"', 'openaiKey = "[REDACTED]"'),
    ('anthropic-key=hunter', 'anthropic-key=[REDACTED]'),
    # Braces that are not a placeholder.
    ('PWD={s3cret!}', 'PWD=[REDACTED]'),
    ('DRIVER={ODBC Driver 18};SERVER=x;DATABASE=y;UID=me;PWD={s3cret!};', 'DRIVER={ODBC Driver 18};SERVER=x;DATABASE=y;UID=me;PWD=[REDACTED];'),
    ('"password": "{P@ss#1}"', '"password": "[REDACTED]"'),
    # What the narrowing of names and values must still catch.
    ('STRIPE_KEY=abc123', 'STRIPE_KEY=[REDACTED]'),
    ('DB_PASSWORD_PROD=abc123', 'DB_PASSWORD_PROD=[REDACTED]'),
    ('FOO_KEY=abcdefghijklmnopqrstuvwxyz', 'FOO_KEY=[REDACTED]'),
    ('S3_KEY=wJalr/XUtn3FEMI', 'S3_KEY=[REDACTED]'),
    ('FOO_KEY="""abc123"""', 'FOO_KEY="""[REDACTED]"""'),
    ('SECRET_ACCESS_KEY=hunter', 'SECRET_ACCESS_KEY=[REDACTED]'),
    ('AWS_SECRET_ACCESS_KEY=hunter', 'AWS_SECRET_ACCESS_KEY=[REDACTED]'),
    ('TOKEN_SECRET=hunter', 'TOKEN_SECRET=[REDACTED]'),
    ('SECRET_API_KEY=hunter', 'SECRET_API_KEY=[REDACTED]'),
    ('Pwd=x;', 'Pwd=[REDACTED];'),
    ('Server=db;Uid=me;Pwd=hunter2;', 'Server=db;Uid=me;Pwd=[REDACTED];'),
    ('DB_PWD=hunter', 'DB_PWD=[REDACTED]'),
    ('PWD=hunter2', 'PWD=[REDACTED]'),
    ('password == "hunter2"', 'password == "[REDACTED]"'),
    ("if token !== 'hunter2':", "if token !== '[REDACTED]':"),
    ('password=myPassword9', 'password=[REDACTED]'),
    ('"password": "myPassword"', '"password": "[REDACTED]"'),
    ('"password": "@hunter"', '"password": "[REDACTED]"'),
    ('the token: `abc123` here', 'the token: `[REDACTED]` here'),
    ('password: `two words` here', 'password: `[REDACTED]` here'),
    ('--password hunter2', '--password [REDACTED]'),
    ('sshpass -p hunter2 ssh -p 2222 me@host', 'sshpass -p [REDACTED] ssh -p 2222 me@host'),
    ('docker login -p "a;b" r.io && docker run -p 80:80 x', 'docker login -p "[REDACTED]" r.io && docker run -p 80:80 x'),
    ('docker run -p 80:80 x && docker login -p hunter2 r.io', 'docker run -p 80:80 x && docker login -p [REDACTED] r.io'),
    # Marks stay whole.
    ('--token ' + GITHUB_TOKEN, '--token [REDACTED TOKEN]'),
    ('--api-key ' + OPENAI_TOKEN, '--api-key [REDACTED API KEY]'),
    ('tool --token ' + GITHUB_TOKEN + ' --verbose', 'tool --token [REDACTED TOKEN] --verbose'),
    ('-token ' + GITHUB_TOKEN, '-token [REDACTED TOKEN]'),
    ('docker login -u me -p ' + GITHUB_TOKEN + ' ghcr.io', 'docker login -u me -p [REDACTED TOKEN] ghcr.io'),
    ('sshpass -p ' + GITHUB_TOKEN + ' ssh host', 'sshpass -p [REDACTED TOKEN] ssh host'),
    ('curl -u me:' + GITHUB_TOKEN + ' https://x', 'curl -u me:[REDACTED TOKEN] https://x'),
    ('curl -u "me:' + GITHUB_TOKEN + '" https://x', 'curl -u "me:[REDACTED TOKEN]" https://x'),
    ('redis-cli -a ' + GITHUB_TOKEN + ' ping', 'redis-cli -a [REDACTED TOKEN] ping'),
    ('machine a login b password ' + GITHUB_TOKEN + ' x', 'machine a login b password [REDACTED TOKEN] x'),
    ('--private-key -----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----', '--private-key [REDACTED PRIVATE KEY]'),
    ('--token [REDACTED TOKEN]-tail', '--token [REDACTED]'),
]
# What these rules must not touch: code, command lines, settings and prose that teammates read.
BYTE_IDENTICAL = [
    # An empty string is not an opening quote.
    "def f(password='', token=''):", '{"password":"","name":"Alice"}', 'def f(token: str = "", secret: str = ""):', 'f(token="", name="")',
    '{"password":"","name":"Alice Smith","city":"Paris","note":""}', 'const defaults = { name: "", password: "", email: "" };', "this.state = {token: '', user: '', error: ''};",
    'if(password==""&&token==""){', 'x = {"token":""}|{"name":""}', 'password="";token=""', "['password='','token='']", '{"user":"me","password":"","token":""}', "token=''):''",
    '{"password":"","note":"' + 'k' * 3900 + '","other":""}',
    # A weak name needs a credential-shaped value, and a setting word rules the name out.
    "const STORAGE_KEY = 'todos';", 'const LOCAL_STORAGE_KEY = "app-theme";', "const CACHE_KEY = 'users';", "const QUERY_KEY = ['users'];", 'const ENTER_KEY = 13;', 'ESCAPE_KEY = 27', 'SORT_KEY=created_at', 'PARTITION_KEY = "user_id"',
    'ROUTING_KEY=events', 'PRIMARY_KEY = "id"', 'FOREIGN_KEY: user_id', '"PRIMARY_KEY": "id"', 'S3_KEY=uploads/avatar.png', 'S3_KEY=uploads/2024/avatar2.png', 'SET FOREIGN_KEY_CHECKS = 0;', 'NUMBER_KEY=' + '1' * 30, 'CDN_KEY=https://cdn.example/a1',
    'STORAGE_KEY = """todos"""', 'TOKEN_REFRESH_INTERVAL=3600', 'TOKEN_BUCKET_SIZE=10', 'TOKEN_ALGORITHM=HS256', 'TOKEN_LIFETIME=3600', 'TOKEN_ENCODING=cl100k_base', 'TOKEN_ISSUER=https://auth.example.com', 'ACCESS_TOKEN_LIFETIME=3600',
    'PASSWORD_RESET_TIMEOUT = 259200', 'PASSWORD_POLICY=strict', 'SECRET_BACKEND=vault', 'SECRET_REGION=us-east-1', 'SECRET_ROTATION_DAYS=30', 'TOKEN_REFRESH_ROTATION=a1', 'TOKEN_BUDGET=500', 'MAX_TOKENS=4096', 'PASSWORD_EXPIRY_DAYS=90',
    # A shell's folder is not a password.
    'docker run -v $PWD:/app node:20', 'docker run --rm -v "$PWD:/work" -w /work python:3.12 pytest', 'docker run -v "$PWD":/app img', 'export PYTHONPATH=$PWD:src', 'export PATH=$PWD:$PATH', 'PWD=/Users/me/project', 'OLDPWD=/tmp', 'pwd: /Users/me/project',
    'PWD=~/project', 'pwd=./here', '"PWD": "/Users/me"',
    # Placeholders in shell scripts and SQL.
    'TOKEN=$1', 'PASSWORD="$1"', 'API_KEY=$2', 'TOKEN=$@', 'TOKEN="$@"', 'TOKEN="$(gh auth token)"', 'PASSWORD="$(openssl rand -hex 16)"', 'TOKEN=$(gh auth token)', 'TOKEN=`cat token.txt`', 'export TOKEN=`gh auth token`', 'TOKEN="`cat token.txt`"', 'CODE="$(trim "${CODE:-}")"',
    ': "${API_KEY:?must be set}"', '${DB_PASSWORD:-changeme}', 'TOKEN="${TOKEN:-default}"', 'POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:-postgres}', '${TOKEN:-}', '${API_KEY:?}',
    'SELECT * FROM users WHERE token = $1', 'SELECT * FROM users WHERE api_key = :api_key', 'SELECT * FROM users WHERE password = @password', 'UPDATE users SET password = $2 WHERE id = $1', 'SELECT * FROM users WHERE token = ?', 'token = ?;', '"password": "?"',
    "ALTER USER x PASSWORD '$1'", 'ALTER USER x PASSWORD $1', 'IDENTIFIED BY $1', 'IDENTIFIED BY :pw', 'IDENTIFIED BY @pw;', 'IDENTIFIED BY ?;', "IDENTIFIED BY '%s'", "PASSWORD('%s')", 'PASSWORD(?)', 'PASSWORD()', 'SET PASSWORD = ?', "SET PASSWORD FOR me = '$1'",
    'curl -u $USER:$PASS https://x', 'curl -u "$USER:$TOKEN" https://x', 'curl -u me:$TOKEN https://x', 'curl -u admin:${ADMIN_PW} https://x', 'curl -su "$USER:$PASS" https://x', 'curl -u me:$(cat pw.txt) https://x', 'http -a $USER:$PASS https://x',
    'sshpass -p$PW ssh h', 'mysql -p$MYSQL_PWD db', 'mysql -p"$PW" db', 'redis-cli -a $REDIS_PASSWORD ping', 'machine a login b password $PW', 'db:5432:app:me:$PW',
    # Ordinary command lines.
    'curl -u me https://x', 'curl -o out.txt https://x', 'curl -sS https://x:8080/a', 'curl --url https://x:8080/y', 'curl -su me: https://x', 'curl https://x\nother -u me:x', 'http GET https://x:8080/y', 'http --auth-type jwt https://x', 'mysql -u root -p db', 'redis-cli -p 6379 ping',
    'gh auth login --with-token < token.txt', 'docker build --secret id=npmrc,src=.npmrc .', 'docker buildx build --secret id=aws,src=$HOME/.aws/credentials .', 'docker build --secret src=.npmrc .', 'ansible-playbook site.yml --private-key ~/.ssh/id_rsa',
    'tool --private-key ./keys/id_rsa', 'tool --private-key keys/id_rsa.pem', 'tool --private-key /etc/ssl/key.pem', 'tool --private-key "~/.ssh/id_rsa"', 'kubectl get pods --client-key client.key', 'pg_dump --no-password mydb', 'psql --no-password mydb', 'tool -no-token x',
    'sshpass -f pw.txt ssh -p 2222 me@host', 'sshpass -e ssh -p 2222 me@host', 'sshpass -f pw.txt scp -p a b', 'docker login ghcr.io && docker run -p 8080:80 nginx', 'echo "$T" | docker login -u me --password-stdin && docker run -p 3000:3000 app',
    'docker login r.io | tee -p x', 'docker login r.io; docker run -p 80:80 x', 'docker login r.io\ndocker run -p 80:80 x', '{"cmd": "docker login r.io\\ndocker run -p 80:80 x"}',
    'usage: tool [-h] [--token TOKEN] [--api-key API_KEY] [--auth-token AUTH_TOKEN]', '--auth-token AUTH_TOKEN', '--client-secret CLIENT_SECRET', '--db-password DB_PASSWORD', '--api-key KEY', '--token TEXT', '--token TEXT    API token.', '--password TEXT', '--token [TOKEN]', '-token TOKEN', '-Password PASSWORD',
    # Variables on the right-hand side of code.
    'if (password !== confirmPassword) {', 'if password != confirm:', 'if token == expected:', 'if (token === storedToken) return true;', 'if password == hunter2:', 'res.json({ token: accessToken });', '{ password: hashedPassword }', 'Client(api_key=OPENAI_API_KEY)',
    'OpenAI(api_key=openai_key)', 'psycopg2.connect(password=db_password)', 'session["token"] = jwt_token', 'self.password = hashed_password', 'token: CancellationToken', 'api_key: SecretStr', 'password: SecretStr = Field(...)', 'token <- ch', 'token <- read_token()',
    # Field names and calls that are not a name and a value.
    '["password", "email"]', '("password", "email")', 'pick(user, "password", "email")', 'pick("password", "email", "name")', 'os.getenv("API_KEY", "")', 'add_option("--token", "-t")', "WHERE name IN ('password', 'token')", 'setItem("token", token)', 'setItem("token", "${x}")', '.header("Authorization", auth)',
    # Types that hold nothing.
    'token: Optional[str] = None', 'password: str = None', 'token: String? = null', 'def f(token: str = "")',
    # Files with these formats, and text that looks like them.
    '"auth": "required"', '"auth":"anonymous"', '"auth": "none"', 'client-key-data: DATA+OMITTED', 'client-key-data: REDACTED', 'tls.key: /etc/ssl/private/site.key', 'tls.key: tls.key', 'tls.key: <base64>', 'self._auth = auth', 'self._auth = abcdefghijkl', '_auth = None', '_auth=${NPM_AUTH}', 'my_auth=abcdefghijkl',
    '12:34:56:78:90', '2024:01:02:03:04:05', 'a:b:c:d:e', 'src/app.py:10:5: error: bad', 'localhost:5432', 'db:5432:app:me:', 'the machine login page', 'machine a login b',
    # Braces that do read as a name or an expression.
    'secret={x}', 'secret={...}', 'password={password}', 'token={user.token}', 'token={getToken()}', 'token={a ? b : c}', 'token={{ secrets.TOKEN }}', '"token": "{a.b}"', 'password = f"{password}"',
    # Marks that are already whole.
    '--token [REDACTED]', '--token [REDACTED TOKEN]', '-p [REDACTED TOKEN]', 'curl -u me:[REDACTED TOKEN] https://x', 'curl -u "me:[REDACTED]" https://x', 'sshpass -p [REDACTED API KEY] ssh h', "PASSWORD '[REDACTED]'", 'IDENTIFIED BY [REDACTED TOKEN];',
]


@pytest.mark.parametrize('text,expected', REDACTED_EXACTLY, ids=[row[0][:50] for row in REDACTED_EXACTLY])
def test_each_listed_shape_comes_out_exactly_as_written(text, expected):
    assert sources.redact(text) == expected
    assert sources.redact(expected) == expected


@pytest.mark.parametrize('text', BYTE_IDENTICAL, ids=[row[:50] for row in BYTE_IDENTICAL])
def test_ordinary_text_comes_back_byte_identical(text):
    assert sources.redact(text) == text


def bash_call(command):
    return {'claude': [{'type': 'assistant', 'uuid': 'a', 'message': {'content': [{'type': 'tool_use', 'id': 't', 'name': 'Bash', 'input': {'command': command}}]}}],
            'codex': [{'type': 'response_item', 'payload': {'id': 'c', 'type': 'function_call', 'name': 'exec_command', 'call_id': '1', 'arguments': json.dumps({'cmd': command})}}]}


@pytest.mark.parametrize('command', [
    "curl -X POST https://x \\\n  -H 'Accept: application/json' \\\n  -u me:hunter2", 'curl https://x \\\n-u me:hunter2', 'mysql -h db \\\n  -u root \\\n  -phunter2 app', 'docker login ghcr.io \\\n  -u me \\\n  -p hunter2',
    'podman login \\\n  -p hunter2 r.io', 'sshpass \\\n  -p hunter2 ssh h', 'redis-cli -h host \\\n  -a hunter2 ping', 'http https://x \\\n  --auth me:hunter2',
])
def test_a_continued_command_leaves_no_password_anywhere_an_event_carries_it(command):
    for provider, records in bash_call(command).items():
        event = sources.parse_events(records, provider)[0]
        assert 'hunter2' not in event['content'] and 'hunter2' not in event['meta']['command'] and '[REDACTED]' in event['meta']['command'], provider
    custom = [{'type': 'response_item', 'payload': {'id': 'c', 'type': 'custom_tool_call', 'name': 'exec', 'call_id': '1', 'input': command}}]
    result = [{'type': 'user', 'uuid': 'r', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 't', 'content': '$ ' + command}]}}]
    reply = [{'type': 'assistant', 'uuid': 'b', 'message': {'content': [{'type': 'text', 'text': '```sh\n' + command + '\n```'}]}}]
    assert 'hunter2' not in sources.parse_events(custom, 'codex')[0]['content']
    assert 'hunter2' not in sources.parse_events(result, 'claude')[0]['content']
    assert 'hunter2' not in sources.parse_events(reply, 'claude')[0]['content']


def codex_output(output):
    return sources.parse_events([{'type': 'response_item', 'payload': {'id': 'o', 'type': 'function_call_output', 'call_id': 'c', 'output': output}}], 'codex')[0]['content']


def claude_output(output):
    return sources.parse_events([{'type': 'user', 'uuid': 'r', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 't', 'content': output}]}}], 'claude')[0]['content']


@pytest.mark.parametrize('adapter', [codex_output, claude_output], ids=['codex', 'claude'])
@pytest.mark.parametrize('output,expected', [
    ('saved data:image/png;base64,QUJDREVG== done', 'saved [image not synced] done'),
    ('"data:image/svg+xml;base64,QUJD_-EF"', '"[image not synced]"'),
    ('data:image\\/png;base64,QUJDREVG', '[image not synced]'),
    ('a data:image/png;base64,QUJD b data:image/jpeg;base64,REVG c', 'a [image not synced] b [image not synced] c'),
    (json.dumps([{'type': 'image_url', 'image_url': 'data:image/png;base64,QUJDREVG'}]), '[{"type": "image_url", "image_url": "[image not synced]"}]'),
    (json.dumps({'content': [{'type': 'image', 'data': 'QUJDREVG', 'mimeType': 'image/png'}]}), '{\n  "content": [\n    "[image not synced]"\n  ]\n}'),
    (json.dumps([{'type': 'input_image', 'image_url': 'https://x/a.png'}, {'type': 'text', 'text': 'kept'}]), '[\n  "[image not synced]",\n  {\n    "type": "text",\n    "text": "kept"\n  }\n]'),
    (json.dumps({'type': 'output_image', 'data': 'QUJDREVG'}), '[image not synced]'),
    ({'content': [{'type': 'image', 'data': 'QUJDREVG', 'mimeType': 'image/png'}], 'note': 'kept'}, '{\n  "content": [\n    "[image not synced]"\n  ],\n  "note": "kept"\n}'),
    ({'type': 'localImage', 'path': 'QUJDREVG'}, '[image not synced]'),
    ({'url': 'data:image/png;base64,QUJDREVG'}, '{\n  "url": "[image not synced]"\n}'),
    ([{'type': 'text', 'text': 'see data:image/png;base64,QUJDREVG'}], 'see [image not synced]'),
])
def test_image_bytes_in_a_tool_output_of_any_shape_become_the_same_note(adapter, output, expected):
    assert adapter(output) == expected


@pytest.mark.parametrize('adapter', [codex_output, claude_output], ids=['codex', 'claude'])
@pytest.mark.parametrize('output', ['{"a":1,  "b":[2]}', '["compact",1]', 'plain text about data:image/png;base64, and more', '{"image": "a.png", "type": "file"}', '{"type": "image", broken', '[' * 100_000 + '"mage"'])
def test_output_with_no_image_bytes_keeps_its_exact_text(adapter, output):
    assert adapter(output) == output


def test_an_image_longer_than_every_limit_leaves_no_tail():
    # The note has to swallow the whole run, or the kept end of a long event would hold the last of its bytes.
    event = sources.parse_events([{'type': 'response_item', 'payload': {'id': 'o', 'type': 'function_call_output', 'call_id': 'c', 'output': 'data:image/png;base64,' + 'Q' * 2_000_000 + ' end'}}], 'codex')[0]
    assert event['content'] == '[image not synced] end' and not event['truncated']


def test_shortening_a_value_can_bring_a_reminder_under_its_limit_and_one_pass_removes_it():
    text = '<system-reminder> token=' + 'x' * 130_000 + ' </system-reminder>kept'
    assert sources.redact(text) == 'kept'
    event = sources._event('i', 'message', 'user', text)
    assert event['content'] == 'kept' and sources.event_hash(event) == sources.event_hash({**event, 'content': sources.redact(event['content'])})


@pytest.mark.parametrize('length', range(170, 205))
def test_a_cut_tool_name_is_already_what_the_server_would_store(length):
    name = 'x' * length + ' token=abcdefghijklmnopqrstuvwxyz0123456789'
    cleaned = sources._event('i', 'tool_call', 'assistant', '{}', 't', name, 'c')['tool_name']
    assert sources.redact(cleaned) == cleaned and len(cleaned) <= 200 and 'abcdefgh' not in cleaned


def test_a_tool_name_with_nothing_to_cut_is_unchanged():
    assert sources._event('i', 'tool_call', 'assistant', '{}', 't', 'mcp__github__search', 'c')['tool_name'] == 'mcp__github__search'
    assert sources._event('i', 'tool_call', 'assistant', '{}', 't', 'x' * 200, 'c')['tool_name'] == 'x' * 200



@pytest.mark.parametrize('text', [
    'print("Token:", token)', "console.log('token:', t)", 'getpass.getpass("Password: ")', 'grep -n "password:" config/*.yml', 'rg "api_key:" -g "*.py" .',
    'url = "https://x/?token=" + t', 'if line.startswith("token="):', 'read -rsp "Password: " PASSWORD; echo', '{"cmd": "grep \\"password:\\" file\\n"}',
])
def test_a_string_that_ends_in_a_secret_name_keeps_the_rest_of_its_line(text):
    assert sources.redact(text) == text


@pytest.mark.parametrize('text, secret', [
    ('password=password123', 'password123'), ('mysql -ppassword123 db', 'password123'), ('password="two words"', 'two words'), ("token='abc", 'abc'),
    ("create(password: 'Zq7Wx3Pv9', password_confirmation: 'Zq7Wx3Pv9')", 'Zq7Wx3Pv9'), ('{"passwordConfirmation": "Zq7Wx3Pv9"}', 'Zq7Wx3Pv9'),
    ('Authorization: Token token="Xy7Qk2Lm9Tz4"', 'Xy7Qk2Lm9Tz4'),
])
def test_a_secret_word_with_digits_and_second_copies_are_still_secrets(text, secret):
    cleaned = sources.redact(text)
    assert secret not in cleaned and sources.redact(cleaned) == cleaned


IDEMPOTENCE_TABLE = [
    '--password hunter2', '--token abc123def', '--api-key "two words"', '--token $TOKEN', '--token TOKEN', 'Pass --token flag', 'sshpass -p hunter2 ssh h', 'docker login -u me -p hunter2 r.io',
    'curl -u me:hunter2 https://x', 'curl --user=me:hunter2 https://x', "IDENTIFIED BY 'hunter2'", "ALTER USER x WITH PASSWORD 'hunter2'", 'password = """hunter2"""', "password = '''hunter2'''", "PASSWORD=''hunter2''",
    'password == "" or token == ""', 'STRIPE_KEY=abc', 'AUTH_KEY=abc', 'client_key: abc', 'DB_PASSWORD_PROD=abc', 'FOO_SECRET_VALUE=abc', 'SESSION_COOKIE=abc', 'TOKEN_COUNT=5', 'PASSWORD_MIN_LENGTH=8',
    'export API_KEY="abc"', 'export API_KEY=\\"abc\\"', '\\"password\\":\\"x\\"', 'PASSWORD="two words"', "PASSWORD='two words' next", 'TOKEN="unclosed', "TOKEN='unclosed value", 'TOKEN=`unclosed value',
    'AWS_SECRET_ACCESS_KEY=abc', 'SECRET_KEY=abc', 'client_secret: abc', 'apikey=abc', 'api-key: abc', 'passwd=abc', 'pwd=abc', 'token_count=5 max_tokens: 1 tokens=3 secret_santa: b',
    'sk_live_abcdefghijkl', 'sk_test_abcdefghijkl', 'rk_live_abcdefghijkl', 'npm_' + 'a' * 30, 'glpat-' + 'a' * 20, 'ya29.' + 'a' * 20, 'ASIA' + 'A' * 16, 'sk-' + 'a' * 20, 'sk-learn-contrib-imbalanced', 'sk-proj-sk-proj-sk-abcdefghijklmnop',
    'password: str', 'token: Optional[str] = None', 'password: <x>', 'token=...', 'password: ***', 'pwd=xxx', 'TOKEN=$TOKEN', 'TOKEN=${TOKEN}', 'password=%s', 'secret={x}', 'token = get_token()', 'token = self.token',
    'Password:\nPlease enter', 'Bearer authentication', 'Bearer authentication.', 'Authorization: Bearer abc123def456', 'Authorization: Basic abcd1234==', 'token: Bearer abc123def456', 'token: Bearer', 'password: hunter2', 'password: hunter2.',
    'TOKEN=ghp_' + 'a' * 30, 'TOKEN=ghp_' + 'a' * 30 + '.', 'TOKEN="ghp_' + 'a' * 30 + ' tail"', 'TOKEN=ghp_' + 'a' * 30 + '-tail', 'x://u:token=a/b,c@h', 'x://token:abc@h/p', 'postgres://admin:pw@db/app', 'postgres://u:p@ss@h/db', 'redis://:pw@h',
    'mention <system-reminder> then text', '<system-reminder>x</system-reminder>', 'a<system-reminder>x</system-reminder>b', '<system-<system-reminder>x</system-reminder>reminder>y</system-reminder>', 'TOKEN<system-reminder>x</system-reminder>=abc',
    '-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----', '-----BEGIN PRIVATE KEY-----\n' + 'A' * 64 + '\n' + 'B' * 64, 'private_key: "-----BEGIN PRIVATE KEY-----\\nabc\\n-----END PRIVATE KEY-----"', '-----BEGIN PRIVATE KEY----- mention only',
    'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.c2lnbmF0dXJlMTIz', 'TOKEN=eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.c2lnbmF0dXJlMTIz', '[REDACTED]', '[REDACTED TOKEN]', 'token=[REDACTED]', 'token=[REDACTED TOKEN]', 'token=[REDACTED]abc', 'token="[REDACTED]"', 'token: [REDACTED',
    *[text for text, _ in REDACTED_EXACTLY], *BYTE_IDENTICAL,
]
FUZZ_ATOMS = ['curl -su ', 'curl -uuser:', 'curl -u "', 'curl \\\n', '\\\n', ' \\\n  ', '\\\\\\n', 'http -a ', 'http --auth ', 'mysql -p', 'mysqladmin -u r -p', 'redis-cli -a ', 'sshpass -p', '-token ', '-Password ', '--no-password ', '--with-token < ', '--secret id=', '~/.ssh/id_rsa', '&&', 'ssh ', 'scp ',
              'machine x login y password ', 'machine x\n login y\n password ', '"auth":"', '"auth": "dXNlcjpodW50ZXIy"', '_auth=', 'client-key-data: ', 'tls.key: ', '.dockerconfigjson: ', 'LS0tLS1CRUdJTiBQUklW', 'QUJDREVGR0hJSktMTU5PUA==', 'db:5432:app:me:', 'a:1:b:c:hunter2\n',
              "PASSWORD '", "WITH LOGIN PASSWORD 'x'", "SET PASSWORD FOR 'r'@'h' = ", "PASSWORD('", 'IDENTIFIED BY "', "define('DB_PASSWORD', '", '.header("X-Api-Key", "', 'setItem("token", "', '")', "')", 'headers["Authorization"] = "Basic ', '"]', 'Token ',
              ': &str = ', ': String? = ', ': Final[str] = ', ': SecretStr = ', ': &', ': A', '<-', '<- ', 'openai_key', 'stripeKey', '{s3cret!}', '${A:-b}', '${A:?c d}', ':-', ':?', '$PWD', 'OLDPWD', 'PWD=/a', '$1', '$@', '$(a b)', '`a b`', ':name', '@name', 'confirmPassword', 'OPENAI_API_KEY', 'TOKEN_REFRESH_INTERVAL', 'STORAGE_KEY', 'FOO_KEY=', 'abc123', '[REDACTED API KEY]',
              '--token ', '--password ', 'curl -u ', 'docker login -p ', 'sshpass -p ', 'IDENTIFIED BY ', '"""', "''", 'STRIPE_KEY', 'DB_PASSWORD_PROD', 'TOKEN', 'token', 'password', 'API_KEY', 'secret', 'pwd', '_PASS', '=', ':', '==', '=>', ':=', ' ', '\t', '\n', '"', "'", '`', '\\', '\\"', "\\'", ',', ';', ')', '}', '{', '(', '[', ']', '<', '>', '$', '%', '*', '**', '.', '...', '/', '://', '@', '-', '_', '?', '|',
              'Bearer ', 'Basic ', 'Authorization: ', 'abcdefghijklmnop', 'hunter2', 'abc', 'x', 'str', 'None', 'Optional[str]', 'sk-', 'sk-abcdefghijklmnop', 'sk-proj-', 'sk_live_abcdefghijk', '<system-reminder>', '</system-reminder>', '<system-', 'reminder>',
              'postgres://u:', '@host', '[REDACTED]', '[REDACTED TOKEN]', '[REDACTED', 'REDACTED]', '-----BEGIN PRIVATE KEY-----', '-----END PRIVATE KEY-----', 'MIIEvQIBADANBgkqhkiG9w0BAQEFAASC', '\\n', 'eyJabcdefghijklm.abcdefghijklm.abcde', 'eyJabcdefghijklm',
              'cf_agent_abcdefghijklmnopqrstuvwxyz', 'AKIAABCDEFGHIJKLMNOP', 'ghp_aaaaaaaaaaaaaaaaaaaaaaaa', 'self.token', 'f(', '$VAR', '${VAR}', '%s', '{x}', 'xxx', '***', '<x>', 'b"', '1', 'é']


def test_redaction_is_idempotent_over_a_broad_table():
    for text in IDEMPOTENCE_TABLE:
        once = sources.redact(text)
        assert sources.redact(once) == once, text


def test_redaction_is_idempotent_under_random_combinations():
    chooser = random.Random(146)
    for _ in range(20_000):
        text = ''.join(chooser.choice(FUZZ_ATOMS) for _ in range(chooser.randint(1, 10)))
        once = sources.redact(text)
        assert sources.redact(once) == once, text


def test_a_cut_event_is_already_what_the_server_would_store():
    # The cut lands inside a redaction mark, which redacting a second time must not change.
    head = 'y' * (sources.MAX_EVENT_CHARS * 3 // 4 - 12)
    record = {'type': 'response_item', 'payload': {'id': 'big', 'type': 'function_call_output', 'call_id': 'c', 'output': head + ' token: "' + CANARY + '" ' + 'z' * 100_000}}
    event = sources.parse_events([record], 'codex')[0]
    assert event['truncated'] is True and CANARY not in event['content']
    assert sources.redact(event['content']) == event['content']


def test_catalog_lists_real_chats_merges_rollouts_and_finds_names(tmp_path, monkeypatch):
    codex, claude = tmp_path / 'codex', tmp_path / 'claude'
    monkeypatch.setattr(sources, 'ROOTS', {'codex': [codex], 'claude': [claude]})
    monkeypatch.setattr(sources, '_read_index', lambda: {'thread-1': ['Clarify task', 'Final Project']})
    write_log(codex / '2026/rollout-a.jsonl', codex_records())
    write_log(codex / '2026/rollout-b.jsonl', [codex_records()[0], *codex_turn(1, 'A later question')])
    write_log(codex / '2026/rollout-sub.jsonl', codex_subthread())
    write_log(claude / 'proj/session-1.jsonl', claude_records())
    write_log(claude / 'proj/subagents/agent-1.jsonl', claude_records('nested'))
    entries = sources.catalog(force=True)
    assert sorted(e['title'] for e in entries) == ['Auth plan', 'Final Project']
    chat = sources.match_sources('final project', entries)
    assert len(chat) == 1 and len(chat[0]['paths']) == 2
    assert sources.match_sources('clarify', entries)[0]['external_id'] == 'thread-1'
    assert sources.match_sources('session-', entries)[0]['provider'] == 'claude'
    assert sources.match_sources('nothing like this', entries) == []
    events = sources.read_source(chat[0])
    assert 'A later question' in [e['content'] for e in events]
    assert len({e['external_id'] for e in events}) == len(events)


def test_late_title_rename_wins_even_when_it_is_far_from_the_start(tmp_path, monkeypatch):
    claude = tmp_path / 'claude'
    monkeypatch.setattr(sources, 'ROOTS', {'codex': [], 'claude': [claude]})
    path = claude / 'proj/session-1.jsonl'
    filler = [{'type': 'assistant', 'uuid': f'f{i}', 'sessionId': 'session-1', 'message': {'content': [{'type': 'text', 'text': 'x' * 2000}]}} for i in range(300)]
    write_log(path, [*claude_records(title='First name'), *filler])
    append_log(path, [{'type': 'custom-title', 'customTitle': 'Renamed later', 'sessionId': 'session-1'}])
    assert sources.catalog(force=True)[0]['title'] == 'Renamed later'


def test_repeated_picker_scans_reuse_unchanged_heads_but_keep_codex_names_current(tmp_path, monkeypatch):
    codex = tmp_path / 'codex'
    monkeypatch.setattr(sources, 'ROOTS', {'codex': [codex], 'claude': []})
    names = {'thread-1': ['First name']}
    monkeypatch.setattr(sources, '_read_index', lambda: names)
    write_log(codex / 'rollout-a.jsonl', codex_records())
    reads = []
    original = sources._head_records
    monkeypatch.setattr(sources, '_head_records', lambda path: reads.append(path) or original(path))
    first = sources.catalog(force=True)[0]
    assert first['title'] == 'First name'
    names['thread-1'].append('New name')
    renamed = sources.catalog(force=True)[0]
    assert renamed['id'] == first['id'] and renamed['title'] == 'New name'
    assert renamed['aliases'] == ['First name', 'New name']
    assert len(reads) == 1
    names.clear()
    fallback = sources.catalog(force=True)[0]
    assert fallback['title'] == sources._first_human(codex_records(), 'codex')
    assert len(reads) == 2


def test_picker_detects_claude_title_appends_and_file_replacements(tmp_path, monkeypatch):
    claude = tmp_path / 'claude'
    monkeypatch.setattr(sources, 'ROOTS', {'codex': [], 'claude': [claude]})
    path = claude / 'proj/session-1.jsonl'
    write_log(path, claude_records(title='Original'))
    assert sources.catalog(force=True)[0]['title'] == 'Original'
    append_log(path, [{'type': 'custom-title', 'customTitle': 'Renamed', 'sessionId': 'session-1'}])
    assert sources.catalog(force=True)[0]['title'] == 'Renamed'
    # An editor can atomically replace a log while preserving its length and mtime.
    before = path.stat()
    replacement = path.with_suffix('.replacement')
    replacement.write_text(path.read_text().replace('Renamed', 'Changed'))
    os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))
    replacement.replace(path)
    assert path.stat().st_size == before.st_size
    assert sources.catalog(force=True)[0]['title'] == 'Changed'
    path.unlink()
    assert sources.catalog(force=True) == []


def idless_turn(index, at='2026-11-04T10:00:00Z'):
    """A Codex log shape with no item IDs: the parser falls back to its own."""
    return [{'type': 'event_msg', 'timestamp': at, 'payload': {'type': 'user_message', 'message': f'human question {index}'}},
            {'type': 'response_item', 'timestamp': at, 'payload': {'type': 'function_call', 'name': 'shell', 'arguments': '{}'}},
            {'type': 'response_item', 'timestamp': at, 'payload': {'type': 'message', 'role': 'assistant', 'content': [{'type': 'output_text', 'text': f'assistant reply {index}'}]}},
            {'type': 'event_msg', 'timestamp': at, 'payload': {'type': 'turn_aborted', 'reason': f'reason {index}'}},
            {'type': 'response_item', 'timestamp': at, 'payload': {'type': 'agent_message', 'content': f'note {index}'}}]


def by_content(events):
    return {event['content']: event['external_id'] for event in events}


def test_an_event_keeps_its_id_when_records_before_it_change():
    both = by_content(sources.parse_events([*idless_turn(1), sources._NEW_FILE, *idless_turn(2)], 'codex'))
    alone = by_content(sources.parse_events(idless_turn(2), 'codex'))
    assert {content: both[content] for content in alone} == alone  # The older rollout was deleted.
    flipped = by_content(sources.parse_events([*idless_turn(2), sources._NEW_FILE, *idless_turn(1)], 'codex'))
    assert flipped == both  # The older rollout's mtime moved, so it is read last.
    padded = by_content(sources.parse_events([{'type': 'event_msg', 'payload': {'type': 'token_count'}}, *idless_turn(1), sources._NEW_FILE, *idless_turn(2)], 'codex'))
    assert padded == both


def test_identical_words_are_two_events_in_one_file_and_one_event_when_replayed_from_another(tmp_path):
    root = tmp_path / '.codex/sessions'
    roots = {'codex': [root], 'claude': []}
    said_twice = [{'type': 'event_msg', 'payload': {'type': 'user_message', 'message': 'continue'}}] * 2
    first, second = root / 'rollout-1.jsonl', root / 'rollout-2.jsonl'
    write_log(first, said_twice)
    write_log(second, [*said_twice, {'type': 'event_msg', 'payload': {'type': 'user_message', 'message': 'something new'}}])
    original = sources.ROOTS
    sources.ROOTS = roots
    try:
        one = sources.read_source({'provider': 'codex', 'paths': [str(first)]})
        both = sources.read_source({'provider': 'codex', 'paths': [str(first), str(second)]})
    finally:
        sources.ROOTS = original
    assert [event['content'] for event in one] == ['continue', 'continue'] and len({event['external_id'] for event in one}) == 2
    assert [event['content'] for event in both] == ['continue', 'continue', 'something new']


def test_a_turn_aborted_marker_uses_its_turn_id_and_a_different_reason_never_overwrites_another():
    records = [{'type': 'event_msg', 'timestamp': 't', 'payload': {'type': 'turn_aborted', 'turn_id': 'turn-9', 'reason': 'interrupted'}},
               {'type': 'event_msg', 'timestamp': 't', 'payload': {'type': 'turn_aborted', 'reason': 'replaced'}}]
    events = sources.parse_events(records, 'codex')
    assert events[0]['external_id'] == 'aborted-turn-9' and len(events) == 2


def test_no_id_leaks_a_hash_of_text_that_redaction_removed():
    token = 'ghp_' + 'a' * 36
    one = sources.parse_events([{'type': 'event_msg', 'timestamp': 't', 'payload': {'type': 'user_message', 'message': f'use {token}'}}], 'codex')
    other = sources.parse_events([{'type': 'event_msg', 'timestamp': 't', 'payload': {'type': 'user_message', 'message': 'use ghp_' + 'b' * 36}}], 'codex')
    assert one[0]['content'] == other[0]['content'] and one[0]['external_id'] == other[0]['external_id']


def test_claude_records_with_no_uuid_get_ids_that_do_not_depend_on_position():
    def turn(text):
        return {'type': 'user', 'timestamp': 't', 'message': {'content': [{'type': 'text', 'text': text}, {'type': 'tool_result', 'content': 'out ' + text}]}}
    both = by_content(sources.parse_events([turn('one'), sources._NEW_FILE, turn('two')], 'claude'))
    assert by_content(sources.parse_events([turn('two')], 'claude')) == {key: value for key, value in both.items() if 'two' in key}


def test_codex_rollouts_read_in_the_order_they_began_whatever_their_mtime(tmp_path, monkeypatch):
    root = tmp_path / 'codex'
    monkeypatch.setattr(sources, 'ROOTS', {'codex': [root], 'claude': []})
    meta = {'type': 'session_meta', 'payload': {'id': 'thread-1'}}
    older = root / 'rollout-2026-01-01T10-00-00-a.jsonl'
    newer = root / 'rollout-2026-02-01T10-00-00-a.jsonl'
    write_log(older, [meta, *codex_user_records(['first'])])
    write_log(newer, [meta, *codex_user_records(['second'], 'legacy')])
    os.utime(older, (2_000_000_000, 2_000_000_000))  # As after a restore or a copy.
    os.utime(newer, (1_000_000_000, 1_000_000_000))
    assert sources.catalog(force=True)[0]['paths'] == [str(older.resolve()), str(newer.resolve())]


def test_a_resumed_claude_session_can_be_found_by_its_own_id(tmp_path, monkeypatch):
    claude = tmp_path / 'claude'
    monkeypatch.setattr(sources, 'ROOTS', {'codex': [], 'claude': [claude]})
    write_log(claude / 'proj/resumed-session.jsonl', claude_records('parent-session'))
    entries = sources.catalog(force=True)
    assert entries[0]['external_id'] == 'parent-session'
    assert sources.match_sources('resumed-session', entries) == entries
    assert sources.match_sources('parent-session', entries) == entries


def test_titles_and_project_names_survive_half_an_emoji_a_long_folder_and_a_token(tmp_path, monkeypatch):
    claude, codex = tmp_path / 'claude', tmp_path / 'codex'
    monkeypatch.setattr(sources, 'ROOTS', {'codex': [codex], 'claude': [claude]})
    token = 'ghp_' + 'a' * 36
    write_log(claude / 'proj/s.jsonl', [{'type': 'custom-title', 'customTitle': 'Half \ud83d title', 'sessionId': 's'},
                                        {'sessionId': 's', 'cwd': '/work/half-\ud83d-' + token, 'type': 'user', 'uuid': 'u', 'message': {'content': 'hi'}}])
    write_log(codex / 'rollout-1.jsonl', [{'type': 'session_meta', 'payload': {'id': 't', 'cwd': '/work/' + 'x' * 230}}, *codex_user_records(['hi'])])
    entries = {entry['external_id']: entry for entry in sources.catalog(force=True)}
    json.dumps(entries).encode()
    title, project = entries['s']['title'], entries['s']['project']
    title.encode() and project.encode()
    assert token not in project and len(entries['t']['project']) == 200


def test_the_catalog_cache_starts_empty_even_when_the_clock_starts_near_zero(tmp_path, monkeypatch):
    claude = tmp_path / 'claude'
    monkeypatch.setattr(sources, 'ROOTS', {'codex': [], 'claude': [claude]})
    write_log(claude / 'proj/s.jsonl', claude_records('s'))
    sources._CACHE.update(at=0, items=[])
    monkeypatch.setattr(sources.time, 'monotonic', lambda: 1.5)
    assert len(sources.catalog()) == 1


def test_a_message_that_starts_by_talking_about_agents_md_is_kept():
    text = '# AGENTS.md instructions are out of date, please rewrite them'
    assert [event['content'] for event in sources.parse_events(codex_user_records([text], 'legacy'), 'codex')] == [text]
    assert [event['content'] for event in sources.parse_events(claude_user_records([text]), 'claude')] == [text]
    # With its block, even one cut off before its end, the heading is still injected context.
    cut_off = '# AGENTS.md instructions for /work/coforge\n\n<INSTRUCTIONS>\nSynthetic rules with no end'
    assert sources.parse_events(codex_user_records([cut_off], 'legacy'), 'codex') == []


@pytest.mark.parametrize('text', [
    'gsk_' + 'a' * 40,
    'SG.' + 'a' * 22 + '.' + 'b' * 43,
    'whsec_' + 'a' * 32,
    'https://hooks.slack.com/services/T00000000/B00000000/' + 'a' * 24,
    'https://discord.com/api/webhooks/123456/' + 'a' * 40,
    'Cookie: session=abcdef0123456789abcdef',
    '"set-cookie": "session=abcdef0123456789abcdef"',
    'Authorization: abcdef0123456789abcdef',
])
def test_more_credential_shapes_are_redacted(text):
    once = sources.redact(text)
    assert 'abcdef0123456789' not in once and 'a' * 20 not in once and '[REDACTED' in once
    assert sources.redact(once) == once


@pytest.mark.parametrize('text', ['Cookie: a=1', 'Authorization: required for this route', 'cookie: string;'])
def test_short_or_prose_values_after_those_names_are_left_alone(text):
    assert sources.redact(text) == text


def test_redaction_reaches_a_fixed_point_on_a_key_it_only_finds_in_two_steps():
    text = 'sk-abcdefghijklmnop-sk-abcdefghijklmnop'
    once = sources.redact(text)
    assert sources.redact(once) == once and 'abcdefghijklmnop' not in once
    event = {'kind': 'message', 'role': 'user', 'content': once}
    assert sources.event_hash(event) == sources.event_hash({**event, 'content': sources.redact(once)})


# ---- Failures Codex records about a command, and context an editor adds ------------------

def codex_call(call='k1', name='exec', output='Script completed\nWall time: 0.2 seconds\nOutput:\nok'):
    return ({'type': 'response_item', 'payload': {'id': 'c-' + call, 'type': 'custom_tool_call', 'name': name, 'call_id': call, 'input': 'run()'}},
            {'type': 'response_item', 'payload': {'id': 'o-' + call, 'type': 'custom_tool_call_output', 'call_id': call, 'output': output}})


def finished(kind, status='failed', **fields):
    return {'type': 'event_msg', 'payload': {'type': 'item_completed', 'item': {'id': 'item-1', 'type': kind, 'status': status, **fields}}}


def result_of(records):
    return next(event for event in sources.parse_events(records, 'codex') if event['kind'] == 'tool_result')


def test_a_command_that_failed_inside_a_script_marks_the_script_and_says_which():
    call, output = codex_call()
    meta = result_of([call, finished('CommandExecution', exit_code=2, command='pytest -q tests'), output])['meta']
    assert meta == {'is_error': True, 'failed_inside': 'Command exited 2: pytest -q tests'}


def test_an_mcp_call_that_failed_inside_a_script_or_on_its_own_counts():
    call, output = codex_call()
    assert result_of([call, finished('McpToolCall', server='github', tool='search'), output])['meta']['failed_inside'] == 'github tool failed: search'
    call, output = codex_call('item-1', 'mcp__github__search')
    assert result_of([call, finished('McpToolCall', server='github', tool='search'), output])['meta'] == {'is_error': True}, 'Its own output is the failure'


def test_a_finished_step_or_one_with_no_call_running_marks_nothing():
    call, output = codex_call()
    assert result_of([call, finished('CommandExecution', status='completed', exit_code=0, command='ls'), output])['meta'] == {}
    assert result_of([call, output, finished('CommandExecution', exit_code=1, command='later')])['meta'] == {}
    assert result_of([finished('CommandExecution', exit_code=1, command='earlier'), call, output])['meta'] == {}


def test_what_a_failed_step_says_is_redacted():
    call, output = codex_call()
    meta = result_of([call, finished('CommandExecution', exit_code=1, command='curl -H "Authorization: Bearer abcdef0123456789abcdef"'), output])['meta']
    assert 'abcdef0123456789' not in meta['failed_inside'] and '[REDACTED]' in meta['failed_inside']


def test_an_exec_result_with_a_nonzero_exit_in_its_own_result_object_is_a_failure():
    assert sources._codex_failed('Script completed\nWall time 0.2 seconds\nOutput:\n{"output":"pytest: 3 failed","wall_time_seconds":0.2,"exit_code":1}')
    assert sources._codex_failed('Script completed\nOutput:\n{"chunk_id":"a","wall_time_seconds":0.2,"exit_code":127,"output":""}')
    for fine in ('Script completed\nOutput:\n{"output":"ok","wall_time_seconds":0.2,"exit_code":0}',
                 'Script completed\nOutput:\n{"exit_code":1,"note":"a file the script printed"}',
                 'Script completed\nOutput:\n{"output":"x","wall_time_seconds":1,"exit_code":"1"}',
                 'Script completed\nOutput:\nsome text {"output":"x","wall_time_seconds":1,"exit_code":1}',
                 'Script completed\nOutput:\n[' + '[' * 100_000):
        assert not sources._codex_failed(fine), fine[:60]


def test_a_tool_result_with_no_output_still_arrives_so_it_does_not_look_unfinished():
    call, output = codex_call(output='')
    assert result_of([call, output])['content'] == '[no output]'
    records = [{'type': 'user', 'uuid': 'r', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 't', 'content': []}]}}]
    assert sources.parse_events(records, 'claude')[0]['content'] == '[no output]'


IDE_OPENED = '<ide_opened_file>The user opened the file /work/proj/app.py in the IDE. This may or may not be related to the current task.</ide_opened_file>'
IDE_SELECTED = '<ide_selection>The user selected the lines 3 to 5 from /work/proj/settings.py:\nDB_HOST = "internal.example"\n\nThis may or may not be related to the current task.</ide_selection>'
IDE_TERMINAL = '<terminal name="zsh">\nINTERNAL_OUTPUT=synthetic\n</terminal>'
IDE_BROWSER = '<browser_instruction>Use the browser tools.</browser_instruction>'
IDE_TAB = '<browser tabGroupId="1" tabId="2">https://intranet.example/</browser>'


@pytest.mark.parametrize('block', [IDE_OPENED, IDE_SELECTED, IDE_TERMINAL, IDE_BROWSER, IDE_TAB])
def test_what_an_editor_adds_to_a_claude_message_is_not_what_the_person_typed(block):
    record = {'type': 'user', 'uuid': 'u', 'message': {'role': 'user', 'content': [{'type': 'text', 'text': block}, {'type': 'text', 'text': 'why is this slow'}]}}
    events = sources.parse_events([record], 'claude')
    assert [(event['kind'], event['role'], event['content']) for event in events] == [('message', 'user', 'why is this slow')]


def test_a_message_of_only_editor_context_is_no_message_and_no_title(tmp_path, monkeypatch):
    assert sources.parse_events([{'type': 'user', 'uuid': 'u', 'message': {'content': [{'type': 'text', 'text': IDE_OPENED}]}}], 'claude') == []
    monkeypatch.setitem(sources.ROOTS, 'claude', [tmp_path])
    write_log(tmp_path / 'p/s.jsonl', [{'type': 'user', 'uuid': 'u', 'sessionId': 's', 'message': {'content': [{'type': 'text', 'text': IDE_SELECTED}, {'type': 'text', 'text': 'why is this slow'}]}}])
    assert next(entry for entry in sources.catalog(force=True) if entry['external_id'] == 's')['title'] == 'why is this slow'


def test_an_attachments_placeholder_does_not_shield_the_block_after_it():
    record = {'type': 'user', 'uuid': 'u', 'message': {'content': [{'type': 'text', 'text': IDE_OPENED}, {'type': 'image', 'source': {'data': 'x'}}, {'type': 'text', 'text': IDE_TERMINAL}, {'type': 'text', 'text': 'look at this'}]}}
    assert sources.parse_events([record], 'claude')[0]['content'] == '[image not synced]\nlook at this'


@pytest.mark.parametrize('typed', ['<terminal> is a nice tag', '<browser>x</browser> is what I mean', 'I saw <ide_selection> in a log', '<ide_selection>never closed'])
def test_a_person_talking_about_these_tags_keeps_their_words(typed):
    record = {'type': 'user', 'uuid': 'u', 'message': {'content': [{'type': 'text', 'text': typed}]}}
    assert sources.parse_events([record], 'claude')[0]['content'] == typed


def test_a_claude_shell_command_is_labeled_as_one_so_preview_can_say_so():
    events = sources.parse_events([{'type': 'user', 'uuid': 'b', 'message': {'content': '<bash-stdout>out</bash-stdout>'}}, {'type': 'user', 'uuid': 'c', 'message': {'content': '<command-name>/x</command-name>'}}], 'claude')
    assert [event['meta'].get('origin') for event in events] == ['shell', None]


@pytest.mark.parametrize('text,leaked', [
    ('pypi-AgEIcHlwaS5vcmcCJGQ0OTc5', 'AgEIcHlwaS5vcmcCJGQ0OTc5'),
    ('dckr_pat_abcdefghijklmnopqrstuvwxyz', 'abcdefghijklmnopqrstuvwxyz'),
    ('dop_v1_' + 'ab12' * 16, 'ab12ab12'),
    ('shpat_' + 'ab12' * 8, 'ab12ab12'),
    ('sbp_' + 'ab12' * 10, 'ab12ab12'),
    ('xai-' + 'Ab1' * 20, 'Ab1Ab1'),
    ('pplx-' + 'Ab1' * 20, 'Ab1Ab1'),
    ('r8_' + 'Ab1' * 12, 'Ab1Ab1'),
    ('lin_api_' + 'Ab1' * 12, 'Ab1Ab1'),
    ('sntrys_' + 'Ab1' * 12, 'Ab1Ab1'),
    ('tvly-' + 'Ab1' * 12, 'Ab1Ab1'),
    ('figd_' + 'Ab1' * 12, 'Ab1Ab1'),
    ('AGE-SECRET-KEY-1' + 'QW3' * 10, 'QW3QW3'),
    ('api key: Xy7Qk2Lm9Tz4', 'Xy7Qk2Lm9Tz4'),
    ('Secret Key: Xy7Qk2Lm9Tz4', 'Xy7Qk2Lm9Tz4'),
    ('ENCRYPTION_KEY=Xy7Qk2Lm9Tz4', 'Xy7Qk2Lm9Tz4'),
    ('SIGNING_KEY=Xy7Qk2Lm9Tz4', 'Xy7Qk2Lm9Tz4'),
    ('MASTER_KEY=Xy7Qk2Lm9Tz4', 'Xy7Qk2Lm9Tz4'),
    ('AccountKey=Xy7Qk2Lm9Tz4', 'Xy7Qk2Lm9Tz4'),
    ('db_pass=Xy7Qk2Lm9Tz4', 'Xy7Qk2Lm9Tz4'),
    ('passphrase=Xy7Qk2Lm9Tz4', 'Xy7Qk2Lm9Tz4'),
    ('mysql -u root -pXy7Qk2Lm9Tz4 db', 'Xy7Qk2Lm9Tz4'),
    ('https://x.blob.example/a?sv=1&sig=Xy7Qk2Lm9Tz4', 'Xy7Qk2Lm9Tz4'),
    ('https://s3.example/a?X-Amz-Signature=Xy7Qk2Lm9Tz4&x=1', 'Xy7Qk2Lm9Tz4'),
    ('<password>Xy7Qk2Lm9Tz4</password>', 'Xy7Qk2Lm9Tz4'),
    ('[{"name":"API_KEY","value":"Xy7Qk2Lm9Tz4"}]', 'Xy7Qk2Lm9Tz4'),
])
def test_more_credential_shapes_are_redacted_and_stay_stable(text, leaked):
    once = sources.redact(text)
    assert leaked not in once and sources.redact(once) == once


@pytest.mark.parametrize('text', ['pypi-simple-index-mirror', 'xai-sdk-python', 'first_pass = 3', 'mysql -p', 'mysql --port 3306', 'the sig= parameter', 'r8_short', 'the master key idea'])
def test_words_that_only_look_like_those_stay(text):
    assert sources.redact(text) == text


def test_a_pathologically_nested_export_is_an_ordinary_refusal():
    with pytest.raises(sources.SourceError):
        sources.parse_export('[' * 100_000)


CONTEXT_BLOCKS = {
    'ide': ('# Context from my IDE setup:\n\n## Active file: payroll/salaries-2026.csv\n\n## Active selection of the file:\nalice,210000\nbob,195000\n'
            '## Open tabs:\n- salaries-2026.csv: payroll/salaries-2026.csv\n- notes.md: notes.md\n\n## My request for Codex:\n'),
    'selected': '\n# Selected text:\n\n## Selection 1: payroll/salaries-2026.csv (lines 1-2)\nalice,210000\nbob,195000\n\n## My request for Codex:\n',
    'latex': '\n# Open LaTeX document\nThe user has this source file open in the document editor: "payroll/report.tex".\nKeep the current editor open.\n\n## My request:\n',
    'chrome': '\n# Chrome tabs:\n- The user has the Chrome extension side panel open.\n- Current URL: https://intranet.example.com/payroll\n\n## My request:\n',
    'no colon': '# Selected text\nalice,210000\n\n## My request for Codex:\n',
}


def codex_paths(block, typed='Fix the login redirect'):
    text = block + typed
    wrapped = [{'type': 'input_text', 'text': text}]
    return {
        'UserMessage item': [{'type': 'event_msg', 'timestamp': 't', 'payload': {'type': 'item_completed', 'item': {'id': 'u1', 'type': 'UserMessage', 'content': [{'type': 'text', 'text': text}]}}}],
        'legacy user_message': [{'type': 'event_msg', 'timestamp': 't', 'payload': {'type': 'user_message', 'message': text}}],
        'response item': [{'type': 'response_item', 'timestamp': 't', 'payload': {'id': 'm1', 'type': 'message', 'role': 'user', 'content': wrapped}}],
    }


@pytest.mark.parametrize('name', sorted(CONTEXT_BLOCKS))
@pytest.mark.parametrize('detail', ['full', 'messages'])
def test_what_codex_clients_put_ahead_of_a_request_is_not_what_a_person_typed(name, detail):
    for records in codex_paths(CONTEXT_BLOCKS[name]).values():
        events = sources.parse_events(records, 'codex', detail=detail)
        assert [(e['kind'], e['role'], e['content']) for e in events] == [('message', 'user', 'Fix the login redirect')]
        assert sources._first_human(records, 'codex') == 'Fix the login redirect'


def test_a_selection_that_quotes_the_request_heading_does_not_pass_as_the_request():
    block = '# Context from my IDE setup:\n\n## Active selection of the file:\n## My request for Codex:\nprivate selected line\n\n## My request for Codex:\n'
    assert sources._human_text(block + 'The real request') == 'The real request'
    typed_under_older_heading = '# Selected text:\n\nprivate\n## My request:\nquoted\n## My request for Codex:\nThe real request'
    assert sources._human_text(typed_under_older_heading) == 'The real request'


def test_a_codex_context_block_after_other_injected_blocks_goes_too():
    text = '<environment_context>machine</environment_context>\n' + CONTEXT_BLOCKS['ide'] + 'Fix it'
    assert sources._human_text(text) == 'Fix it'


@pytest.mark.parametrize('text', [
    '# Context from my IDE setup: what does this heading mean?',
    '# Selected text:\nI wrote this heading myself, and no request heading follows.',
    '# Open LaTeX document\nA person writing markdown.',
    'Why does the log hold\n# Context from my IDE setup:\nand then\n## My request for Codex:\nlike that?',
    '# Chrome tabs are slow',
])
def test_a_person_writing_the_same_words_keeps_them_exactly(text):
    assert sources._human_text(text) is text


def test_a_compressed_rollout_is_titled_by_what_was_typed_even_if_an_older_scan_remembered_otherwise(tmp_path, monkeypatch):
    home = tmp_path / 'home'
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.delenv('CODEX_HOME', raising=False)
    monkeypatch.setattr(sources, 'ROOTS', sources.default_roots())
    monkeypatch.setattr(sources, 'zstd_tool', lambda: str(tool))
    tool = tmp_path / 'fake-zstd'
    tool.write_text('#!/bin/sh\nexec cat "$3"\n')
    tool.chmod(0o755)
    log = home / '.codex/sessions/rollout-2026-10-01T10-00-00-019a0000-0000-7000-8000-00000000aaaa.jsonl.zst'
    log.parent.mkdir(parents=True)
    meta = {'type': 'session_meta', 'payload': {'id': 'thread-z', 'cwd': '/work/x'}}
    log.write_text('\n'.join(json.dumps(r) for r in [meta, *codex_paths(CONTEXT_BLOCKS['ide'])['UserMessage item']]) + '\n')
    status = log.stat()
    cache = tmp_path / 'heads.json'
    old = {'external_id': 'thread-z', 'project': 'x', 'title': '# Context from my IDE setup: ## Active file: payroll/salaries-2026.csv'}
    cache.write_text(json.dumps({str(log): [status.st_size, status.st_mtime, old]}))
    item = next(e for e in sources.catalog(force=True, head_cache=cache) if e['external_id'] == 'thread-z')
    assert item['title'] == 'Fix the login redirect'
    assert 'payroll' not in cache.read_text()


def test_a_report_keeps_its_line_breaks_and_anything_in_angle_brackets():
    report = 'Findings:\n1. Vec<u8> is copied\n2. if a < b and c > d then fail\n```\nfn x() {\n    y();\n}\n```'
    text = f'<task-notification>\n<task-id>abc</task-id>\n<status>completed</status>\n<summary>Done</summary>\n<result>{report}</result>\n</task-notification>'
    events = sources.parse_events([{'type': 'user', 'uuid': 'n', 'origin': {'kind': 'task-notification'}, 'message': {'content': text}}], 'claude')
    assert events[0]['content'] == 'abc\ncompleted\nDone\n' + report
    shell = sources.parse_events([{'type': 'user', 'uuid': 's', 'message': {'content': '<bash-stdout>a.txt\nb.txt</bash-stdout><bash-stderr></bash-stderr>'}}], 'claude')
    assert shell[0]['content'] == 'a.txt\nb.txt'
    command = sources.parse_events([{'type': 'user', 'uuid': 'c', 'message': {'content': '<command-name>/review</command-name><command-args>main</command-args>'}}], 'claude')
    assert command[0]['content'] == '/review main'


def test_stripping_marker_tags_stays_linear():
    started = time.monotonic()
    sources._tag_text('<status>' * 50_000 + ' ' * 200_000 + '<' * 200_000)
    assert time.monotonic() - started < 2


def test_a_codex_web_search_is_a_tool_step_and_its_query_is_redacted():
    records = [{'type': 'response_item', 'timestamp': 't1', 'payload': {'type': 'web_search_call', 'status': 'completed', 'action': {'type': 'search', 'query': 'sqlite wal token=abc123456789'}}},
               {'type': 'response_item', 'timestamp': 't2', 'payload': {'type': 'web_search_call', 'status': 'completed'}}]
    events = sources.parse_events(records, 'codex')
    assert [(e['kind'], e['tool_name']) for e in events] == [('tool_call', 'web_search'), ('tool_result', 'web_search')]
    assert 'sqlite wal' in events[0]['content'] and 'abc123456789' not in events[0]['content']
    assert events[0]['call_id'] == events[1]['call_id'] and 'abc123456789' not in events[0]['external_id']
    assert events[1]['content'] == sources._NO_OUTPUT
    assert sources.parse_events(records, 'codex') == events, 'The same record keeps its ID'
    assert sources.parse_events(records, 'codex', detail='messages') == []


def test_a_cut_event_never_reports_a_negative_or_too_short_count():
    event = sources._event('x', 'tool_result', 'tool', 'password=a ' * 18_000)
    assert event['truncated'] is True and event['full_chars'] >= sources.MAX_EVENT_CHARS
    assert '-' not in event['content'].split('characters not synced')[0].rsplit('[… ', 1)[-1]
    assert sources.redact(event['content']) == event['content']


@pytest.mark.parametrize('text,secret', [
    ('open https://coforge.example.com/?invite=Zq9Xabcdefghijklmnopqrst', 'Zq9X'),
    ('curl "http://127.0.0.1:8010/api/x?a=1&invite=Zq9Xabcdefghijklmnopqrst"', 'Zq9X'),
    ('COFORGE_SIGNUP_CODE="pick-something-private" bash scripts/serve.sh', 'pick-something'),
    ('COFORGE_SIGNUP_CODE=abc123def bash scripts/serve.sh', 'abc123def'),
    ('signup_code: abc123def', 'abc123def'),
    ('{"invite_code":"Zq9Xabcdef"}', 'Zq9X'),
])
def test_coforges_own_invitations_and_sign_up_code_are_redacted(text, secret):
    cleaned = sources.redact(text)
    assert secret not in cleaned and '[REDACTED' in cleaned and sources.redact(cleaned) == cleaned


@pytest.mark.parametrize('text', ['invite_code: str | None = Field(default=None)', "link: '/?invite=' + code", 'Please invite the team.'])
def test_code_and_prose_about_invitations_stay_readable(text):
    assert sources.redact(text) == text
