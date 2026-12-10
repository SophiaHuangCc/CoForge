"""Synthetic logs shaped like real Codex and Claude Code files. No real content."""
import json


def codex_records(thread='thread-1'):
    return [
        {'type': 'session_meta', 'timestamp': '2026-11-04T10:00:00Z', 'payload': {'id': thread, 'cwd': '/work/coforge', 'thread_source': 'user', 'source': 'vscode'}},
        # The client injects context with role=user; only the item below is what a person typed.
        {'type': 'response_item', 'timestamp': '2026-11-04T10:00:01Z', 'payload': {'id': 'ctx', 'type': 'message', 'role': 'user', 'content': [{'type': 'input_text', 'text': '<environment_context>private machine details</environment_context>'}]}},
        {'type': 'response_item', 'timestamp': '2026-11-04T10:00:01Z', 'payload': {'id': 'dev', 'type': 'message', 'role': 'developer', 'content': [{'type': 'input_text', 'text': 'Hidden developer instruction'}]}},
        {'type': 'event_msg', 'timestamp': '2026-11-04T10:00:02Z', 'payload': {'type': 'item_completed', 'item': {'id': 'u1', 'type': 'UserMessage', 'content': [{'type': 'text', 'text': 'Which database should we use for sync?'}]}}},
        {'type': 'response_item', 'timestamp': '2026-11-04T10:00:03Z', 'payload': {'id': 'r1', 'type': 'reasoning', 'summary': [], 'encrypted_content': 'opaque-private-reasoning'}},
        {'type': 'response_item', 'timestamp': '2026-11-04T10:00:04Z', 'payload': {'id': 'c1', 'type': 'function_call', 'name': 'exec_command', 'namespace': '', 'call_id': 'call-1', 'arguments': '{"cmd": "grep -rn sqlite backend/ && export API_TOKEN=abc123456789"}'}},
        {'type': 'response_item', 'timestamp': '2026-11-04T10:00:05Z', 'payload': {'id': 'o1', 'type': 'function_call_output', 'call_id': 'call-1', 'output': [{'type': 'input_text', 'text': 'backend/app/db.py:2:import sqlite3'}, {'type': 'input_image', 'image_url': 'data:image/png;base64,AAAA'}]}},
        {'type': 'response_item', 'timestamp': '2026-11-04T10:00:06Z', 'payload': {'id': 'c2', 'type': 'custom_tool_call', 'name': 'apply_patch', 'call_id': 'call-2', 'input': '*** Begin Patch\n*** Update File: backend/app/history.py\n+events\n*** End Patch'}},
        {'type': 'response_item', 'timestamp': '2026-11-04T10:00:07Z', 'payload': {'id': 'o2', 'type': 'custom_tool_call_output', 'call_id': 'call-2', 'output': 'Done'}},
        {'type': 'response_item', 'timestamp': '2026-11-04T10:00:08Z', 'payload': {'id': 'a1', 'type': 'message', 'role': 'assistant', 'phase': 'final_answer', 'content': [{'type': 'output_text', 'text': 'I suggest SQLite on the server for the alpha.'}]}},
        {'type': 'compacted', 'timestamp': '2026-11-04T10:00:09Z', 'payload': {'window_id': 'w1', 'replacement_history': 'opaque'}},
        {'type': 'event_msg', 'timestamp': '2026-11-04T10:00:10Z', 'payload': {'type': 'turn_aborted', 'reason': 'interrupted'}},
    ]


def codex_turn(index, text):
    return [
        {'type': 'event_msg', 'timestamp': f'2026-11-04T10:0{index}:00Z', 'payload': {'type': 'item_completed', 'item': {'id': f'u-{index}', 'type': 'UserMessage', 'content': [{'type': 'text', 'text': text}]}}},
        {'type': 'response_item', 'timestamp': f'2026-11-04T10:0{index}:30Z', 'payload': {'id': f'a-{index}', 'type': 'message', 'role': 'assistant', 'content': [{'type': 'output_text', 'text': f'Reply to: {text}'}]}},
    ]


def codex_subthread(parent='thread-1'):
    return [{'type': 'session_meta', 'payload': {'id': 'sub-1', 'parent_thread_id': parent, 'thread_source': 'guardian_review', 'source': {'subagent': {'other': 'guardian'}}}},
            {'type': 'response_item', 'payload': {'id': 'x', 'type': 'message', 'role': 'assistant', 'content': [{'type': 'output_text', 'text': 'Guardian internals'}]}}]


