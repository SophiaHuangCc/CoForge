#!/usr/bin/env python3
"""CoForge connector: share selected Codex and Claude Code chats with your team.

Runs on each teammate's own computer. It is the only part of CoForge that reads
your local chat logs. Teammates never touch this computer: they read the copies
you chose to send to the shared server.

  connect    Link this computer to a project.
  list       Show chats found here. Nothing is uploaded.
  preview    Show what a chat would share. Nothing is uploaded.
  share      Preview, ask for confirmation, then upload one chat.
  watch      Keep shared chats in sync. Stop any time with Ctrl+C.
  status     Show everything you share in this project, and which computer each chat comes from.
  pause      Stop sending updates for one chat, keeping what is shared.
  resume     Start sending updates for a paused chat again.
  unshare    Hide one chat from the project. Its stored copy stays until deleted.
  delete     Permanently remove the shared copy of one chat.
  mcp-setup  Print how to give Claude Code or Codex the shared-history tools.
  install-skill  Install the CoForge project context skill in a selected project.

Standard library only. The original logs are only ever read.
"""
import argparse
from datetime import datetime
import getpass
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import pwd
import shlex
import shutil
import socket
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from context_agent import BAD_ADDRESS, NO_DETAIL, UNREACHABLE, Client, ClientError, coforge_home, load_config, printable, save_config  # noqa: E402


def _load_sources():
    # Bundled beside this file in a download; lives in the backend in a checkout.
    for candidate in (HERE / 'conversation_sources.py', HERE.parent / 'backend' / 'app' / 'conversation_sources.py'):
        if candidate.is_file():
            spec = importlib.util.spec_from_file_location('conversation_sources', candidate)
            module = importlib.util.module_from_spec(spec)
            sys.modules['conversation_sources'] = module
            spec.loader.exec_module(module)
            return module
    raise SystemExit('CoForge: conversation_sources.py is missing. Download the client bundle again.')


sources = _load_sources()
BATCH_BYTES = 4_000_000
BATCH_EVENTS = 500
HEARTBEAT_SECONDS = 10
RESCAN_SECONDS = 60
UPLOAD_TIMEOUT = 120
CATALOG_LIMIT = 5000
BUNDLED_CODEX = Path('/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex')
MESSAGES_ONLY_HELP = 'Leave out tool calls, tool results and session markers, which include compaction recaps and subagent reports'


def this_command(words):
    # Told to people in any folder, and the website has them run this by its full path.
    return f'{same_home()}python3 {shlex.quote(str(Path(__file__).resolve()))} {words}'


def same_home():
    """With HOME set to another folder, as the demo does for each computer, a printed command needs it too, or it reads another connection."""
    home = str(Path.home())
    try:
        usual = pwd.getpwuid(os.getuid()).pw_dir
    except KeyError:
        return ''
    return '' if home == usual else f'HOME={shlex.quote(home)} '


class Cancelled(Exception):
    """Someone backed out at a prompt. Every prompt comes before what it asks about, so nothing has happened."""


def ask(prompt, read=None):
    try:
        return (read or input)(prompt).strip()
    except (KeyboardInterrupt, EOFError):
        raise Cancelled from None


def say(message=''):
    try:
        print(printable(message), flush=True)
    except (OSError, ValueError):
        pass  # A closed pipe or a full log disk must not stop a watcher from syncing.


def clean(value):
    """One line of remote or log-derived text. Display only, never uploads."""
    return ' '.join(str(value or '').split())


def shares_file(server, workspace):
    key = hashlib.sha256(f'{server}\0{workspace}'.encode()).hexdigest()[:16]
    return coforge_home() / f'shares-{key}.json'


def saved_project():
    """The project this computer is connected to. An environment credential can be for another one, and then it is not known."""
    token = os.getenv('CONTEXT_AGENT_TOKEN')
    config = load_config()
    return None if token and token != config.get('token') else config.get('workspace_id')


def shares_path():
    config = load_config()
    server = (os.getenv('CONTEXT_API_URL') or config.get('server') or '').rstrip('/')
    token = os.getenv('CONTEXT_AGENT_TOKEN')
    if token and token != config.get('token'):
        # This credential can belong to a different project than the saved one.
        return shares_file(server, 'credential ' + hashlib.sha256(token.encode()).hexdigest())
    return shares_file(server, config.get('workspace_id') or '')


