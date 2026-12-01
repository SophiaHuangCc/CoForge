"""Local text-conversation adapters. Discovery never shares content with a project.

Only an explicit attachment copies selected visible messages. Tool payloads,
reasoning blocks and system/developer instructions are excluded. Local log formats
are adapters, not official provider APIs; formats and coverage can change.
"""
import hashlib
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

ROOTS = {'codex': [Path.home()/'.codex/sessions', Path.home()/'.codex/archived_sessions'], 'claude': [Path.home()/'.claude/projects']}
MAX_BYTES = 100_000_000
_CACHE = {'at': 0, 'items': []}

class SourceError(ValueError):
    pass


def redact(text):
    # Redact common credentials before preview, storage, indexing or provider use.
    text = re.sub(r'<system-reminder>.*?</system-reminder>', '', text, flags=re.S)
    text = re.sub(r'\b(?:cf_agent_|sc_agent_)[A-Za-z0-9_-]{20,}', '[REDACTED CREDENTIAL]', text)
    text = re.sub(r'\bsk-(?:ant-)?[A-Za-z0-9_-]{12,}', '[REDACTED API KEY]', text)
    text = re.sub(r'(?im)(\b[A-Z_]*(?:TOKEN|API_KEY|SECRET|PASSWORD)\b[\"\x27]?\s*[=:]\s*[\"\x27]?)[^\s\"\x27,}]+', r'\1[REDACTED]', text)
    text = re.sub(r'(?i)(Bearer\s+)[A-Za-z0-9._~+/-]{12,}', r'\1[REDACTED]', text)
    return text


def visible_text(content):
    if isinstance(content, str):
        return redact(content)
    if not isinstance(content, list):
        return ''
    return redact('\n'.join(block.get('text', '') for block in content
                 if isinstance(block, dict) and block.get('type') in ('text','input_text','output_text') and isinstance(block.get('text'), str)))


INJECTED_PREFIXES = (
    '<environment_context>', '<user_instructions>', '# AGENTS.md instructions', '<permissions instructions>',
    '<turn_aborted>', '<user_shell_command>', '<command-name>', '<command-message>', '<local-command-stdout>',
    '<local-command-stderr>', 'Caveat: The messages below were generated', '<collaboration_mode>', '<INSTRUCTIONS>',
    '[Request interrupted by user',
)


EDITOR_TAGS = re.compile(r'<(ide_opened_file|ide_selection|ide_diagnostics|system-reminder)>.*?</\1>\s*', re.S)


def injected(text):
    """Context a coding tool injected on the developer's behalf, not text they typed."""
    stripped = text.strip()
    if stripped.startswith(INJECTED_PREFIXES):
        return True
    match = re.match(r'^<([A-Za-z_][\w -]*)>', stripped)
    return bool(match and stripped.endswith(f'</{match.group(1)}>'))


def parse_records(records, provider):
    messages = {}
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            continue
        if provider == 'codex':
            payload = record.get('payload', {})
            if record.get('type') == 'event_msg' and isinstance(payload, dict) and payload.get('type') == 'thread_rolled_back':
                # An edited message replaces the last N turns; drop them.
                turns = int(payload.get('num_turns') or 0)
                ordered = list(messages.values())
                starts = [i for i, m in enumerate(ordered) if m['role'] == 'user']
                if turns > 0 and starts:
                    ordered = ordered[:starts[-turns]] if turns <= len(starts) else []
                    messages = {m['external_id']: m for m in ordered}
                continue
            if record.get('type') != 'response_item' or not isinstance(payload, dict) or payload.get('type') != 'message':
                continue
            if payload.get('channel') == 'analysis':
                continue
            role = payload.get('role')
            text = visible_text(payload.get('content'))
            external_id = payload.get('id') or f"record-{record.get('ordinal', index)}"
        else:
            if record.get('isSidechain') or record.get('isMeta') or record.get('isCompactSummary') or record.get('type') not in ('user','assistant'):
                continue
            payload = record.get('message', {})
            if not isinstance(payload, dict):
                continue
            role = record['type']
            text = visible_text(payload.get('content'))
            external_id = record.get('uuid') or f'record-{index}'
        if role not in ('user','assistant') or not text.strip():
            continue
        if role == 'user':
            text = EDITOR_TAGS.sub('', text)
        if role == 'user' and (not text.strip() or injected(text)):
            continue
        # A repeated ID represents a newer persisted version, not another message.
        messages[str(external_id)] = {'external_id':str(external_id), 'role':role, 'content':text,
                                     'timestamp':str(record.get('timestamp') or '')[:80]}
    return list(messages.values())


def allowed(path, provider):
    resolved = Path(path).resolve()
    return any(root.expanduser().resolve() in resolved.parents for root in ROOTS.get(provider, [])) and resolved.suffix == '.jsonl'


def read_source(entry):
    path = Path(entry['path'])
    if not allowed(path, entry['provider']) or not path.is_file():
        raise SourceError('The selected local conversation is unavailable. Its previously imported messages are preserved.')
    if path.stat().st_size > MAX_BYTES:
        raise SourceError('This local log exceeds 100 MB. Import a selected conversation export instead.')
    def records(handle):
        for line in handle:
            try:
                yield json.loads(line)
            except ValueError:
                # Active logs can end with a partial write; the next poll retries.
                continue
    with path.open(encoding='utf-8', errors='replace') as handle:
        messages = parse_records(records(handle), entry['provider'])
    if not messages:
        raise SourceError('No supported visible user/assistant messages found in this conversation. Tools, images and hidden reasoning are not imported.')
    if len(messages) > 10000:
        raise SourceError('This log has more than 10,000 visible messages. Import a smaller conversation export.')
    return messages