def claude_records(session='session-1', title='Auth plan'):
    common = {'sessionId': session, 'cwd': '/work/coforge', 'timestamp': '2026-11-04T11:00:00Z'}
    return [
        {'type': 'custom-title', 'customTitle': 'Old title', 'sessionId': session},
        {**common, 'type': 'user', 'uuid': 'cu1', 'origin': {'kind': 'human'}, 'message': {'role': 'user', 'content': 'How should teammates sign in?<system-reminder>Injected reminder</system-reminder>'}},
        {**common, 'type': 'assistant', 'uuid': 'ca0', 'message': {'role': 'assistant', 'model': 'claude-test', 'content': [{'type': 'thinking', 'thinking': 'Private thinking', 'signature': 'sig'}]}},
        {**common, 'type': 'assistant', 'uuid': 'ca1', 'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': 'Reading the auth module.'}]}},
        {**common, 'type': 'assistant', 'uuid': 'ca2', 'message': {'role': 'assistant', 'content': [{'type': 'tool_use', 'id': 'toolu_1', 'name': 'Edit', 'input': {'file_path': '/work/coforge/auth.py', 'old_string': 'a', 'new_string': 'b'}}]}},
        {**common, 'type': 'user', 'uuid': 'cu2', 'toolUseResult': {}, 'message': {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': 'toolu_1', 'is_error': True, 'content': [{'type': 'text', 'text': 'String not found'}, {'type': 'image', 'source': {'data': 'QUJD'}}]}]}},
        {**common, 'type': 'user', 'uuid': 'cu3', 'origin': {'kind': 'task-notification'}, 'message': {'role': 'user', 'content': '<task-notification>Background job finished</task-notification>'}},
        {**common, 'type': 'user', 'uuid': 'cu4', 'isMeta': True, 'message': {'role': 'user', 'content': 'Skill instructions that were injected'}},
        {**common, 'type': 'user', 'uuid': 'cu5', 'message': {'role': 'user', 'content': '<command-name>/review</command-name><command-args>main</command-args>'}},
        {**common, 'type': 'attachment', 'uuid': 'att1', 'attachment': {'type': 'queued_command', 'commandMode': 'prompt', 'origin': {'kind': 'human'}, 'prompt': 'Also keep demo sign-in local.', 'source_uuid': 'queued-1', 'timestamp': '2026-11-04T11:00:30Z'}},
        {**common, 'type': 'attachment', 'uuid': 'att2', 'attachment': {'type': 'environment', 'text': 'private environment'}},
        {**common, 'type': 'assistant', 'uuid': 'side', 'isSidechain': True, 'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': 'Subagent internal step'}]}},
        {**common, 'type': 'system', 'uuid': 'sys1', 'subtype': 'compact_boundary'},
        {**common, 'type': 'system', 'uuid': 'sys2', 'subtype': 'stop_hook_summary'},
        {**common, 'type': 'assistant', 'uuid': 'ca3', 'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': 'We agreed on invitations and passwords.'}]}},
        {'type': 'custom-title', 'customTitle': title, 'sessionId': session},
    ]


def write_log(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w') as handle:
        for record in records:
            handle.write(json.dumps(record) + '\n')


def append_log(path, records):
    with path.open('a') as handle:
        for record in records:
            handle.write(json.dumps(record) + '\n')


def codex_user_records(texts, path='item'):
    """The same user text through each place a Codex log can carry it."""
    if path == 'item':
        return [{'type': 'event_msg', 'payload': {'type': 'item_completed', 'item': {'id': f'u-{i}', 'type': 'UserMessage', 'content': [{'type': 'text', 'text': text}]}}} for i, text in enumerate(texts)]
    if path == 'legacy':
        return [{'type': 'event_msg', 'payload': {'type': 'user_message', 'message': text}} for text in texts]
    return [{'type': 'response_item', 'payload': {'id': f'r-{i}', 'type': 'message', 'role': 'user', 'content': [{'type': 'input_text', 'text': text}]}} for i, text in enumerate(texts)]


def claude_user_records(texts):
    return [{'type': 'user', 'uuid': f'u-{i}', 'origin': {'kind': 'human'}, 'message': {'role': 'user', 'content': text}} for i, text in enumerate(texts)]


BROWSER_CONTEXT = '<in-app-browser-context source="app">\n# In app browser\nCurrent page: https://intranet.example/synthetic\n</in-app-browser-context>'
ANNOTATIONS = '\n# Response annotations\nA person selected text in the reply and commented on it.\n<response-annotations>\nComment: synthetic comment\n</response-annotations>'
HEARTBEAT = ('<heartbeat>\n<automation_id>synthetic</automation_id>\n<current_time_iso>2026-11-04T10:00:00Z</current_time_iso>\n'
             '<instructions>Synthetic automation prompt</instructions>\n</heartbeat>')
AGENTS_FILE = ('# AGENTS.md instructions for /work/coforge\n\n<INSTRUCTIONS>\nSynthetic repository rules\n</INSTRUCTIONS>\n'
               '<environment_context>\n<cwd>/work/coforge</cwd>\n</environment_context>')