def load_shares(path=None):
    path = path or shares_path()
    try:
        legacy = coforge_home() / 'shares.json'
        if not path.exists() and legacy.exists() and load_config().get('workspace_id'):
            os.replace(legacy, path)  # From a connector that did not scope shares to a project yet.
        value = json.loads(path.read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def save_shares(shares, path=None):
    home = coforge_home()
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = path or shares_path()
    temporary = path.with_suffix(f'.{os.getpid()}.tmp')  # `share` and `watch` can both be writing.
    descriptor = os.open(temporary, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, 'w') as handle:
        json.dump(shares, handle, indent=2)
    os.replace(temporary, path)


def drop_share(cid, path=None):
    """Forget a chat at every address its project has had, or it comes back later as still shared.
    A file's name is a one-way hash of address and project, so only its entries can say which project it is for.
    An entry from before they said goes by its ID, which the server made for that one chat."""
    path = path or shares_path()
    entry = load_shares(path).get(cid)
    project = (entry.get('workspace_id') if isinstance(entry, dict) else None) or saved_project()
    for candidate in {path, *coforge_home().glob('shares-*.json')}:
        shares = load_shares(candidate)
        other = shares.get(cid)
        if other is not None and (candidate == path or not isinstance(other, dict) or other.get('workspace_id') in (None, project)):
            del shares[cid]
            save_shares(shares, candidate)


def move_shares(going, old_file, old_server, new_file, server, project):
    """One project keeps one list. What moved leaves the old file, and each chat remembers the addresses agreed to for it."""
    moved = {cid: {**share, 'workspace_id': project, 'addresses': sorted({*(share.get('addresses') or [old_server]), server})} for cid, share in going.items()}
    save_shares({**load_shares(new_file), **moved}, new_file)
    save_shares({cid: share for cid, share in load_shares(old_file).items() if cid not in going}, old_file)


def mine(share):
    """Someone else's credential on this computer must not answer for, or forget, this person's shares."""
    return share.get('owner_id') in (None, load_config().get('owner_id'))


def share_gone(error):
    """Only this server saying so ends a share. A proxy or tunnel can answer 404 too."""
    return error.status == 410 or (error.status == 404 and 'not shared from your account' in str(error.detail or ''))


def connected_client():
    if not load_config().get('token') and not os.getenv('CONTEXT_AGENT_TOKEN'):
        raise ClientError('This computer is not connected yet. Run: ' + this_command('connect --server <URL>'))
    return Client()


def credential():
    """The same one Client() would pick, and whose it is, which a running watcher has to notice changing."""
    config = load_config()
    return os.getenv('CONTEXT_AGENT_TOKEN') or config.get('token'), config.get('owner_id')


def chats():
    return sources.catalog(force=True, limit=CATALOG_LIMIT, head_cache=coforge_home() / 'compressed-logs.json', on_slow=say)


def short_time(value):
    if not value:
        return ''
    try:
        moment = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return moment.astimezone().strftime('%b %d %H:%M')
    except ValueError:
        return value[:16].replace('T', ' ')


def resolve(query):
    """Find one chat from the name a person would use for it."""
    entries = chats()
    matches = sources.match_sources(query, entries)
    if not matches:
        unread = sources.unread_compressed()
        hint = f' {plural(unread, "compressed Codex log|compressed Codex logs")} could not be read, because this computer has no zstd, and the chat may be in one of them. Install zstd, for example with `brew install zstd`.' if unread else ''
        raise ClientError(f'No chat here matches "{query}". Run `list` to see what this computer has.{hint}')
    if len(matches) == 1:
        return matches[0]
    say(f'{len(matches)} chats match "{query}":')
    for number, entry in enumerate(matches[:15], 1):
        # A fork keeps its name, and forks made close together share the start of their IDs.
        say(f"  {number:>2}. {describe(entry)}\n      ID: {clean(entry['external_id'])}")
    if not sys.stdin.isatty():
        raise ClientError('Be more specific, or use the chat ID.')
    answer = ask('Which one? (number, or Enter to cancel) ')
    if not answer.isdigit() or not 1 <= int(answer) <= len(matches[:15]):
        raise ClientError('Nothing selected.')
    return matches[int(answer) - 1]


def describe(entry):
    tool = 'Codex ' if entry['provider'] == 'codex' else 'Claude'
    project = f"  [{clean(entry['project'])}]" if entry.get('project') else ''
    locked = '  (compressed: needs zstd)' if entry.get('needs_zstd') else ''
    return f"{tool}  {short_time(entry['updated_at'])}  {clean(entry['title'])[:70]}{project}  {clean(entry['external_id'])[:8]}{locked}"


def plural(count, names):
    one, many = names.split('|')
    return f'{count} {one if count == 1 else many}'


def show_preview(entry, events):
    kinds = {}
    for event in events:
        kinds[event['kind']] = kinds.get(event['kind'], 0) + 1
    humans = [event for event in events if event['kind'] == 'message' and event['role'] == 'user']
    replies = [event for event in events if event['kind'] == 'message' and event['role'] == 'assistant']
    redacted = sum(event['content'].count('[REDACTED') for event in events)
    say(f"\n  {clean(entry['title'])}")
    say(f"  {'Codex' if entry['provider'] == 'codex' else 'Claude Code'} · {clean(entry.get('project')) or 'no project folder'} · {clean(entry['external_id'])}")
    say('  ' + ' · '.join(plural(count, name) for count, name in ((len(humans), 'message from you|messages from you'), (len(replies), 'reply|replies'),
                                                                  (kinds.get('tool_call', 0), 'tool call|tool calls'), (kinds.get('tool_result', 0), 'tool result|tool results'),
                                                                  (kinds.get('event', 0), 'session marker|session markers'))))
    size = sum(len(event['content']) for event in events)
    say(f"  {size / 1_000_000:.1f} MB of text · {plural(redacted, 'value|values')} redacted as credentials")
    recaps = [event for event in events if event.get('tool_name') == 'compaction_summary']
    if recaps:
        say(f"  Includes {plural(len(recaps), 'compaction summary|compaction summaries')}, the assistant's own recap of the chat: {sum(len(event['content']) for event in recaps):,} characters")
    shell = [event for event in events if (event.get('meta') or {}).get('origin') == 'shell']
    helpers = [event for event in events if event.get('tool_name') == 'agent_message' or (event.get('meta') or {}).get('origin') in ('task-notification', 'system')]
    if helpers:
        say(f"  Includes {plural(len(helpers), 'report from a subagent or background task|reports from subagents and background tasks')}, which can quote anything they read: {sum(len(event['content']) for event in helpers):,} characters")
    if shell:
        say(f"  Includes shell commands you ran yourself and their output, in {plural(len(shell), 'marker|markers')}: {sum(len(event['content']) for event in shell):,} characters")
    for label, event in (('First request', humans[0] if humans else None), ('Latest request', humans[-1] if len(humans) > 1 else None), ('Latest reply', replies[-1] if replies else None)):
        if event:
            say(f"\n  {label}:\n    {clean(event['content'])[:280]}")
    say()


def lost_its_call(event):
    """A result read without the rollout holding its call. Only the tool's name is missing, and sending it would erase the stored one."""
    return event.get('kind') == 'tool_result' and event.get('call_id') and not event.get('tool_name')


def to_upload(events, manifest):
    """What is new or edited. A stored event keeps its ordinal and a new one goes after
    all of them, so an event missing from the log stays in place and nothing renumbers."""
    next_ordinal = max((known[1] for known in manifest.values()), default=0) + 1
    changed = []
    for event in events:
        known = manifest.get(event['external_id'])
        if not known:
            changed.append({**event, 'ordinal': next_ordinal})
            next_ordinal += 1
        elif known[0] != sources.event_hash(event) and not lost_its_call(event):
            changed.append({**event, 'ordinal': known[1]})
    return changed


def batches(events):
    current, size = [], 0
    for event in events:
        length = len(json.dumps(event, ensure_ascii=False).encode())
        if current and (size + length > BATCH_BYTES or len(current) >= BATCH_EVENTS):
            yield current
            current, size = [], 0
        current.append(event)
        size += length
    yield current


def push(client, cid, events, manifest, progress=None, complete=True):
    """Send what the server lacks. The log is the durable queue: on failure, retry.
    `complete` is False when `events` is only part of the log, so it can't be the log's total."""
    changed = to_upload(events, manifest)
    if not changed:
        return 0
    sent = 0
    total = len(events) if complete else None
    for batch in batches(changed):
        answer = client.request('POST', f'/sync/conversations/{cid}/events', {'events': batch, 'event_total': total}, timeout=UPLOAD_TIMEOUT)
        sent += len(batch)
        moved = answer.get('moved') or {}
        for event in batch:
            manifest[event['external_id']] = [sources.event_hash(event), moved.get(event['external_id'], event['ordinal'])]
        if progress:
            progress(sent, len(changed))
    return len(changed)


def agree_to_move(moving, previous, server, args):
    """Nothing about a server proves it is the same one, only that it answers with IDs any teammate can see.
    A restarted tunnel does need this move, so the person who consented to the old address decides."""
    say(f"This is the same project at a new address. {plural(len(moving), 'chat|chats')} shared from this computer to {clean(previous.get('server'))} would now sync to {clean(server)}:")
    for share in list(moving.values())[:15]:
        say(f"  {clean(share.get('title') or share.get('external_id'))[:70]}")
    if len(moving) > 15:
        say(f'  … and {len(moving) - 15} more')
    say('Their whole history would be sent there, and later turns too, including any you paused, because a pause is kept on the server.')
    say("Only say yes if you know this is your team's server, for example because its tunnel restarted. A message saying the server moved is not proof.")
    if args.move_shares:
        return True
    if not sys.stdin.isatty():
        raise ClientError(f"Still connected to {clean(previous.get('server'))}. Moving chats to a new address needs your confirmation: run `connect` in a terminal, or add --move-shares after reading the list above.")
    return ask('Connect here and sync these chats to the new address? [y/N] ').lower() in ('y', 'yes')


def cmd_connect(args):
    server = args.server.rstrip('/')
    token = os.getenv('CONTEXT_AGENT_TOKEN') or ask('Paste the credential from CoForge > Computers (input is hidden): ', getpass.getpass)
    client = Client(base_url=server, token=token, allow_insecure_http=args.allow_insecure_http)
    who = client.request('POST', '/agent/check')
    previous = load_config()
    old_shares = shares_file(previous.get('server') or '', previous.get('workspace_id') or '')
    new_shares = shares_file(server, who['workspace_id'])
    left = load_shares(old_shares) if previous.get('workspace_id') and old_shares != new_shares else {}
    # An address this person already agreed to, such as coming back to the old one, is not a new decision.
    same_person = previous.get('workspace_id') == who['workspace_id'] and previous.get('owner_id') in (None, who.get('owner_id'))
    going = {cid: share for cid, share in left.items() if share.get('owner_id') in (None, who.get('owner_id'))} if same_person else {}
    here = load_shares(new_shares)
    moving = {cid: share for cid, share in going.items() if cid not in here and server not in share.get('addresses', ())}
    if moving and not agree_to_move(moving, previous, server, args):
        say(f"Nothing changed. This computer stays connected to {clean(previous.get('server'))}.")
        return
    if going:
        move_shares(going, old_shares, previous.get('server'), new_shares, server, who['workspace_id'])
    config = {'server': server, 'token': token, 'workspace_id': who['workspace_id'], 'workspace_name': who.get('workspace_name'),
              'owner_id': who.get('owner_id'), 'owner_name': who.get('owner_name'), 'device_name': who.get('device_name') or socket.gethostname()}
    if args.allow_insecure_http:
        config['allow_insecure_http'] = True
    path = save_config(config)
    say(f"Connected as {clean(who.get('owner_name'))} to project \"{clean(who.get('workspace_name'))}\" at {clean(server)}.")
    if moving:
        say(f"{plural(len(moving), 'chat|chats')} will sync to {clean(server)} whenever `watch` runs.")
    elif left and previous['workspace_id'] != who['workspace_id']:
        say(f"You switched away from project \"{clean(previous.get('workspace_name'))}\" on {clean(previous.get('server'))}. "
            f"{plural(len(left), 'chat|chats')} shared to that project stay shared there, but they stop syncing until you connect to it again.")
    if previous.get('workspace_id') == who['workspace_id'] and previous.get('owner_id') not in (None, who.get('owner_id')):
        say(f"This computer was connected as {clean(previous.get('owner_name'))}. Chats they shared stop syncing here until they connect again.")
    say(f"This computer is \"{clean(config['device_name'])}\". Sync: {'yes' if who.get('can_capture') else 'no'} · Read history: {'yes' if who.get('can_read_history') else 'no'}.")
    say(f'Credential saved privately in {path}.')
    say('Next: ' + this_command('list'))


def copies_on_server():
    """What this project's server holds of this person's chats, or None if that can't be checked."""
    try:
        return {(row.get('provider'), row.get('external_id')): row.get('state') for row in connected_client().request('GET', '/sync/conversations', timeout=5)}
    except (ClientError, OSError):
        return None


def shared_to_other_projects():
    current, project = shares_path(), saved_project()
    # A file for this project at another address is not another project.
    return {(share.get('provider'), share.get('external_id')) for path in coforge_home().glob('shares-*.json') if path != current
            for share in load_shares(path).values() if isinstance(share, dict) and not (project and share.get('workspace_id') == project)}


def cmd_list(args):
    entries = chats()
    unread = sources.unread_compressed()
    if args.grep:
        entries = sources.match_sources(args.grep, entries)
    if args.provider:
        entries = [entry for entry in entries if entry['provider'] == args.provider]
    shared = {(share.get('provider'), share.get('external_id')) for share in load_shares().values()}
    stored = copies_on_server()
    elsewhere = shared_to_other_projects()
    if stored is not None:
        say(f"{plural(len(entries), 'chat|chats')} on this computer. Nothing here has been uploaded to this project unless marked below.\n")
    elif load_config().get('token'):
        say(f"{plural(len(entries), 'chat|chats')} on this computer. The server could not be checked, so a chat with no mark may still have a stored copy there.\n")
    else:
        say(f"{plural(len(entries), 'chat|chats')} on this computer. It is not connected to a project, and listing uploads nothing.\n")

    def marker(key):
        # The server has the last word: a share file can outlive a chat unshared or deleted while no `watch` ran.
        state = (stored or {}).get(key)
        if state == 'detached':
            return '~'
        if state == 'paused':
            return '='
        if key in (stored or {}):
            return '*' if key in shared else '+'
        if key in shared and stored is None:
            return '*'
        return '^' if key in elsewhere else ' '

    used = set()
    for entry in entries[:args.limit]:
        mark = marker((entry['provider'], entry['external_id']))
        used.add(mark)
        say(f'{mark} {describe(entry)}')
    if len(entries) > args.limit:
        say(f'\n… and {len(entries) - args.limit} more. Narrow with --grep or raise --limit.')
    if unread:
        say(f"\n{plural(unread, 'compressed Codex log|compressed Codex logs')} could not be read, because this computer has no zstd. Codex compresses a chat once it has been idle for about a week, so older chats may be missing above. Install zstd, for example with `brew install zstd`.")
    if used - {' '}:
        say()
    for mark, meaning in (('*', 'already shared'), ('=', 'shared, with updates paused'), ('~', 'unshared: its stored copy stays on the server until you run `delete`'),
                          ('+', 'shared to this project, but not syncing from this computer'), ('^', 'shared to another project from this computer, and still readable there')):
        if mark in used:
            say(f'{mark} {meaning}')


def read_chat(entry, past_limits):
    try:
        return sources.read_source({**entry, 'past_limits': past_limits})
    except sources.TooLarge as error:
        raise ClientError(f'{error} Or add --large to read it anyway, which can be slow and use several times its size in memory.') from None


def cmd_preview(args):
    entry = resolve(args.chat)
    entry = {**entry, 'detail': 'messages' if args.messages_only else 'full'}
    events = read_chat(entry, args.large)
    show_preview(entry, events)
    if args.all:
        for position, event in enumerate(events, 1):
            details = {key: value for key, value in event.items() if key != 'content'}
            say(f"--- {position} of {len(events)} · {event['kind']}{' · ' + clean(event['tool_name']) if event.get('tool_name') else ''}\n{event['content']}\n"
                f"Also sent with it: {json.dumps(details, ensure_ascii=False)}\n")
    else:
        say('These are counts and a few excerpts. To read every event a share would send, including tool output, add --all.')
    say('Nothing was uploaded.')


def cmd_share(args):
    client = connected_client()
    config = load_config()
    entry = resolve(args.chat)
    detail = 'messages' if args.messages_only else 'full'
    entry = {**entry, 'detail': detail}
    existing = next((row for row in client.request('GET', '/sync/conversations') if row.get('provider') == entry['provider'] and row.get('external_id') == entry['external_id']), None)
    # The limits guard a first read. Only a chat the project has no copy of gets one.
    events = read_chat(entry, args.large or existing is not None)
    title = args.title or entry['title']
    show_preview({**entry, 'title': title}, events)
    what = 'messages only' if detail == 'messages' else 'messages and tool activity'
    # At the same detail level the stored copy stays, so what becomes readable is more than this log holds.
    stored = client.request('GET', f"/sync/conversations/{existing['id']}/manifest")['events'] if existing and existing.get('detail') == detail else {}
    destination = f"to project \"{clean(config.get('workspace_name'))}\" on {client.base_url}"
    if stored:
        say(f"The project already holds {plural(len(stored), 'event|events')} of this chat. This sends {plural(len(to_upload(events, stored)), 'new or changed event|new or changed events')} ({what}) {destination}.")
    else:
        say(f"This copies {plural(len(events), 'event|events')} ({what}) {destination}.")
    say('Everyone in that project can read them. Hidden reasoning is never sent. Credential redaction is best effort,')
    say('so check the chat for anything sensitive first (`preview --all` prints every event). Your original chat is not changed.')
    say("If the project owner has set up an AI model, any member's request for a summary or an answer can send excerpts of this chat to that provider (OpenAI or Anthropic), including while it is paused.")
    if existing and existing.get('detail') != detail:
        say(f"This chat is already shared at another detail level. Continuing removes its {plural(existing.get('event_count') or 0, 'stored event|stored events')}, its summaries and")
        say('project questions that used it, then uploads what this computer can still read from its logs.')
    if existing and existing.get('state') == 'detached' and stored:
        say(f"This chat was unshared. Sharing it again makes all {plural(len(stored), 'stored event|stored events')} readable by the project again.")
    if existing and existing.get('state') == 'paused':
        say('This chat is paused. Sharing it again resumes updates from every computer that syncs it, including what was written during the pause.')
    missing = set(stored) - {event['external_id'] for event in events}
    if missing:
        say(f"{plural(len(missing), 'stored event is|stored events are')} no longer in this computer's logs, so the preview above does not show them. Teammates can still read them.")
        say('To remove them, run `delete` first, and then share again.')
    if not args.yes:
        if not sys.stdin.isatty():
            raise ClientError('Nothing shared: confirmation needs a terminal. Pass --yes after reviewing the preview.')
        if ask('Share this chat? [y/N] ').lower() not in ('y', 'yes'):
            say('Nothing shared.')
            return
    conversation = client.request('POST', '/sync/conversations', {
        'provider': entry['provider'], 'external_id': entry['external_id'], 'title': title[:160], 'project': entry.get('project') or None,
        'detail': detail, 'share_with_project': True, 'event_total': len(events)})
    cid = conversation['id']
    # Saved before uploading: a running watcher must follow the new detail level at once,
    # and it can finish this upload if it is interrupted.
    shares = load_shares()
    agreed = (shares.get(cid) or {}).get('addresses') or []
    shares[cid] = {'provider': entry['provider'], 'external_id': entry['external_id'], 'title': title, 'detail': detail,
                   'paths': entry['paths'], 'project': entry.get('project'), 'owner_id': config.get('owner_id'),
                   'workspace_id': saved_project(), 'addresses': sorted({*agreed, client.base_url})}
    save_shares(shares)
    manifest = client.request('GET', f'/sync/conversations/{cid}/manifest')['events']

    def progress(sent, total):
        say(f"  Uploaded {sent} of {plural(total, 'event|events')}")

    try:
        count = push(client, cid, events, manifest, progress)
    except ClientError:
        say('The upload did not finish. Run `watch`, or share again, to continue from where it stopped.')
        raise
    say(f"Shared \"{clean(title)}\". {plural(count, 'event|events')} uploaded.")
    say('Keep it updating with: ' + this_command('watch'))


def locate(share, entries=None):
    """Rediscover a chat's files: a Codex chat can continue in a new rollout file, and Codex compresses old ones."""
    known = share.get('paths') or []
    found = next((list(entry['paths']) for entry in (chats() if entries is None else entries)
                  if entry['provider'] == share['provider'] and entry['external_id'] == share['external_id']), [])
    # With no zstd a compressed rollout can't say which chat it is, but this chat already knew its old name.
    compressed = [path + '.zst' for path in known if path + '.zst' not in found and os.path.exists(path + '.zst')]
    if compressed:
        found = sorted(found + compressed, key=lambda path: Path(path).name)
    return found or known


def fingerprint(paths):
    stats = [Path(path).stat() for path in paths]
    return (len(stats), max(status.st_mtime for status in stats), sum(status.st_size for status in stats))


def stamp(path):
    status = Path(path).stat()
    return (status.st_size, status.st_mtime)


class Watcher:
    def __init__(self, client):
        self.client = client
        self.memo = {}
        self.last_rescan = 0
        self.offline = False
        self.disconnected = False
        self.shares_file = shares_path()
        self.credential, self.owner_id = credential()
        self.scan_at = None
        self.scan = []
        self.heard = False

    def beat(self, cid, memo, status='ok', total=None):
        answer = self.client.request('POST', f'/sync/conversations/{cid}/heartbeat', {'status': status, 'event_total': total})
        memo['beat_at'] = time.monotonic()
        self.heard = True
        return answer

    def forget(self, cid, title, reason):
        drop_share(cid, self.shares_file)
        self.memo.pop(cid, None)
        say(f'{clock()} {clean(title)}: {reason}. No longer syncing it from this computer.')

    def apply_state(self, cid, share, memo, state):
        previous = memo.get('state')
        memo['state'] = state
        if state == 'detached':
            self.forget(cid, share['title'], 'unshared in the project')
            return False
        if state == 'paused':
            if previous != 'paused':
                say(f"{clock()} {clean(share['title'])}: paused in the project. Not sending updates.")
            return False
        if previous == 'paused':
            say(f"{clock()} {clean(share['title'])}: resumed.")
            memo.pop('fingerprint', None)  # Catch up on what happened during the pause.
        return True

    def catalog(self, fresh):
        # One scan serves every chat that is due, or a whole pass is spent scanning once per chat.
        now = time.monotonic()
        if fresh or self.scan_at is None or now - self.scan_at >= RESCAN_SECONDS / 2:
            self.scan = chats()
            self.scan_at = now
        return self.scan

    def rediscover(self, cid, share, memo, fresh=False):
        paths = locate(share, self.catalog(fresh))
        memo['rescanned_at'] = time.monotonic()
        if paths != share.get('paths'):
            share['paths'] = paths
            shares = load_shares(self.shares_file)
            if cid in shares:
                shares[cid]['paths'] = paths
                save_shares(shares, self.shares_file)
        return paths

    def narrow(self, cid, share):
        share['detail'] = 'messages'
        shares = load_shares(self.shares_file)
        if cid in shares:
            shares[cid]['detail'] = 'messages'
            save_shares(shares, self.shares_file)

    def sync(self, cid, share):
        memo = self.memo.setdefault(cid, {})
        name = clean(share['title'])
        detail = share.get('detail') or 'full'
        if memo.get('detail', detail) != detail:
            # A `share` in another process changed the detail level, so the server started over.
            for key in ('manifest', 'fingerprint', 'failed_fingerprint', 'compressed_read'):
                memo.pop(key, None)
        memo['detail'] = detail
        # Never assume the clock is already large: on stock Python 3.9 it starts near 0 in each process.
        due = 'beat_at' not in memo or time.monotonic() - memo['beat_at'] >= HEARTBEAT_SECONDS
        if memo.get('state') == 'paused' and not due:
            return
        try:
            paths = share.get('paths') or []
            if 'rescanned_at' not in memo or time.monotonic() - memo['rescanned_at'] >= RESCAN_SECONDS or not paths:
                paths = self.rediscover(cid, share, memo)
            # Taken before reading: anything appended later triggers another pass.
            try:
                current = fingerprint(paths)
            except OSError:
                if memo.get('source_missing'):
                    raise
                # One rollout file can go while the chat lives on in its others, or in compressed form.
                paths = self.rediscover(cid, share, memo, fresh=True)
                current = fingerprint(paths)
            if memo.get('source_missing'):
                memo['source_missing'] = False
                say(f'{clock()} {name}: the chat log is readable again.')
                due = True
        except (OSError, ValueError):
            first = not memo.get('source_missing')
            if first:
                memo['source_missing'] = True
                say(f'{clock()} {name}: the chat log cannot be read. The project keeps what it already has.')
            if due or first:
                self.apply_state(cid, share, memo, self.beat(cid, memo, 'unavailable')['state'])
            return
        if due or 'state' not in memo:
            answer = self.beat(cid, memo, 'unavailable' if memo.get('read_failed') else 'ok')
            if not self.apply_state(cid, share, memo, answer['state']):
                return
            if 'manifest' in memo and answer.get('event_count') not in (None, len(memo['manifest'])):
                # The stored copy changed behind this watcher. The diff decides what, if anything, to send.
                del memo['manifest']
                memo.pop('fingerprint', None)
                memo.pop('compressed_read', None)
        if current == memo.get('fingerprint'):
            return
        # A failed read is retried when the file changes. If the system refused it, that can pass with no change to the file.
        if current == memo.get('failed_fingerprint') and (memo.get('retry_at') is None or time.monotonic() < memo['retry_at']):
            return
        wanted, finished = self.parts_to_read(name, paths, memo)
        if not wanted:  # All of it is compressed, already read or unreadable here, and none of that can hold anything new.
            memo['fingerprint'] = current
            memo.pop('failed_fingerprint', None)
            if memo.pop('read_failed', False):
                self.apply_state(cid, share, memo, self.beat(cid, memo)['state'])
            return
        partial = len(wanted) < len(paths)
        entry = {'provider': share['provider'], 'path': wanted[0], 'paths': wanted, 'detail': detail, 'partial': partial, 'past_limits': True}
        try:
            events = sources.read_source(entry)
        except sources.DamagedLog as error:
            # Only that file is lost, and it can't hold anything new. The next pass reads the others.
            memo.setdefault('damaged', {})[error.path] = stamp(error.path)
            say(f'{clock()} {name}: {error} What is already shared stays, and new turns keep syncing.')
            return
        except (OSError, ValueError, MemoryError) as error:
            memo.pop('fingerprint', None)
            memo['failed_fingerprint'] = current
            memo['retry_at'] = time.monotonic() + HEARTBEAT_SECONDS if isinstance(error, OSError) else None
            if not memo.get('read_failed'):
                memo['read_failed'] = True
                say(f'{clock()} {name}: {str(error) or "this computer ran out of memory reading the log."}')
            self.apply_state(cid, share, memo, self.beat(cid, memo, 'unavailable')['state'])
            return
        recovered = memo.pop('read_failed', False)
        if recovered:
            memo.pop('failed_fingerprint', None)
            say(f'{clock()} {name}: the chat log is readable again.')
        if 'manifest' not in memo:
            stored = self.client.request('GET', f'/sync/conversations/{cid}/manifest')
            if stored.get('detail') == 'messages' and detail != 'messages':
                # Narrowed from another computer, or by a `share` whose reply never arrived. The
                # server drops tool events at this level, so sending them would only repeat forever.
                self.narrow(cid, share)
                say(f'{clock()} {name}: shared as messages only in the project, so this computer now sends messages only.')
                return
            memo['manifest'] = stored['events']
        count = push(self.client, cid, events, memo['manifest'], complete=not partial)
        self.heard = True
        memo['fingerprint'] = current
        memo.setdefault('compressed_read', {}).update(finished)
        memo['beat_at'] = time.monotonic()
        if count:
            say(f"{clock()} {name}: sent {plural(count, 'new event|new events')}" + ('' if partial else f' ({len(events)} total)'))
        elif recovered:  # Nothing to upload, so nothing else tells the server it is fine again.
            self.apply_state(cid, share, memo, self.beat(cid, memo)['state'])

    def parts_to_read(self, name, paths, memo):
        """Which log files to read, and the compressed ones among them. A compressed rollout never changes
        and can be hundreds of megabytes, so one is read once per run, not on every new turn of a live chat."""
        compressed = [path for path in paths if sources.is_compressed(path)]
        if not compressed:
            return paths, {}
        if not sources.zstd_tool():
            if not memo.get('noted_compressed'):
                memo['noted_compressed'] = True
                say(f"{clock()} {name}: {plural(len(compressed), 'log file is|log files are')} compressed and this computer has no zstd to read it. What is already shared stays, and new turns keep syncing. Install zstd, for example with `brew install zstd`, to send anything that was not uploaded before it was compressed.")
            return [path for path in paths if path not in compressed], {}
        read, damaged = memo.get('compressed_read', {}), memo.get('damaged', {})
        finished = {path: stamp(path) for path in compressed if read.get(path) != stamp(path) and damaged.get(path) != stamp(path)}
        return [path for path in paths if path not in compressed or path in finished], finished

    def follow_connection(self):
        """`connect` can run during a watch. An old credential must not answer for another project's shares,
        nor for another person's on the same project, whose shares live in the same file."""
        path = shares_path()
        token, owner_id = credential()
        if (path, token, owner_id) == (self.shares_file, self.credential, self.owner_id):
            self.disconnected = False
            return True
        try:
            self.client = connected_client()
        except ClientError as error:  # The saved connection was removed. It may come back.
            if not self.disconnected:
                self.disconnected = True
                say(f'{clock()} {error}')
            return False
        self.disconnected = False
        self.shares_file = path
        self.credential, self.owner_id = token, owner_id
        self.memo.clear()
        self.offline = False
        config = load_config()
        say(f"{clock()} Now connected to project \"{clean(config.get('workspace_name'))}\" on {clean(config.get('server'))} as {clean(config.get('owner_name'))}. Syncing the chats they shared to it.")
        return True

    def handle_rejection(self, cid, share, name, error):
        memo = self.memo.get(cid, {})
        # Not this server's answer: a tunnel or proxy in front of it can say 401 during its own sign-in.
        foreign = error.status == 401 and error.detail == NO_DETAIL
        if error.status == 401 and not foreign:
            raise error
        if share_gone(error):
            self.forget(cid, name, 'unshared in the project' if error.status == 410 else 'removed from the project')
        elif error.status == 409:
            self.apply_state(cid, share, memo, 'paused')
        elif error.status == 403:
            say(f'{clock()} {name}: {error}')
            memo['beat_at'] = time.monotonic()
        elif error.status and error.status != 404 and error.status < 500 and not foreign:
            # This server answered, so saying it can't be reached would send someone looking in the wrong place.
            problem = str(error)
            if memo.get('problem') != problem:
                self.memo.setdefault(cid, memo)['problem'] = problem
                say(f"{clock()} {name}: the server refused this chat's update ({problem}). Will keep retrying; nothing is lost because your chat log is the queue.")
        elif not self.offline:
            self.offline = True
            say(f'{clock()} Cannot reach the server. Will keep retrying; nothing is lost because your chat log is the queue.')

    def pass_all(self):
        if not self.follow_connection():
            return
        for cid, share in list(load_shares(self.shares_file).items()):
            # This watcher's own credential, not whatever the config says by now: `connect` can run mid-pass.
            if share.get('owner_id') not in (None, self.owner_id):
                continue
            name = clean(share.get('title') or cid)
            try:
                try:
                    self.heard = False
                    self.sync(cid, share)
                    self.memo.get(cid, {}).pop('problem', None)
                    # A chat with nothing to send makes no request, so it says nothing about the server.
                    if self.offline and self.heard:
                        self.offline = False
                        say(f'{clock()} Reconnected to the server.')
                except ClientError as error:
                    self.handle_rejection(cid, share, name, error)
            except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as error:
                # One bad pass must not end the watch. The log is the queue, so the next pass retries.
                memo = self.memo.setdefault(cid, {})
                problem = f'{type(error).__name__}: {error}'
                if memo.get('problem') != problem:
                    memo['problem'] = problem
                    say(f'{clock()} {name}: could not sync on this pass ({problem}). Will retry.')


def clock():
    return time.strftime('%H:%M:%S')


def cmd_watch(args):
    client = connected_client()
    if not load_shares():
        say('This computer is not sharing any chats yet. Run: ' + this_command('share "<chat name>"'))
        if args.once:
            return
    config = load_config()
    watcher = Watcher(client)
    say(f"Syncing shared chats to \"{clean(config.get('workspace_name'))}\" every {args.interval:g}s. Press Ctrl+C to stop.")
    try:
        while True:
            watcher.pass_all()
            if args.once:
                return
            time.sleep(args.interval)
    except KeyboardInterrupt:
        say('\nStopped. Shared chats stay in the project; run watch again to resume.')


# What the website calls a state whose name differs here.
WEBSITE_WORDS = {'watching': 'syncing', 'detached': 'unshared'}


def cmd_status(_args):
    client = connected_client()
    config = load_config()
    local = load_shares()
    rows = client.request('GET', '/sync/conversations')
    say(f"{clean(config.get('owner_name'))} · \"{clean(config.get('device_name'))}\" · project \"{clean(config.get('workspace_name'))}\" · {client.base_url}")
    if not rows:
        say('No chats shared yet.')
    for row in rows:
        here = 'no longer syncing' if row['state'] == 'detached' else 'from this computer' if row['id'] in local else 'from another computer'
        say(f"  {clean(WEBSITE_WORDS.get(row['state'], row['state'])):<11} {plural(row['event_count'], 'event|events'):>13}  {clean(row['title'])[:60]}  {clean(row.get('external_id'))[:8]}  (last sync {clean(short_time(row.get('synced_at'))) or 'never'}, {here})")


def _pick_share(query, client=None):
    shares = {cid: share for cid, share in load_shares().items() if mine(share)}
    needle = query.strip().lower()

    def pick():
        # An exact name wins, or a chat whose whole name is part of another title could never be chosen.
        return [(cid, share) for cid, share in shares.items() if needle in (share['title'].lower(), share['external_id'].lower(), cid.lower())] or \
               [(cid, share) for cid, share in shares.items() if needle in share['title'].lower() or share['external_id'].lower().startswith(needle) or cid.startswith(needle)]

    matches = pick()
    if not matches and client:
        # `status` lists what this person shares from any computer, so its names have to work here too.
        shares = {row['id']: {'title': row['title'], 'external_id': str(row.get('external_id')), 'provider': row.get('provider')} for row in client.request('GET', '/sync/conversations') if row.get('state') != 'detached'}
        matches = pick()
    if not matches:
        # `list` shows a chat's current name, and a rename only reaches its share with the next `share`.
        renamed = {(entry['provider'], entry['external_id']) for entry in sources.match_sources(query, chats())}
        matches = [(cid, share) for cid, share in shares.items() if (share.get('provider'), share['external_id']) in renamed]
    if len(matches) != 1:
        for _, share in matches[:15]:
            say(f"  {clean(share['title'])[:60]}  ID: {clean(share['external_id'])}")
        raise ClientError(f'{len(matches)} shared chats match "{query}". Run `status`, then use a more specific name or the short ID it shows. If those match more than one, use a full ID.')
    return matches[0]


def cmd_state(args):
    client = connected_client()
    cid, share = _pick_share(args.chat, client)
    state = {'pause': 'paused', 'resume': 'watching', 'unshare': 'detached'}[args.command]
    try:
        client.request('POST', f'/sync/conversations/{cid}/state', {'state': state})
    except ClientError as error:
        if share_gone(error):
            drop_share(cid)
            raise ClientError(f"{clean(share['title'])}: no longer shared in this project, so this computer stopped syncing it. Share it again to bring it back.") from None
        raise
    if state == 'detached':
        drop_share(cid)
    say(f"{clean(share['title'])}: {'unshared from the project' if state == 'detached' else state}.")
    if state == 'detached':
        say('Teammates can no longer read it, but the stored copy stays on the server. To remove it for good, run `delete`. To bring it back, run `share`.')


def cmd_delete(args):
    client = connected_client()
    needle = args.chat.strip().lower()
    if not needle:
        raise ClientError('Say which chat to delete: part of its title, or its ID.')
    # From the server, not the local list: an unshared chat is no longer in that list.
    rows = client.request('GET', '/sync/conversations')
    matches = [row for row in rows if needle in (row['id'].lower(), str(row.get('external_id')).lower(), row['title'].lower())] or \
              [row for row in rows if needle in row['title'].lower() or row['id'].lower().startswith(needle) or str(row.get('external_id')).lower().startswith(needle)]
    if len(matches) != 1:
        for row in matches[:15]:
            say(f"  {clean(row['id'])}  {clean(row['state']):<11} {clean(row['title'])[:60]}")
        raise ClientError(f'{len(matches)} of your shared chats match "{args.chat}". Nothing was deleted. Use a more specific name or an ID.')
    row = matches[0]
    title = clean(row['title'])
    say(f"\n  {title}  ({plural(row.get('event_count') or 0, 'stored event|stored events')}, {clean(row['state'])})\n")
    say(f"This permanently removes the shared copy from project \"{clean(load_config().get('workspace_name'))}\", along with its summaries and any project questions")
    say('that used it. It cannot be undone, and it cannot un-read anything teammates have already seen. Your original chat is not changed.')
    if not args.yes:
        if not sys.stdin.isatty():
            raise ClientError('Nothing deleted: confirmation needs a terminal. Pass --yes after reading the warning above.')
        if ask('Permanently delete the shared copy? [y/N] ').lower() not in ('y', 'yes'):
            say('Nothing deleted.')
            return
    try:
        client.request('DELETE', f"/sync/conversations/{row['id']}")
    except ClientError as error:
        if share_gone(error):
            drop_share(row['id'])
        raise
    drop_share(row['id'])
    say(f'Deleted the shared copy of "{title}".')


def codex_command():
    # Codex can live inside the ChatGPT app without being on PATH.
    return 'codex' if shutil.which('codex') or not BUNDLED_CODEX.exists() else f'"{BUNDLED_CODEX}"'


def cmd_mcp_setup(_args):
    script = shlex.quote(str(HERE / 'context_mcp.py'))
    env = ''
    if os.getenv('COFORGE_HOME') or same_home():
        # MCP servers may be launched later, outside the shell that ran connect.
        env = ' --env ' + shlex.quote('COFORGE_HOME=' + str(coforge_home().resolve()))
    say('Run the line for your assistant once. It uses the credential saved by `connect`.\n')
    say('Claude Code:')
    # Without a scope Claude Code keeps it for the folder this is run in, and other projects get no tools.
    say(f'  claude mcp add coforge --scope user{env} -- python3 {script}\n')
    say('Codex:')
    say(f'  {codex_command()} mcp add coforge{env} -- python3 {script}\n')
    say('Then ask, for example: "Use CoForge to see what my teammate decided about authentication."')
    say('To use the project context skill, run the matching line from your project folder:')
    for assistant in ('claude', 'codex'):
        say('  ' + this_command(f'install-skill {assistant} --project .'))
    say('Open the project in your assistant and ask "Download project context."')


def cmd_install_skill(args):
    root = Path(args.project).expanduser().resolve()
    if not root.is_dir():
        raise ClientError('Choose an existing project directory with --project.')
    skill_name = 'coforge-project-context'
    source = HERE / 'skills' / skill_name / 'SKILL.md'
    if not source.is_file():
        raise ClientError('The project context skill is missing from this client. Download the client bundle again.')
    content = source.read_bytes()
    parent = root
    for folder in ('.agents' if args.assistant == 'codex' else '.claude', 'skills', skill_name):
        parent = parent / folder
        if parent.is_symlink():
            raise ClientError(f'The skill directory is a symbolic link: {parent}.')
        parent.mkdir(exist_ok=True)
    target = parent / 'SKILL.md'
    # A hard link publishes the complete file atomically without replacing a
    # different file, including when both assistants are being set up at once.
    with tempfile.NamedTemporaryFile(dir=parent) as staged:
        staged.write(content)
        staged.flush()
        try:
            os.link(staged.name, target)
        except FileExistsError:
            if not target.is_symlink() and target.is_file() and target.stat().st_size == len(content) and target.read_bytes() == content:
                say(f'Skill already installed: {target}')
                return
            raise ClientError(f'A different file already exists at {target}. Kept the existing file.') from None
    say(f'Installed {target}')


def in_connector_terms(error):
    # The shared client speaks to people publishing updates, who have update IDs and set variables.
    return {UNREACHABLE: 'Cannot reach the CoForge server. Check its address and that it is running, then try again.',
            BAD_ADDRESS: 'The server address must be a full http:// or https:// address, with no password, query or fragment.'}.get(str(error), error)


def main(argv=None):
    parser = argparse.ArgumentParser(prog='coforge', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    connect = commands.add_parser('connect', help='Link this computer to a project')
    connect.add_argument('--server', required=True, help='The CoForge address, e.g. https://coforge.example.com')
    connect.add_argument('--allow-insecure-http', action='store_true', help='Allow plain HTTP to a non-local address. Only on a private network you trust.')
    connect.add_argument('--move-shares', action='store_true', help='If this is the same project at a new address, sync its chats there without asking. Read the list it prints.')
    listing = commands.add_parser('list', help='Show chats on this computer')
    listing.add_argument('--grep', help='Filter by name or ID')
    listing.add_argument('--provider', choices=['codex', 'claude'])
    listing.add_argument('--limit', type=int, default=25)
    preview = commands.add_parser('preview', help='Show what a chat would share')
    preview.add_argument('chat', help='Chat name or ID')
    preview.add_argument('--messages-only', action='store_true', help=MESSAGES_ONLY_HELP)
    preview.add_argument('--all', action='store_true', help='Print everything a share would send: every event, including tool output and details such as the command and files')
    preview.add_argument('--large', action='store_true', help='Read a chat over 512 MB or 200,000 events anyway. Slow, and uses a lot of memory.')
    share = commands.add_parser('share', help='Upload one chat after you confirm')
    share.add_argument('chat', help='Chat name or ID')
    share.add_argument('--title', help='Title to show teammates')
    share.add_argument('--messages-only', action='store_true', help=MESSAGES_ONLY_HELP)
    share.add_argument('--large', action='store_true', help='Read a chat over 512 MB or 200,000 events anyway. Slow, and uses a lot of memory.')
    share.add_argument('--yes', action='store_true', help='Skip the confirmation prompt')
    watch = commands.add_parser('watch', help='Keep shared chats in sync')
    watch.add_argument('--interval', type=float, default=2.0)
    watch.add_argument('--once', action='store_true', help='Sync once and exit')
    commands.add_parser('status', help='Show everything you share in this project, and which computer each chat comes from')
    for name, text in (('pause', 'Stop sending updates for a chat'), ('resume', 'Send updates again'), ('unshare', 'Hide a chat from the project; its stored copy stays until deleted')):
        command = commands.add_parser(name, help=text)
        command.add_argument('chat', help='Part of the shared chat title, or its ID')
    delete = commands.add_parser('delete', help='Permanently remove the shared copy of a chat')
    delete.add_argument('chat', help='Part of the shared chat title, or its ID')
    delete.add_argument('--yes', action='store_true', help='Skip the confirmation prompt')
    commands.add_parser('mcp-setup', help='Print how to add the tools to your assistant')
    install = commands.add_parser('install-skill', help='Install the CoForge project context skill in one project')
    install.add_argument('assistant', choices=('codex', 'claude'))
    install.add_argument('--project', required=True, help='Existing project folder')
    args = parser.parse_args(argv)
    handlers = {'connect': cmd_connect, 'list': cmd_list, 'preview': cmd_preview, 'share': cmd_share, 'watch': cmd_watch, 'status': cmd_status,
                'pause': cmd_state, 'resume': cmd_state, 'unshare': cmd_state, 'delete': cmd_delete, 'mcp-setup': cmd_mcp_setup,
                'install-skill': cmd_install_skill}
    try:
        handlers[args.command](args)
        return 0
    except Cancelled:
        say('\nNothing changed.')
        return 1
    except (ClientError, OSError, ValueError) as error:
        print(f'CoForge: {printable(in_connector_terms(error))}', file=sys.stderr)
        return 1
    except (AttributeError, IndexError, KeyError, TypeError):
        # What a proxy in front of the server answers with: valid JSON of the wrong shape.
        print('CoForge: The server sent a reply this connector does not understand. Check the server address, and that this connector is up to date.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