def title_index():
    result = {}
    path = Path.home()/'.codex/session_index.jsonl'
    if path.is_file():
        # Only metadata, never conversation bodies.
        with path.open(encoding='utf-8', errors='replace') as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                    if row.get('id') and row.get('thread_name'):
                        result[row['id']] = redact(str(row['thread_name']))[:160]
                except (ValueError, AttributeError):
                    continue
    return result


def catalog(force=False):
    if not force and time.monotonic()-_CACHE['at'] < 10:
        return _CACHE['items']
    names = title_index()
    candidates = []
    for provider, roots in ROOTS.items():
        for root in roots:
            if not root.is_dir():
                continue
            for parent, directories, files in os.walk(root, followlinks=False):
                directories[:] = [d for d in directories if d != 'subagents']
                for name in files:
                    path = Path(parent)/name
                    if name.endswith('.jsonl') and allowed(path, provider):
                        try:
                            candidates.append((path.stat().st_mtime, provider, path))
                        except OSError:
                            pass
                    if len(candidates) >= 5000:
                        break
                if len(candidates) >= 5000:
                    break
    items = []
    for mtime, provider, path in sorted(candidates, key=lambda row:row[0], reverse=True)[:500]:
        external_id, title, project = path.stem, '', ''
        try:
            with path.open(encoding='utf-8', errors='replace') as handle:
                head = handle.read(65536)
            lines = head.splitlines()
            for line in lines:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(row, dict):
                    continue
                if provider == 'codex' and row.get('type') == 'session_meta':
                    payload = row.get('payload', {})
                    if not isinstance(payload,dict):continue
                    external_id = str(payload.get('id') or payload.get('session_id') or external_id)
                    project = Path(payload.get('cwd') or '').name
                if provider == 'claude':
                    external_id = str(row.get('sessionId') or external_id)
                    project = Path(row.get('cwd') or '').name or project
                    if not title and row.get('type') == 'user' and not row.get('isMeta'):
                        message = row.get('message', {})
                        text = visible_text(message.get('content')) if isinstance(message, dict) else ''
                        title = ' '.join(text.split())[:120]
            title = names.get(external_id, title) or f'{provider.title()} conversation · {external_id[-12:]}'
            identifier = hashlib.sha256((provider+'\0'+str(path.resolve())).encode()).hexdigest()
            items.append({'id':identifier,'provider':provider,'external_id':external_id,'title':title,'project':project,
                          'updated_at':datetime.fromtimestamp(mtime,timezone.utc).isoformat(),'path':str(path.resolve())})
        except OSError:
            continue
    _CACHE.update(at=time.monotonic(), items=items)
    return items


def find_source(identifier):
    # An opaque ID is resolved against known roots; callers cannot submit a path.
    for entry in catalog(force=True):
        if entry['id'] == identifier:
            return entry
    raise SourceError('This conversation is no longer in the local catalog. Refresh the picker or import an export.')


def parse_export(raw):
    try:
        value = json.loads(raw)
    except ValueError:
        raise SourceError('Choose a JSON conversation export. Plain text is not automatically assigned to speakers.') from None
    if isinstance(value, list) and value and all(isinstance(v,dict) and 'role' in v for v in value):
        rows = value
    elif isinstance(value, dict) and isinstance(value.get('messages'), list):
        rows = value['messages']
    elif isinstance(value, dict) and isinstance(value.get('chat_messages'), list):
        rows = [{'role':'user' if m.get('sender') == 'human' else 'assistant','content':m.get('text',''),'id':m.get('uuid'),'timestamp':m.get('created_at','')} for m in value['chat_messages'] if isinstance(m,dict) and m.get('sender') in ('human','assistant')]
    elif isinstance(value, dict) and isinstance(value.get('mapping'), dict):
        mapping = value['mapping'];current = value.get('current_node');chain = [];seen = set()
        while isinstance(current,str) and current and current in mapping and current not in seen:
            seen.add(current);node=mapping[current]
            if not isinstance(node,dict):raise SourceError('Unsupported conversation mapping node.')
            if isinstance(node.get('message'),dict):chain.append(node['message'])
            current=node.get('parent')
        rows=[]
        for m in reversed(chain):
            author=m.get('author');content=m.get('content')
            role=author.get('role') if isinstance(author,dict) else None
            parts=content.get('parts',[]) if isinstance(content,dict) else []
            if not isinstance(parts,list):parts=[]
            if m.get('channel') != 'analysis':rows.append({'role':role,'content':'\n'.join(p for p in parts if isinstance(p,str)),'id':m.get('id'),'timestamp':str(m.get('create_time') or '')})
    else:
        raise SourceError('Unsupported export. Use one conversation with messages, chat_messages, or a ChatGPT mapping; do not upload an entire account archive.')
    messages=[]
    for index,row in enumerate(rows):
        if not isinstance(row,dict) or row.get('role') not in ('user','assistant') or row.get('channel')=='analysis':
            continue
        text=visible_text(row.get('content'))
        if text.strip():messages.append({'external_id':str(row.get('id') or f'import-{index}'),'role':row['role'],'content':text,'timestamp':export_timestamp(row.get('timestamp'))})
    if not messages or len(messages)>10000:
        raise SourceError('The export must contain 1–10,000 supported visible messages.')
    return messages


def export_timestamp(value):
    if not value:return ''
    try:
        if isinstance(value,(int,float)) or re.fullmatch(r'\d+(?:\.\d+)?',str(value)):
            return datetime.fromtimestamp(float(value),timezone.utc).isoformat()
    except (ValueError,OverflowError,OSError):
        return ''
    return str(value)[:80]
