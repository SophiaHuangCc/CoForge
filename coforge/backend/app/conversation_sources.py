"""Local Codex/Claude adapters. Discovery never shares content with a project.

This module is standard-library only because the same file runs in two places:
the backend (local demo attachment, redaction of uploads) and each teammate's
connector (``clients/coforge.py``), where it reads that person's own logs.

A log becomes typed events:
  message      what a person typed, or what the assistant replied
  tool_call    a tool the assistant invoked, with its input
  tool_result  what that tool returned
  event        visible session markers (compaction, interruption, slash command)

Never captured: hidden reasoning, system/developer instructions, context the
client injects on the user's behalf, image bytes, attached file contents and the
internal steps of subagents. Local log formats are adapters, not official
provider APIs; formats and coverage can change.

Codex compresses a rollout to .jsonl.zst once it has been idle for about a week.
The standard library can't read that format before Python 3.14, so those files go
through a zstd program if this computer has one, and are refused plainly if not.
"""
from concurrent.futures import ThreadPoolExecutor
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path


def default_roots():
    home = Path.home()
    codex = Path(os.getenv('CODEX_HOME') or home / '.codex')
    claude = Path(os.getenv('CLAUDE_CONFIG_DIR') or home / '.claude')
    return {'codex': [codex / 'sessions', codex / 'archived_sessions'], 'claude': [claude / 'projects']}


ROOTS = default_roots()
MAX_BYTES = 512_000_000
MAX_EVENTS = 200_000
# Longer events keep their start and end; `truncated`/`full_chars` record the cut.
MAX_EVENT_CHARS = 200_000
_REDACTION_WINDOW = 1_000_000
_CACHE = {'at': 0, 'items': [], 'unread': 0}
COMPRESSED = '.jsonl.zst'
# Homebrew's folder is not on PATH when a watcher is started by anything but a login shell.
_ZSTD_PLACES = ('/opt/homebrew/bin/zstd', '/usr/local/bin/zstd', '/usr/bin/zstd')
_ROLLOUT_ID = re.compile(r'([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.jsonl\.zst$')
_MEMORY_HEADS = {}
_PLAIN_HEADS = {}
_HEAD_RULES = 2  # A remembered title is a first message, so a change to what counts as typed has to read it again.
COVERAGE = ('Messages, tool calls, tool results and session markers, which include what subagents and background tasks '
            'reported back. Hidden reasoning, system instructions, injected context, image bytes, attached files and '
            'the internal steps of subagents are not shared.')
MESSAGES_ONLY_COVERAGE = 'Visible user and assistant messages only. Tool activity was excluded when this was shared.'


class SourceError(ValueError):
    pass


class TooLarge(SourceError):
    pass


class DamagedLog(SourceError):
    def __init__(self, path):
        super().__init__(f'The compressed chat log {path.name} could not be read.')
        self.path = str(path)


NEEDS_ZSTD = ('Part of this chat is in a compressed log, which Codex makes once a chat has been idle for about a week, and this '
              'computer has no zstd program to read it. Nothing was uploaded, because the copy would be missing that history. '
              'Install zstd, for example with `brew install zstd`, and try again.')
TOO_LARGE = 'This local log exceeds 512 MB. Import a selected conversation export instead.'


def zstd_tool():
    return shutil.which('zstd') or next((place for place in _ZSTD_PLACES if os.access(place, os.X_OK)), None)


def is_compressed(path):
    return str(path).endswith(COMPRESSED)


# Every repeat is bounded and no pattern rescans text it has already failed on, so redact()
# stays linear on one huge event: the server runs it on what teammates upload. A repeat that
# ends a pattern only consumes, so its limit is the largest text redact() is ever given (see
# _REDACTION_WINDOW). A smaller limit would cut a long value and leave the rest of it visible.
# The largest reminder block in a survey of real logs was about 58,000 characters.
_REMINDER = re.compile(r'<system-reminder>(?:(?!<system-reminder>).){0,120000}?</system-reminder>', re.S)
_MARK = r'\[REDACTED[^\]\n]{0,40}\]'
# A name that means a secret whatever its value is. $PWD and OLDPWD are where a shell is, not a password.
_EXPLICIT_NAME = (r'(?:token|secret|password(?:[_-]?confirm(?:ation)?)?|passwd|passphrase|(?P<pwd>(?<!\$)(?<!old)pwd)|(?:signup|sign[_-]up|invite)[_-]?code'
                  r'|(?:api|access|private|secret|encryption|signing|master|account|auth|client'
                  r'|openai|anthropic|stripe|github|gitlab|slack|twilio|sendgrid|mailgun|aws|gcp|azure|google|cloudflare)[_ -]?key'
                  r'|(?:session|auth)[_-]?cookie'
                  r'|(?-i:[_-]PASS)|(?:db|user|admin|root|ftp|smtp|mail|redis|mysql|postgres|pg)[_-]pass)')
_NAME_END = r'(?:[_-]?[0-9]{1,3})?(?![A-Za-z0-9_-])'
_SECRET_NAME = _EXPLICIT_NAME + _NAME_END
_EXPLICIT_INSIDE = re.compile(_SECRET_NAME, re.I)
# Environment variables that may or may not hold a secret: STRIPE_KEY but also STORAGE_KEY, so only a
# credential-shaped value counts (see _fits_its_name). A setting word anywhere in the name rules it out.
_SETTING_WORD = (r'(?:COUNT|LEN|LIMIT|MAX|MIN|SIZE|NAME|FILE|PATH|URL|URI|TTL|EXPIR|TYPE|ID(?![A-Z])|HEADER|FIELD|ENDPOINT|BUDGET|USAGE|HASH'
                 r'|INTERVAL|LIFETIME|ALGORITHM|TIMEOUT|ISSUER|ENCODING|BACKEND|REGION|POLICY|ROTATION|BUCKET)')
_WEAK_NAME = r'(?P<weak>(?-i:_KEY|(?:PASSWORD|SECRET|TOKEN)_(?!(?:[A-Z0-9]{1,32}_){0,4}' + _SETTING_WORD + r')[A-Z0-9_]{1,32}))'
_TYPE_NAME = r'(?:str|string|int|float|bool|boolean|bytes|number|object|dict|list|none|null|nil|true|false|undefined|any|unknown)'
# A type looks like a known name, or starts with an uppercase letter or &: Final[str], String?, &'static str.
_ANNOTATION = (r'(?:optional\[[^\]\n]{0,64}\]{1,4}|' + _TYPE_NAME + r'(?:\[\])?\??'
               r'|(?-i:[A-Z])[\w.]{0,64}(?:[\[<][^=\n]{0,64}?[\]>])?\??|&[^=\n]{0,64}?)'
               r'(?:[ \t]{0,4}\|[ \t]{0,4}' + _TYPE_NAME + r'){0,4}')
_BARE = r"""[^\s"'`,;)}\\]{0,1000000}"""
_BARE_ESCAPE = r"""(?:\\(?!["'`nrt\\\s]|$))"""
# Stays on one line. A quoted value runs through its matching closing quote, and the quote
# can be backslash-escaped because tool calls are stored as raw JSON strings.
# The = after a type needs a value behind it, or a base64 token that ends in = would pass for a type.
# A colon that opens a shell default isn't an assignment: ${TOKEN:-x} and ${API_KEY:?must be set}.
_ASSIGNMENT_HEAD = (
    r'(?P<head>(?<!/)(?:' + _EXPLICIT_NAME + '|' + _WEAK_NAME + ')' + _NAME_END + r"""(?:\\{0,8}["'`])?\]?\??\*{0,2}"""
    r'(?:[ \t]{0,64}:[ \t]{0,8}' + _ANNOTATION + r'(?:[ \t]{1,8}=[ \t]{0,8}|=)(?=[^=\s,;)}\]])'
    r'|[ \t]{0,64}(?:=>|:=|\?=|(?P<code>[=!]={1,2}|<-)|=|:(?!:|[-?+=][^}\n]{0,80}\})))'
    r"""\*{0,2}[ \t]{0,64}(?:(?:bearer|basic)[ \t]{1,8}(?=\S))?(?:[bfru]{1,2}(?=\\{0,8}["']))?)""")
# A quote followed by a separator closes a string, so it opens no value: print("Token:", token) and grep "password:" file.
_NOT_CLOSING = r"""(?![\s,;)+.\]}]|\\[nrt])"""
# The first branch is password = \"\"\"x\"\"\" and PASSWORD=''x''. Its lookahead leaves an empty string alone: password == "", f(token='', x='') and {"password":"",...}.
_ASSIGNMENT = re.compile(
    _ASSIGNMENT_HEAD +
    r"""(?:(?P<quotes>"{3}|'{3}|"{2}|'{2})(?=[^\s"',;)}\]&|:])(?P<repeated>[^\n]{1,4096}?)(?P=quotes)"""
    r"""|(?P<quote>\\{0,8}["'`])""" + _NOT_CLOSING + r"""(?P<quoted>[^\n]{0,4096}?)(?<!\\)(?P=quote)"""
    r"""|(?P<open>\\{0,8}["'`])""" + _NOT_CLOSING + r"""(?P<unclosed>[^\n]{1,1000000})"""
    r'|(?P<bare>(?:' + _MARK + r'|<[^<>\n]{0,80}>|\$?\{\{?[^{}\n]{0,80}\}\}?)?'
    + _BARE_ESCAPE + '?' + _BARE + '(?:' + _BARE_ESCAPE + _BARE + r'){0,1000000}))', re.I)
# Placeholders, quoted or not. {...} counts only if it reads as a name or an expression, which {s3cret!} doesn't.
_NOT_SECRET = re.compile(_MARK + r'|[&*]?' + _TYPE_NAME + r'(?:\[\])?\??|optional(?:\[.{0,200})?|<[^<>]{0,200}>|\.{3,64}|…|\*{3,64}|x{3,64}'
                         r'|\$\{?[a-z_][a-z0-9_]{0,64}\}?|%[a-z]|%\([a-z0-9_]{1,64}\)[a-z]|\$\{.{0,200}\}'
                         r"""|\{\{?[\w \t.,:'"\\()\[\]+*/|?&=<>-]{0,200}\}?\}|[\[{]"""
                         r'|\$(?:[0-9]{1,4}|[@*])|\$\(.{0,200}|`.{0,200}`', re.I)
# Unquoted code: SQL binds, a variable named after what it holds (confirmPassword, OPENAI_API_KEY), and lowerCamelCase.
# A digit reads as a literal, so myPassword9 is still a secret.
_CODE_VALUE = re.compile(r'[a-z_]{1,64}(?:\.[a-z_][a-z0-9_]{0,64}){1,16}(?:\[.{0,200})?|[a-z_][a-z0-9_]{0,64}\[[a-z0-9_]{0,64}\]?'
                         r'|return|raise|pass|continue|break|await|yield|new|not|lambda|' + _EXPLICIT_NAME + r'(?![A-Za-z0-9_-])' +
                         r'|[:@][a-z_][a-z0-9_]{0,64}'
                         r'|[a-z_]{0,64}(?:token|secret|passwd|password|passphrase|pwd|(?-i:_KEY|_key|Key))[a-z_]{0,64}'
                         r'|(?-i:[a-z]{1,32}(?:[A-Z][a-z]{1,32}){1,8})', re.I)


def _is_secret(value, quoted):
    trimmed = value.rstrip('.:!?]>|')
    if not trimmed or not value.strip() or _NOT_SECRET.fullmatch(value) or _NOT_SECRET.fullmatch(trimmed):
        return False
    # Inside quotes these characters prove nothing: a password can contain a parenthesis.
    return quoted or not ('(' in value or _CODE_VALUE.fullmatch(trimmed))


def _looks_like_path(value):
    return value[:1] in ('/', '~', '.') or '://' in value or ('/' in value and '.' in value.rsplit('/', 1)[1])


def _credential_shaped(value):
    if _looks_like_path(value) or value.isdigit():
        return False
    return len(value) >= 20 or (any(map(str.isalpha, value)) and any(map(str.isdigit, value)))


def _fits_its_name(match, value):
    if match.group('pwd') and value[:1] in ('/', '~', '.'):
        return False  # pwd: /Users/me is a folder.
    weak = match.group('weak')
    # SECRET_ACCESS_KEY starts like a weak name and ends in an explicit one.
    return not weak or _EXPLICIT_INSIDE.search(weak, 1) is not None or _credential_shaped(value)


def _redact_assignment(match):
    closing = match.group('quotes') or match.group('quote') or ''
    opening = closing or match.group('open') or ''
    value = match.group('repeated') or match.group('quoted') if closing else match.group('unclosed') if opening else match.group('bare')
    quoted = bool(opening) and not opening.endswith('`')
    if not quoted and match.group('code'):
        return match.group(0)  # password != confirm compares two variables, and token <- ch is a statement.
    if opening.endswith('`') and ' ' in value and match.group('head').rstrip().endswith('='):
        return match.group(0)  # TOKEN=`cat token.txt` runs a command.
    if not _is_secret(value, quoted) or not _fits_its_name(match, value):
        return match.group(0)
    return match.group('head') + opening + '[REDACTED]' + closing


def _redact_bearer(match):
    # "Bearer authentication." is prose; a credential is not one short plain word.
    value = match.group(2).rstrip('.')
    return match.group(0) if value.isalpha() and len(value) < 32 else match.group(1) + '[REDACTED]'


# A flag and its value separated by a space. "Pass --token flag" and "--password is required" are prose,
# and placeholders such as --token $TOKEN or --token TOKEN stay, as they do for an assignment.
# A value takes a whole redaction mark first, so --api-key sk-... can't come out as [REDACTED] API KEY].
_FLAG_VALUE = r"""(?:(?P<quote>\\{0,8}["'])(?P<quoted>[^\n]{1,4096}?)(?<!\\)(?P=quote)|(?P<bare>(?:""" + _MARK + r"""|[^\s"'`\\-])[^\s"'`\\]{0,1000000}))"""
_SECRET_FLAG = re.compile(r'(?P<flag>(?<![\w-])-{1,2}(?!no-)(?:[a-z0-9]{1,32}-){0,4}(?:password|passwd|passphrase|token|secret|(?:api|access|private|secret|auth|client)-?key)[ \t]{1,8})' + _FLAG_VALUE, re.I)
_FLAG_PROSE = frozenset("""flag flags option options argument arguments arg args parameter parameters param params value values and or to is in for with from on at the
    a an as if not must when will can should was are but then file env variable only set required here this that it by of which does has so also instead works takes accepts""".split())
_METAVAR = re.compile(r'[A-Z][A-Z_-]{0,31}')  # --token TEXT and [--auth-token AUTH_TOKEN] in help output.


def _redact_flag(match):
    quote = match.group('quote') or ''
    value = match.group('quoted') if quote else match.group('bare')
    # --with-token < file, --private-key ~/.ssh/id_rsa and --secret id=x,src=y say where a secret is, not what it is.
    if value.startswith(('<', 'id=', 'src=')) or _looks_like_path(value) or not _is_secret(value, bool(quote)):
        return match.group(0)
    word = value.strip('[]<>.,:;!?)')
    if not quote and (word.lower() in _FLAG_PROSE or _METAVAR.fullmatch(word)):
        return match.group(0)
    return match.group('flag') + quote + '[REDACTED]' + quote


# The rest of a command's line, where a backslash at the end of a line continues it: a command keeps its real
# line breaks in meta, while a tool call's JSON holds them as \n. Taking the whole line at once keeps this linear
# on a line full of command names, and a password is found however long the command is.
_REST_OF_COMMAND = r'[^\n]{0,1000000}(?:(?<=\\)\n[^\n]{0,1000000}){0,1000000}'
_AFTER_SPACE = r'(?:(?<=\s)|(?<=\\[nt]))'  # In that JSON, what follows a line break comes right after \n.


def _in_command(command, option, replacement):
    """A rule for `option`, which means a password only on the rest of the line after `command`."""
    option = re.compile(_AFTER_SPACE + option)
    return re.compile(command + _REST_OF_COMMAND), lambda match: option.sub(replacement, match.group(0))


# After these commands -p is a password only until the command ends: sshpass -f x ssh -p 22, docker login r && docker run -p 80:80.
_LOGIN_COMMAND = r'\b(?:sshpass|(?:docker|podman|nerdctl|skopeo)[ \t]{1,8}login|helm[ \t]{1,8}registry[ \t]{1,8}login)\b'
_LOGIN_LINE = re.compile(_LOGIN_COMMAND + _REST_OF_COMMAND)
_LOGIN_STEP = re.compile('(?P<command>' + _LOGIN_COMMAND + r')|(?P<stop>&&|[|;]|(?<!\\)\\n|\b(?:ssh|scp)\b)|' + _AFTER_SPACE + r'(?P<flag>-p[ \t]{0,8})' + _FLAG_VALUE)


def _redact_login_line(line):
    in_login = False

    def step(match):
        nonlocal in_login
        if match.group('command') or match.group('stop'):
            in_login = bool(match.group('command'))
            return match.group(0)
        return _redact_flag(match) if in_login else match.group(0)

    return _LOGIN_STEP.sub(step, line.group(0))


# user:password as the value of a flag: -u me:x, -sSu me:x, -uuser:x, --user="me:two words", -a me:x.
_USER_PASSWORD = (r"""(?P<flag>%s)(?P<quote>\\{0,8}["'])?(?P<user>[^\s:"'\\]{0,256}:)"""
                  r"""(?(quote)(?:(?P<quoted>(?!(?P=quote))[^\n]{1,4096}?)(?<!\\)(?P=quote)|(?P<unclosed>[^\n]{1,1000000}))"""
                  r"""|(?P<bare>\$\([^)\n]{0,200}\)|(?:""" + _MARK + r"""|[^\s"'\\])[^\s"'\\]{0,1000000}))""")


def _redact_user_password(match):
    quote = match.group('quote') or ''
    closed = match.group('quoted')
    # What follows user: is never code, so only a placeholder stays: curl -u $USER:$PASS.
    if not _is_secret(closed or match.group('unclosed') or match.group('bare'), True):
        return match.group(0)
    return match.group('flag') + quote + match.group('user') + '[REDACTED]' + (quote if closed else '')


def _redact_quoted(match):
    # A literal with no name to judge it by, so only a placeholder stays.
    if not _is_secret(match.group('quoted'), True):
        return match.group(0)
    return match.group('head') + match.group('quote') + '[REDACTED]' + match.group('quote')


_QUOTED_LITERAL = r"""(?P<quote>\\{0,8}["'])(?P<quoted>(?!(?P=quote))[^\n]{1,4096}?)(?<!\\)(?P=quote)"""
_SQL_IDENTIFIED_BY = r'\bIDENTIFIED(?:[ \t]{1,8}WITH[ \t]{1,8}\S{1,64})?[ \t]{1,8}BY[ \t]{1,8}'
# PASSWORD 'x' follows any role option: CREATE ROLE a WITH LOGIN ENCRYPTED PASSWORD 'x'. Double quotes there name something.
_SQL_PASSWORD = re.compile('(?P<head>' + _SQL_IDENTIFIED_BY + r'|\bSET[ \t]{1,8}PASSWORD\b[^=\n]{0,128}=[ \t]{0,8}|\bPASSWORD[ \t]{0,8}\([ \t]{0,8}'
                           r"""|\bPASSWORD[ \t]{1,8}(?=\\{0,8}'))""" + _QUOTED_LITERAL, re.I)
_SQL_BARE_PASSWORD = re.compile('(?P<head>' + _SQL_IDENTIFIED_BY + r')(?!password\b)(?P<value>' + _MARK + r"""|[^\s"'`\\;,)]{1,4096})""", re.I)


def _redact_sql_bare_password(match):
    value = match.group('value')
    # A value here is a literal or a bind, never a variable. "identified by the team" is prose; SQL in capitals,
    # or a value with a letter and a digit, isn't.
    if not _is_secret(value, True) or value[:1] in (':', '@') or not (match.group('head').startswith('IDENTIFIED') or _credential_shaped(value)):
        return match.group(0)
    return match.group('head') + '[REDACTED]'


# define('DB_PASSWORD', 'x') and .header("X-Api-Key", "x"). A call of exactly two strings, so a list of field names stays.
_ARGUMENT_PAIR = re.compile(r"""(?P<head>(?<=\w)\([ \t]{0,8}\\{0,8}["'][\w.-]{0,64}?(?:""" + _SECRET_NAME + r"""|authorization)\\{0,8}["'][ \t]{0,8},[ \t]{0,8})"""
                            r"""(?P<quote>\\{0,8}["'])(?P<quoted>(?!-)[^"'\n]{1,4096})(?P=quote)(?=[ \t]{0,8}\))""", re.I)
# .netrc, on one line or several.
_LINE_GAP = r'(?:\s|\\[nrt]){1,8}'
_NETRC = re.compile(r'(?P<head>\bmachine' + _LINE_GAP + r'\S{1,256}?' + _LINE_GAP + r'login' + _LINE_GAP + r'\S{1,256}?' + _LINE_GAP + r'password' + _LINE_GAP + ')'
                    r"""(?P<value>""" + _MARK + r"""|[^\s"']{1,4096}?)(?=\s|\\[nrt"]|["']|$)""")
# .pgpass: host:port:database:user:password, the whole of a line or a quoted string. A colon in a password is escaped.
_PGPASS = re.compile(r"""(?P<head>(?:^[ \t]{0,64}|(?<=\\n)|(?<=["']))[^\s:"']{1,256}:(?:[0-9]{1,5}|\*):[^\s:]{1,256}:[^\s:]{1,256}:)"""
                     r"""(?P<value>(?:[^\s:"']|(?<=\\):){1,4096}?)(?=[ \t\r]{0,64}$|\\[nr]|\\{0,8}["'])""", re.M)
# Base64 in a config file: a kubeconfig's client key, a Kubernetes secret, npm's user:password.
_ENCODED_KEY = re.compile(r"""(?P<head>(?:\bclient-key-data|\btls\.key|\.dockerconfigjson|(?<![.\w])_auth)\\{0,8}["']?[ \t]{0,8}[:=][ \t]{0,8}\\{0,8}["']?)"""
                          r"""(?!DATA\+OMITTED|REDACTED\b)(?P<value>[A-Za-z0-9+/=]{8,1000000})(?![\w.-])""")


def _redact_config_value(match):
    value = match.group('value')
    # What these formats hold is never code, so only a placeholder stays. A number or a path is something else.
    if not _is_secret(value, True) or value.isdigit() or _looks_like_path(value):
        return match.group(0)
    return match.group('head') + '[REDACTED]'


_SECRETS = [
    (re.compile(r'-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY(?: BLOCK)?-----(?:(?:(?!-----BEGIN ).){0,16384}?-----END [A-Z0-9 ]{0,40}PRIVATE KEY(?: BLOCK)?-----'
                r'|(?:(?:\s|\\[nr]){1,8}[A-Za-z0-9+/=]{16,4096}){0,512})', re.S), '[REDACTED PRIVATE KEY]'),
    # Base64 of "-----BEGIN", and base64 is usually wrapped onto more lines.
    (re.compile(r'\bLS0tLS1CRUdJTi[A-Za-z0-9+/=]{0,1000000}(?:(?:\s|\\[nr]){1,8}[A-Za-z0-9+/=]{16,4096}){0,512}'), '[REDACTED PEM]'),
    (re.compile(r'\b(?:cf_agent_|sc_agent_|cf_session_|cf_pair_)[A-Za-z0-9_-]{20,1000000}'), '[REDACTED CREDENTIAL]'),
    # An unused invitation joins a project with no further check, whichever project's readers see the link.
    (re.compile(r'(?i)([?&]invite=)[A-Za-z0-9_-]{8,1000000}'), r'\1[REDACTED]'),
    (re.compile(r'\bsk-(?![a-z]{1,16}(?:-[a-z]{1,16}){1,6}(?!-?[A-Za-z0-9_]))(?:ant-|proj-)?[A-Za-z0-9_-]{12,1000000}'), '[REDACTED API KEY]'),
    (re.compile(r'\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9_]{8,1000000}'), '[REDACTED API KEY]'),
    (re.compile(r'\b(?:gh[pousr]_[A-Za-z0-9]{20,1000000}|github_pat_[A-Za-z0-9_]{20,1000000})'), '[REDACTED TOKEN]'),
    (re.compile(r'\bhf_[A-Za-z0-9]{20,1000000}'), '[REDACTED TOKEN]'),
    (re.compile(r'\bxox[abprs]-[A-Za-z0-9-]{10,1000000}'), '[REDACTED TOKEN]'),
    (re.compile(r'\bnpm_[A-Za-z0-9]{20,1000000}'), '[REDACTED TOKEN]'),
    (re.compile(r'\bgsk_[A-Za-z0-9]{20,1000000}'), '[REDACTED API KEY]'),
    (re.compile(r'\bSG\.[A-Za-z0-9_-]{16,1000000}\.[A-Za-z0-9_-]{16,1000000}'), '[REDACTED API KEY]'),
    (re.compile(r'\bwhsec_[A-Za-z0-9+/=]{16,1000000}'), '[REDACTED API KEY]'),
    (re.compile(r'https://(?:hooks\.slack\.com/services|discord(?:app)?\.com/api/webhooks)/[A-Za-z0-9/_-]{8,1000000}'), '[REDACTED WEBHOOK]'),
    (re.compile(r'\bglpat-[A-Za-z0-9_-]{16,1000000}'), '[REDACTED TOKEN]'),
    (re.compile(r'\bya29\.[A-Za-z0-9._-]{16,1000000}'), '[REDACTED TOKEN]'),
    (re.compile(r'\b(?:AKIA|ASIA)[0-9A-Z]{16}\b'), '[REDACTED KEY]'),
    (re.compile(r'\bAIza[0-9A-Za-z_-]{30,1000000}'), '[REDACTED KEY]'),
    (re.compile(r'\b(?:pypi-AgE[A-Za-z0-9_-]{16,1000000}|dckr_pat_[A-Za-z0-9_-]{16,1000000}|dop_v1_[a-f0-9]{32,1000000}|shp(?:at|ca|pa|ss)_[a-fA-F0-9]{16,1000000}'
                r'|sbp_[a-f0-9]{16,1000000}|xai-[A-Za-z0-9]{20,1000000}|pplx-[A-Za-z0-9]{20,1000000}|r8_[A-Za-z0-9]{20,1000000}|lin_api_[A-Za-z0-9]{16,1000000}'
                r'|sntrys_[A-Za-z0-9_+/=.-]{16,1000000}|tvly-[A-Za-z0-9-]{16,1000000}|figd_[A-Za-z0-9_-]{16,1000000}|AGE-SECRET-KEY-1[A-Z0-9]{16,1000000})'), '[REDACTED TOKEN]'),
    (re.compile(r"""(?i)([?&](?:sig|signature|x-amz-signature|x-amz-security-token|x-goog-signature)=)[^\s&"'`<>]{8,1000000}"""), r'\1[REDACTED]'),
    (re.compile(r'(?i)(<(password|passphrase|secret|token|api_?key)>)[^<\n]{1,4096}(</\2>)'), r'\1[REDACTED]\3'),
    (re.compile(r'''(?i)("name"\s{0,8}:\s{0,8}"[^"\n]{0,64}(?:key|token|secret|password)"\s{0,8},\s{0,8}"value"\s{0,8}:\s{0,8}")[^"\n]{1,4096}"'''), r'\1[REDACTED]"'),
    _in_command(r'\b(?:mysql[a-z]{0,16}|mariadb[a-z-]{0,16})\b', r'(?P<flag>-p)' + _FLAG_VALUE, _redact_flag),
    # The first segment stops at the next "-eyJ", or eyJ-eyJ-... would rescan from every start.
    (re.compile(r'\beyJ(?:[A-Za-z0-9_]|-(?!eyJ)){10,16384}\.[A-Za-z0-9_-]{10,16384}\.[A-Za-z0-9_-]{5,1000000}'), '[REDACTED TOKEN]'),
    (re.compile(r'(?i)\b(bearer[ \t]{1,8})([A-Za-z0-9._~+/=-]{6,1000000})'), _redact_bearer),
    (re.compile(r"""(?i)(\bauthorization\\{0,8}["'`]?\]?[ \t]{0,8}[:=][ \t]{0,8}\\{0,8}["'`]?(?:basic|token)[ \t]{1,8})(?:token=\\{0,8}["'])?[A-Za-z0-9+/=._-]{4,1000000}"""), r'\1[REDACTED]'),
    # No scheme word, so length is what tells a credential from prose.
    (re.compile(r"""(?i)(\bauthorization\\{0,8}["'`]?[ \t]{0,8}:[ \t]{0,8}\\{0,8}["'`]?)[A-Za-z0-9+/=._~-]{16,1000000}"""), r'\1[REDACTED]'),
    (re.compile(r"""(?i)(\b(?:set-)?cookie\\{0,8}["'`]?[ \t]{0,8}:[ \t]{0,8}\\{0,8}["'`]?)[^\s"'`\\][^\n"'`\\]{7,4096}"""), r'\1[REDACTED]'),
    # Docker's config.json: base64 of user:password. "auth": "required" is a setting.
    (re.compile(r"""(\\{0,8}"auth\\{0,8}"[ \t]{0,8}:[ \t]{0,8}\\{0,8}")(?![a-z]{1,4096}\\{0,8}")[A-Za-z0-9+/]{8,1000000}={0,2}(?=\\{0,8}")"""), r'\1[REDACTED]'),
    (_ENCODED_KEY, _redact_config_value),
    (_NETRC, _redact_config_value),
    (_PGPASS, _redact_config_value),
    (_SECRET_FLAG, _redact_flag),
    (_LOGIN_LINE, _redact_login_line),
    _in_command(r'\bredis-cli\b', r'(?P<flag>-a[ \t]{1,8})' + _FLAG_VALUE, _redact_flag),
    _in_command(r'\bcurl\b', _USER_PASSWORD % r'-[a-zA-Z]{0,16}u[ \t]{0,8}=?|--user(?:[ \t]{1,8}|=)', _redact_user_password),
    _in_command(r'\bhttps?(?=[ \t])', _USER_PASSWORD % r'-a[ \t]{0,8}=?|--auth(?:[ \t]{1,8}|=)', _redact_user_password),
    (_SQL_PASSWORD, _redact_quoted),
    (_SQL_BARE_PASSWORD, _redact_sql_bare_password),
    (_ARGUMENT_PAIR, _redact_quoted),
    (_ASSIGNMENT, _redact_assignment),
    # After assignments: a value they cut short can be what lets this pattern match.
    (re.compile(r'(?i)(?<=[a-z0-9+.-])(://[^\s:/@]{0,256}:)[^\s/]{1,4096}(@)'), r'\1[REDACTED]\2'),
]


def _drop_reminders(text):
    # Removing one block can join the text around it into another.
    for _ in range(8):
        text, removed = _REMINDER.subn('', text)
        if not removed:
            return text
    return text.replace('<system-reminder>', '[system-reminder]')


def redact(text):
    """Best-effort removal of common credentials. Idempotent, so hashes stay stable."""
    # Repeated until nothing changes: one replacement can expose what an earlier pattern now matches,
    # and shortening a long value can bring a reminder block under its size limit.
    for _ in range(4):
        before = text
        text = _drop_reminders(text)
        for pattern, replacement in _SECRETS:
            text = pattern.sub(replacement, text)
        if text == before:
            break
    return text


def visible_text(content):
    if isinstance(content, str):
        return redact(content)
    if not isinstance(content, list):
        return ''
    return redact('\n'.join(block.get('text', '') for block in content
                 if isinstance(block, dict) and block.get('type') in ('text', 'input_text', 'output_text') and isinstance(block.get('text'), str)))


def event_hash(event):
    """Stable fingerprint. Connector and server must agree, so both call this."""
    role, content = event.get('role') or '', event.get('content') or ''
    kind = event.get('kind') or 'message'
    if kind == 'message':
        return hashlib.sha256((role + '\0' + content).encode()).hexdigest()
    parts = [kind, role, content, event.get('tool_name') or '', event.get('call_id') or '']
    return hashlib.sha256('\0'.join(parts).encode()).hexdigest()


def _valid_text(text):
    # Logs can hold half an emoji from cut-off output; those cannot be stored or hashed.
    return text.encode('utf-8', 'replace').decode('utf-8')


def _clean_tool_name(name):
    name = redact(_valid_text(name))
    # The server redacts and hashes this again and accepts 200 characters. A cut can split a mark, and
    # redacting puts the mark back, so the cut leaves room for that.
    return redact(name[:180]) if len(name) > 200 else name


def _event(external_id, kind, role, text, timestamp='', tool_name=None, call_id=None, meta=None):
    text = _valid_text(text)
    full_chars = len(text)
    if full_chars > _REDACTION_WINDOW:
        # Bound regex work on enormous tool output; the cut part is never stored.
        text = text[:_REDACTION_WINDOW * 3 // 4] + '\n' + text[-_REDACTION_WINDOW // 4:]
    text = redact(text)
    truncated = full_chars > _REDACTION_WINDOW
    if len(text) > MAX_EVENT_CHARS:
        full_chars = max(full_chars, len(text))  # Redaction can lengthen text past its original length.
        omitted = full_chars - MAX_EVENT_CHARS
        text = text[:MAX_EVENT_CHARS * 3 // 4] + f'\n\n[… {omitted:,} characters not synced …]\n\n' + text[-MAX_EVENT_CHARS // 4:]
        # The cut can split a redaction mark, and the server redacts and hashes this text again.
        text = redact(text)
        truncated = True
    clean = {}
    for key, value in (meta or {}).items():
        if value in (None, '', [], False):
            continue
        if isinstance(value, str):
            value = redact(_valid_text(value))[:1000]
        elif isinstance(value, list):
            value = [redact(_valid_text(str(item)))[:500] for item in value]
        clean[key] = value
    return {'external_id': _valid_text(str(external_id))[:300] if external_id else None, 'kind': kind, 'role': role, 'content': text,
            'timestamp': _valid_text(str(timestamp or ''))[:80], 'tool_name': (_clean_tool_name(tool_name) if tool_name else None),
            'call_id': (_valid_text(str(call_id))[:200] if call_id else None), 'meta': clean,
            'truncated': truncated, 'full_chars': full_chars if truncated else None}


# Starts each log file when a chat spans several. Every adapter ignores it as an unknown record.
_NEW_FILE = {'type': 'coforge-new-file'}
# Starts a read that leaves out parts of a chat. Only Codex versions that write UserMessage items compress
# rollouts, and a new rollout can hold a role=user echo a moment before its item, so those stay out as in a full read.
_PART_OF_A_CHAT = {'type': 'coforge-part-of-a-chat'}


def _content_id(event, seen):
    """An ID for a record whose log gave it none, from what it says and never from where it sits.
    A position moves when an earlier rollout changes, and a reused ID overwrites the stored event.
    Built from redacted text, so nothing unredacted leaves this computer even as a hash."""
    parts = [event['kind'], event['role'], event['timestamp'], event['tool_name'] or '', event['call_id'] or '', event['content']]
    digest = hashlib.sha256('\0'.join(parts).encode()).hexdigest()[:32]
    # The same words twice in one file were said twice. In another file they are replayed history.
    seen[digest] = seen.get(digest, 0) + 1
    return f'h-{digest}' if seen[digest] == 1 else f'h-{digest}-{seen[digest]}'


_IMAGE_NOTE = '[image not synced]'
_IMAGE_TYPES = ('image', 'input_image', 'localImage', 'output_image')
# Runs before the size limits, so this limit is the longest line read_source reads.
_IMAGE_DATA = re.compile(r'(?i)data:image\\{0,8}/[a-z0-9.+-]{1,32};base64,[A-Za-z0-9+/=_-]{1,512000000}')


def _blocks_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        return json.dumps(content, ensure_ascii=False, indent=2)
    if not isinstance(content, list):
        return ''
    parts = []
    for block in content:
        if isinstance(block, str):
            parts.append(block)
        elif not isinstance(block, dict):
            continue
        elif isinstance(block.get('text'), str):
            parts.append(block['text'])
        elif block.get('type') in _IMAGE_TYPES:
            parts.append(_IMAGE_NOTE)
        elif block.get('type') == 'tool_reference':
            parts.append('[tool reference: ' + str(block.get('tool_name') or '') + ']')
    return '\n'.join(parts)


def _without_images(output):
    """A tool's output with no image bytes left, however it holds them. Output with none comes back unchanged."""
    # All the image types end this way. Most output is not JSON holding one, so most output skips parsing.
    if output.lstrip()[:1] in ('{', '[') and 'mage"' in output:
        found = []

        def swap(item):
            if item.get('type') in _IMAGE_TYPES:
                found.append(item)
                return _IMAGE_NOTE
            return item

        try:
            value = json.loads(output, object_hook=swap)
        except (ValueError, RecursionError):
            value = None
        if found:
            output = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2)
    return _IMAGE_DATA.sub(_IMAGE_NOTE, output)


_PATCHED_FILE = re.compile(r'\*\*\* (?:Update|Add|Delete) File: ([^\n\\"]+)')
_INLINE_COMMAND = re.compile(r'\bcmd:\s*"((?:[^"\\]|\\.)+)"')
# Blocks clients put ahead of what a person typed, listed from a survey of real logs and of what
# the Claude Code VS Code extension (2.1.287) adds: the open file, selected lines, and the terminal
# or browser a message mentions. Any other markup stays, because people paste markup. "# Files mentioned
# by the user", "# Response annotations" and "# Browser comments" look similar but carry what a person wrote.
_INJECTED_BLOCK = re.compile(r'\s*<(environment_context|user_instructions|heartbeat|turn_aborted|in-app-browser-context|codex_delegation|external_[a-z0-9_]{1,64}'
                             r'|system-reminder|local-command-caveat|launch-selected-element|ide_selection|ide_opened_file|browser_instruction'
                             r'|terminal(?=\s+name=)|browser(?=\s+tabGroupId=))(?=[\s>])[^<>]{0,2000}>')
_AGENTS_BLOCK = re.compile(r'\s*# AGENTS\.md instructions\b[^\n]{0,2000}\n\s{0,64}<INSTRUCTIONS>')
# What Codex's clients (26.930 read) put ahead of a request: the editor's active file, selection and open tabs,
# text attached from a file, the open LaTeX document, browser tabs. Without a request heading after it, it's a person's markdown.
_CODEX_CONTEXT = re.compile(r'\s*# (?:Context from my IDE setup|Selected text|Chrome tabs|Open LaTeX document):?[ \t]*\n')
_REQUEST_HEADING = re.compile(r'\s*## My request\b[^\n]{0,200}(?:\n|$)')
_CONTEXT_BEFORE_REQUEST = re.compile(r'<in-app-browser-context\b[^<>]{0,2000}>(?:(?!</?in-app-browser-context).){0,20000}?'
                                     r'</in-app-browser-context>\s{0,64}(?=## My request\b)', re.S)
_CLAUDE_MARKER = re.compile(r'\s*<(command-name|command-message|local-command-stdout|task-notification|bash-input|bash-stdout|bash-stderr)\b')
_MARKER_TAGS = re.compile(r'(?:\s{0,64}</?(?:task-notification|task-id|tool-use-id|output-file|status|summary|event|result|usage|note|failures|diagnostics|tool_uses'
                          r'|duration_ms|subagent_tokens|total_tokens|agent_count|agents_[a-z_]{1,32}|command-[a-z]{1,16}|skill-format|local-command-[a-z]{1,16}|bash-[a-z]{1,16})'
                          r'(?:\s[^<>]{0,4096})?>\s{0,64}){1,64}')
_CLAUDE_INTERRUPTED = re.compile(r'\[Request interrupted[^\]\n]{0,80}\]')
_CLAUDE_FILE_TOOLS = {'Edit', 'Write', 'MultiEdit', 'NotebookEdit'}
# Without an event of its own, a finished call can't be told from one still running.
_NO_OUTPUT = '[no output]'


def _tag_text(text):
    # By name: a report can hold `Vec<u8>` or `a < b and c > d`, and its line breaks and code blocks are part of what it says.
    return _MARKER_TAGS.sub(lambda match: '\n' if '\n' in match.group(0) else ' ', text).strip()


def _human_text(text):
    """What a person typed: the text minus the blocks their client injected ahead of it.
    Text with no such block comes back unchanged, so its hash does not move."""
    rest = text
    while True:
        match = _INJECTED_BLOCK.match(rest) or _AGENTS_BLOCK.match(rest)
        if not match:
            break
        closing = f'</{match.group(1)}>' if match.re is _INJECTED_BLOCK else '</INSTRUCTIONS>'
        end = rest.find(closing, match.end())
        if end < 0:
            # An unclosed tag is someone talking about the tag. A heading followed by this block is always ours.
            if match.re is _AGENTS_BLOCK:
                return ''
            break
        rest = rest[end + len(closing):]
    if _CODEX_CONTEXT.match(rest):
        # The last heading, as the client itself reads it: a selection can quote one, and must not pass as the request.
        start = max(rest.rfind('\n## My request:'), rest.rfind('\n## My request for Codex:'))
        rest = rest[start:] if start >= 0 else rest
    if rest is not text:
        heading = _REQUEST_HEADING.match(rest)
        rest = (rest[heading.end():] if heading else rest).strip()
    return _CONTEXT_BEFORE_REQUEST.sub('', rest, count=1)


def _codex_call_meta(name, raw):
    meta = {}
    files = sorted({match.strip() for match in _PATCHED_FILE.findall(raw)})
    if files:
        meta['files'] = files[:50]
    command = None
    try:
        arguments = json.loads(raw)
    except ValueError:
        arguments = None
    if isinstance(arguments, dict):
        command = arguments.get('cmd') or arguments.get('command')
        if isinstance(command, list):
            command = ' '.join(str(part) for part in command)
    if not command:
        match = _INLINE_COMMAND.search(raw)
        command = match.group(1) if match else None
    if isinstance(command, str):
        meta['command'] = command
    return meta


# A tool's output can show that it failed in its header, or in a body that is wholly the tool's own
# result object. Nothing else in it counts, because the rest is arbitrary output. The fuller signal is
# the status Codex records on each command and MCP call (see _codex_events), which a log may not have.
_CODEX_FAILED = re.compile(r'(?:Script failed\b|apply_patch verification failed'
                           r'|(?:(?:Chunk ID|Wall time):[^\n]{0,200}\n){0,2}(?:Process exited with code|Exit code:) ?(?!0\b)-?[0-9])')
_CODEX_EXIT_JSON = re.compile(r'\{"output":')
_CODEX_SCRIPT_DONE = re.compile(r'Script completed\b[^\n]{0,200}\n(?:Wall time[^\n]{0,200}\n)?Output:\n(?=\{)')


def _json_object(text):
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def _codex_failed(output):
    if _CODEX_FAILED.match(output):
        return True
    script = _CODEX_SCRIPT_DONE.match(output)
    if script:
        result = _json_object(output[script.end():])
        return 'wall_time_seconds' in result and type(result.get('exit_code')) is int and result['exit_code'] != 0
    if not _CODEX_EXIT_JSON.match(output):
        return False
    metadata = _json_object(output).get('metadata')
    return isinstance(metadata, dict) and metadata.get('exit_code') not in (None, 0)


def _item_of(payload):
    item = payload.get('item')
    return item if isinstance(item, dict) else {}


def _failed_inside(item):
    """What went wrong, for a command that failed inside a script whose own output doesn't say so."""
    if item.get('type') == 'CommandExecution':
        return f"Command exited {item.get('exit_code')}: {item.get('command')}"
    return f"{item.get('server')} tool failed: {item.get('tool')}"


def _codex_events(records):
    records = [record for record in records if isinstance(record, dict)]

    def payload_of(record):
        payload = record.get('payload')
        return payload if isinstance(payload, dict) else {}

    # What the person actually typed. `role=user` response items also carry
    # environment context and other material the client injects.
    has_items = any(record.get('type') == 'event_msg' and payload_of(record).get('type') == 'item_completed'
                    and _item_of(payload_of(record)).get('type') == 'UserMessage' for record in records)
    has_legacy = any(record.get('type') == 'event_msg' and payload_of(record).get('type') == 'user_message' for record in records)
    only_part = any(record is _PART_OF_A_CHAT for record in records)
    events, tools, seen = {}, {}, {}
    open_calls, failures = [], {}

    def add(event):
        # A repeated ID is a newer persisted version, not another event.
        if event['content'].strip():
            event['external_id'] = event['external_id'] or _content_id(event, seen)
            events[event['external_id']] = event

    for record in records:
        kind, payload, timestamp = record.get('type'), payload_of(record), record.get('timestamp')
        if record is _NEW_FILE:
            seen.clear()
            open_calls.clear()
        elif kind == 'compacted':
            window = payload.get('window_id')
            add(_event(f'compacted-{window}' if window else None, 'event', 'system',
                       'Context compacted. The compaction summary is encrypted and is not shared.', timestamp))
        elif kind == 'event_msg':
            subtype = payload.get('type')
            if subtype == 'item_completed':
                item = _item_of(payload)
                if item.get('type') == 'UserMessage':
                    add(_event(item.get('id'), 'message', 'user', _human_text(_blocks_text(item.get('content'))), timestamp))
                elif item.get('type') in ('CommandExecution', 'McpToolCall') and item.get('status') == 'failed':
                    # Either the call itself, by ID, or a step inside the script running right now. A step has no
                    # link to its script but its place in the log, and one with no script running has nowhere to count.
                    if item.get('id') in tools:
                        failures[item['id']] = None
                    elif open_calls:
                        failures.setdefault(open_calls[-1], _failed_inside(item))
            elif subtype == 'user_message' and not has_items:
                add(_event(None, 'message', 'user', _human_text(str(payload.get('message') or '')), timestamp))
            elif subtype == 'turn_aborted':
                turn = payload.get('turn_id')
                add(_event(f'aborted-{turn}' if turn else None, 'event', 'system', 'Turn interrupted: ' + str(payload.get('reason') or 'stopped'), timestamp))
        elif kind == 'response_item':
            subtype = payload.get('type')
            if subtype == 'message':
                role = payload.get('role')
                if payload.get('channel') == 'analysis' or role not in ('user', 'assistant'):
                    continue
                text = _blocks_text(payload.get('content'))
                if role == 'user':
                    if has_items or has_legacy or only_part:
                        continue
                    text = _human_text(text)
                add(_event(payload.get('id'), 'message', role, text, timestamp, meta={'phase': payload.get('phase')}))
            elif subtype in ('function_call', 'custom_tool_call'):
                raw = payload.get('arguments') if subtype == 'function_call' else payload.get('input')
                raw = raw if isinstance(raw, str) else json.dumps(raw or {}, ensure_ascii=False)
                name = (payload.get('namespace') or '') + (payload.get('name') or 'tool')
                call_id = payload.get('call_id')
                tools[call_id] = name
                open_calls.append(call_id)
                external = payload.get('id') or (f'call:{call_id}' if call_id else None)
                add(_event(external, 'tool_call', 'assistant', raw, timestamp, name, call_id, _codex_call_meta(name, raw)))
            elif subtype in ('function_call_output', 'custom_tool_call_output'):
                call_id = payload.get('call_id')
                if call_id in open_calls:
                    open_calls.remove(call_id)
                external = payload.get('id') or (f'result:{call_id}' if call_id else None)
                output = _blocks_text(payload.get('output'))
                add(_event(external, 'tool_result', 'tool', _without_images(output) if output.strip() else _NO_OUTPUT, timestamp, tools.get(call_id), call_id, {'is_error': _codex_failed(output)}))
            elif subtype == 'web_search_call' and isinstance(payload.get('action'), dict):
                # Codex logs what was searched or opened, and never what came back.
                raw = json.dumps(payload['action'], ensure_ascii=False)
                call_id = 'search-' + hashlib.sha256(f'{timestamp}\0{redact(raw)}'.encode()).hexdigest()[:24]
                add(_event(f'call:{call_id}', 'tool_call', 'assistant', raw, timestamp, 'web_search', call_id))
                add(_event(f'result:{call_id}', 'tool_result', 'tool', _NO_OUTPUT, timestamp, 'web_search', call_id, {'is_error': payload.get('status') == 'failed'}))
            elif subtype == 'agent_message':
                text = _blocks_text(payload.get('content'))
                add(_event(payload.get('id'), 'event', 'system', text, timestamp, 'agent_message',
                           meta={'author': payload.get('author'), 'recipient': payload.get('recipient')}))
    for event in events.values():
        if event['kind'] == 'tool_result' and event['call_id'] in failures and not event['meta'].get('is_error'):
            event['meta']['is_error'] = True
            inside = failures[event['call_id']]
            if inside:
                event['meta']['failed_inside'] = redact(_valid_text(inside))[:1000]
    return list(events.values())


def _claude_origin(record):
    origin = record.get('origin')
    return origin.get('kind') if isinstance(origin, dict) else origin


def _claude_events(records):
    events, tools, seen = {}, {}, {}

    def add(event):
        if event['content'].strip():
            event['external_id'] = event['external_id'] or _content_id(event, seen)
            events[event['external_id']] = event

    for record in records:
        if record is _NEW_FILE:
            seen.clear()
            continue
        if not isinstance(record, dict) or record.get('isSidechain'):
            continue
        kind, timestamp = record.get('type'), record.get('timestamp')
        uid = record.get('uuid')
        if kind == 'system':
            subtype = record.get('subtype')
            if subtype == 'compact_boundary':
                add(_event(uid, 'event', 'system', 'Context compacted.', timestamp))
            elif subtype == 'api_error':
                add(_event(uid, 'event', 'system', 'The model API returned an error for this turn.', timestamp))
            elif subtype == 'local_command':
                add(_event(uid, 'event', 'system', _tag_text(str(record.get('content') or '')), timestamp))
            continue
        if kind == 'attachment':
            # A message typed while the assistant was busy is logged only here.
            attachment = record.get('attachment')
            if isinstance(attachment, dict) and attachment.get('type') == 'queued_command' and attachment.get('commandMode') == 'prompt':
                origin = attachment.get('origin')
                origin = origin.get('kind') if isinstance(origin, dict) else origin
                prompt = _human_text(_blocks_text(attachment.get('prompt')))
                if origin in (None, 'human') and not _CLAUDE_MARKER.match(prompt):
                    add(_event(attachment.get('source_uuid') or uid, 'message', 'user', prompt, attachment.get('timestamp') or timestamp))
            continue
        if kind not in ('user', 'assistant') or record.get('isMeta'):
            continue
        message = record.get('message')
        if not isinstance(message, dict):
            continue
        content = message.get('content')
        blocks = [{'type': 'text', 'text': content}] if isinstance(content, str) else content
        if not isinstance(blocks, list):
            continue
        text_parts = []
        for position, block in enumerate(blocks):
            if not isinstance(block, dict):
                continue
            block_type = str(block.get('type') or '')
            if block_type == 'text' and isinstance(block.get('text'), str):
                text_parts.append(block['text'])
            elif block_type in ('image', 'document'):
                text_parts.append(f'[{block_type} not synced]')
            elif block_type.endswith('tool_use'):
                call_id, name = block.get('id'), block.get('name') or 'tool'
                tools[call_id] = name
                arguments = block.get('input') if isinstance(block.get('input'), dict) else {}
                meta = {'command': arguments.get('command') if isinstance(arguments.get('command'), str) else None,
                        'file_path': arguments.get('file_path') if isinstance(arguments.get('file_path'), str) else None,
                        'description': arguments.get('description') if isinstance(arguments.get('description'), str) else None}
                if name in _CLAUDE_FILE_TOOLS and meta['file_path']:
                    meta['files'] = [meta['file_path']]
                add(_event(f'call:{call_id}' if call_id else f'call:{uid}-{position}' if uid else None, 'tool_call', 'assistant',
                           json.dumps(arguments, ensure_ascii=False, indent=2), timestamp, name, call_id, meta))
            elif block_type.endswith('tool_result'):
                call_id = block.get('tool_use_id')
                output = _blocks_text(block.get('content'))
                add(_event(f'result:{call_id}' if call_id else f'result:{uid}-{position}' if uid else None, 'tool_result', 'tool', _without_images(output) if output.strip() else _NO_OUTPUT,
                           timestamp, tools.get(call_id), call_id, {'is_error': bool(block.get('is_error'))}))
            # thinking/redacted_thinking and unknown block types stay out.
        text = '\n'.join(text_parts)
        if not text.strip():
            continue
        if kind == 'assistant':
            if record.get('isApiErrorMessage'):
                add(_event(uid, 'event', 'system', text, timestamp))
            else:
                add(_event(uid, 'message', 'assistant', text, timestamp, meta={'model': message.get('model')}))
            continue
        origin = _claude_origin(record)
        # Each block on its own: an attachment's placeholder can sit between two injected ones.
        typed = '\n'.join(part for part in map(_human_text, text_parts) if part)
        if record.get('isCompactSummary'):
            add(_event(uid, 'event', 'system', text, timestamp, 'compaction_summary'))
        elif origin == 'task-notification' or record.get('promptSource') == 'system':
            add(_event(uid, 'event', 'system', _tag_text(text), timestamp, meta={'origin': origin or 'system'}))
        elif typed.lstrip().startswith('<local-command-caveat'):
            continue
        elif _CLAUDE_MARKER.match(typed):
            add(_event(uid, 'event', 'system', _tag_text(typed), timestamp, meta={'origin': 'shell'} if typed.lstrip().startswith('<bash-') else None))
        elif _CLAUDE_INTERRUPTED.fullmatch(typed.strip()):
            add(_event(uid, 'event', 'system', typed.strip(), timestamp))
        else:
            add(_event(uid, 'message', 'user', typed, timestamp))
    return list(events.values())


def parse_events(records, provider, detail='full'):
    events = _codex_events(records) if provider == 'codex' else _claude_events(records)
    # Removing injected reminders can leave nothing worth keeping.
    events = [event for event in events if event['content'].strip()]
    return [event for event in events if event['kind'] == 'message'] if detail == 'messages' else events


def parse_records(records, provider):
    """Text-only view: the visible human and assistant messages."""
    return parse_events(records, provider, detail='messages')


def allowed(path, provider):
    resolved = Path(path).resolve()
    is_log = resolved.suffix == '.jsonl' or (provider == 'codex' and is_compressed(resolved))
    return any(root.expanduser().resolve() in resolved.parents for root in ROOTS.get(provider, [])) and is_log


def source_paths(entry):
    return [Path(path) for path in (entry.get('paths') or [entry['path']])]


@contextlib.contextmanager
def _open_log(path):
    """Text lines of one log, compressed or not. Only the reader sees them, and nothing is written."""
    if not is_compressed(path):
        with path.open(encoding='utf-8', errors='replace') as handle:
            yield handle
        return
    tool = zstd_tool()
    if not tool:
        raise SourceError(NEEDS_ZSTD)
    process = subprocess.Popen([tool, '-dcq', '--', str(path)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    handle = io.TextIOWrapper(process.stdout, encoding='utf-8', errors='replace')
    try:
        yield handle
        # A head read stops early on purpose, but a damaged file must not read as a shorter chat.
        if not process.stdout.read(1) and process.wait() != 0:
            raise DamagedLog(path)
    finally:
        process.kill()
        process.wait()
        handle.close()


def _cwd(row):
    if not isinstance(row, dict):
        return None
    value = row.get('cwd')
    if row.get('type') in ('session_meta', 'turn_context') and isinstance(row.get('payload'), dict):
        value = row['payload'].get('cwd') or value
    return value


def _in_project(value, project):
    if not isinstance(value, str) or not value or not Path(value).is_absolute():
        return False
    try:
        return Path(value).resolve().is_relative_to(project)
    except (OSError, ValueError, RuntimeError):
        return False


def _eligible(rows, project):
    folders = [value for row in rows if (value := _cwd(row)) is not None]
    return bool(folders) and all(_in_project(folder, project) for folder in folders)


def _scoped_info(info, rows, project, native_id):
    if project is not None:
        info['eligible'] = _eligible(rows, project)
        info['file_identity'] = not native_id
    return info


def read_source(entry, *, project=None):
    """`partial` means the caller left out parts it has already read, so finding nothing is not a problem.
    `past_limits` skips the size limits, which guard a first read. A chat the project already holds must
    not stop syncing because it grew, and nothing changes at the limit: below it, a log is read in full too."""
    paths = source_paths(entry)
    limited = not entry.get('past_limits')
    for path in paths:
        if not allowed(path, entry['provider']) or not path.is_file():
            raise SourceError('The selected local conversation is unavailable. Its previously imported messages are preserved.')
    if any(is_compressed(path) for path in paths) and not zstd_tool():
        raise SourceError(NEEDS_ZSTD)
    plain_bytes = sum(path.stat().st_size for path in paths if not is_compressed(path))
    if limited and plain_bytes > MAX_BYTES:
        raise TooLarge(TOO_LARGE)

    def records():
        used = plain_bytes
        if entry.get('partial'):
            yield _PART_OF_A_CHAT
        # One chat can span several rollout files; IDs deduplicate replayed history.
        for path in paths:
            yield _NEW_FILE
            compressed = is_compressed(path)
            confirmed_folders = set()
            first_id = None
            with _open_log(path) as handle:
                for line in iter(lambda: handle.readline(MAX_BYTES), ''):
                    if compressed and limited:
                        used += len(line)
                        if used > MAX_BYTES:  # Only known once it is unpacked.
                            raise TooLarge(TOO_LARGE)
                    try:
                        row = json.loads(line)
                    except (ValueError, RecursionError):
                        # Active logs can end with a partial write; the next poll retries.
                        continue
                    if project is not None and isinstance(row, dict):
                        folder = _cwd(row)
                        if folder is not None and (not isinstance(folder, str) or folder not in confirmed_folders):
                            if not _in_project(folder, project):
                                raise SourceError('This chat includes a folder outside the connected project.')
                            confirmed_folders.add(folder)
                        if first_id is None:
                            if entry['provider'] == 'claude':
                                first_id = row.get('sessionId')
                            elif row.get('type') == 'session_meta' and isinstance(row.get('payload'), dict):
                                first_id = row['payload'].get('id') or row['payload'].get('session_id')
                    yield row
            if project is not None and (not confirmed_folders or str(first_id or path.stem) != entry['external_id']):
                raise SourceError('This file no longer belongs to the selected project chat.')

    events = parse_events(records(), entry['provider'], entry.get('detail') or 'full')
    if not events and not entry.get('partial'):
        raise SourceError('No supported visible messages were found in this conversation.')
    if limited and len(events) > MAX_EVENTS:
        raise TooLarge(f'This log has more than {MAX_EVENTS:,} events. Import a smaller conversation export.')
    return events


def _read_index():
    names = {}
    if not ROOTS.get('codex'):
        return names
    path = default_roots()['codex'][0].parent / 'session_index.jsonl'
    if path.is_file():
        # Only metadata, never conversation bodies.
        with path.open(encoding='utf-8', errors='replace') as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                    if row.get('id') and row.get('thread_name'):
                        known = names.setdefault(row['id'], [])
                        name = _label(row['thread_name'], 160)
                        if name in known:
                            known.remove(name)
                        known.append(name)
                except (ValueError, AttributeError, RecursionError):
                    continue
    return names


def title_index():
    return {key: value[-1] for key, value in _read_index().items()}


def _label(value, limit):
    # A title or folder name, which goes through no event parser. Half an emoji could not be sent.
    return redact(_valid_text(str(value)))[:limit]


def _head_records(path, limit=40, max_bytes=512_000, *, project=None):
    rows, used = [], 0
    with _open_log(path) as handle:
        for _ in range(limit):
            line = handle.readline(max_bytes)
            if not line or used > max_bytes:
                break
            used += len(line)
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(row, dict):
                rows.append(row)
                # Most logs start with project metadata. Stop inspecting an unrelated
                # file as soon as its folder is known, even when more headroom remains.
                if project is not None and _cwd(row) is not None and not _in_project(_cwd(row), project):
                    break
    return rows


def _tail_records(path, max_bytes=256_000):
    size = path.stat().st_size
    with path.open('rb') as handle:
        handle.seek(max(0, size - max_bytes))
        lines = handle.read().decode('utf-8', errors='replace').splitlines()
    if size > max_bytes:
        lines = lines[1:]
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _first_human(rows, provider):
    for event in parse_events(rows, provider, detail='messages'):
        if event['role'] == 'user':
            return ' '.join(event['content'].split())[:120]
    return ''


def _describe_codex(path, names, project=None):
    head = _head_records(path, project=project) if project is not None else _head_records(path)
    meta = next((row.get('payload') for row in head if row.get('type') == 'session_meta' and isinstance(row.get('payload'), dict)), {})
    if is_compressed(path) and not meta:
        raise SourceError(f'{path.name} does not say which chat it belongs to.')
    source = meta.get('source')
    if meta.get('parent_thread_id') or meta.get('thread_source') in ('guardian_review', 'subagent') or (isinstance(source, dict) and 'subagent' in source):
        return None
    native_id = meta.get('id') or meta.get('session_id')
    external_id = str(native_id or path.stem)
    return _scoped_info({'external_id': external_id, 'project': _label(Path(str(meta.get('cwd') or '')).name, 200),
            'title': names.get(external_id) or (_first_human(head, 'codex') if project is None else '')}, head, project, native_id)


def _describe_claude(path, names, project=None):
    if path.name.startswith('agent-'):
        return None
    head = _head_records(path, project=project) if project is not None else _head_records(path)
    tail = _tail_records(path) if project is None or _eligible(head, project) else []
    title = next((row.get('customTitle') for row in reversed(tail) if row.get('type') == 'custom-title' and row.get('customTitle')), '') \
        or next((row.get('customTitle') for row in reversed(head) if row.get('type') == 'custom-title' and row.get('customTitle')), '')
    context = next((row for row in head if row.get('sessionId') or row.get('cwd')), {})
    cwd = next((row.get('cwd') for row in head + tail if row.get('cwd')), '')
    return _scoped_info({'external_id': str(context.get('sessionId') or path.stem), 'project': _label(Path(str(cwd)).name, 200),
            'title': _label(title, 160) or (_first_human(head, 'claude') if project is None else '')}, head + tail, project, context.get('sessionId'))


def _load_heads(cache_path):
    if cache_path is None:
        return _MEMORY_HEADS
    try:
        heads = json.loads(Path(cache_path).read_text())
        return heads if isinstance(heads, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_heads(heads, cache_path):
    if cache_path is None:
        return
    path = Path(cache_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary = path.with_suffix(f'.{os.getpid()}.tmp')
        with os.fdopen(os.open(temporary, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600), 'w') as handle:
            json.dump(heads, handle)
        os.replace(temporary, path)
    except OSError:
        pass  # Only a cache: the next scan reads these files again.


def _read_head(path, project=None):
    """Which chat a compressed rollout belongs to, None for a sub-thread, False if that can't be read.
    Its name can't say: a continuation is named after itself, and sub-threads are in Codex's index too."""
    try:
        return _describe_codex(path, {}, project)
    except (OSError, SourceError):
        return False


def _compressed_heads(found, cache_path, on_slow=None, project=None):
    """What is known of each compressed rollout. A rollout never changes once compressed and reading one
    costs a process, so each is read once. One this computer can't read is simply left out."""
    rule = _HEAD_RULES if project is None else str(project) + str(_HEAD_RULES)
    heads = _load_heads(cache_path)
    fresh, missing = {}, []
    for status, path in found:
        known = heads.get(str(path))
        if isinstance(known, list) and known[:2] == [status.st_size, status.st_mtime] and known[3:] == [rule]:
            fresh[str(path)] = known
        else:
            missing.append((status, path))
    if missing and zstd_tool():
        if on_slow and len(missing) > 100:
            on_slow(f'Reading {len(missing):,} compressed Codex logs for the first time. This happens once.')
        with ThreadPoolExecutor(max_workers=8) as pool:
            read_head = _read_head if project is None else lambda path: _read_head(path, project)
            for (status, path), info in zip(missing, pool.map(read_head, (path for _, path in missing))):
                if info is not False:
                    fresh[str(path)] = [status.st_size, status.st_mtime, info, rule]
    if fresh != heads:
        if cache_path is None:
            _MEMORY_HEADS.clear()
            _MEMORY_HEADS.update(fresh)
        _save_heads(fresh, cache_path)
    return fresh


def _plain_head(path, provider, status, names, fresh, project=None):
    """Reuse only small picker metadata, never conversation bodies or selected history.

    Unlike compressed logs, these files can be appended, renamed or replaced. Check
    their identity and nanosecond change times on every scan. Codex's separate name
    index remains live even when the underlying log hasn't changed.
    """
    key = (provider, str(path), project)
    signature = (status.st_dev, status.st_ino, status.st_size,
                 status.st_mtime_ns, status.st_ctime_ns, _HEAD_RULES)
    known = _PLAIN_HEADS.get(key)
    if known and known[0] == signature:
        _, info, indexed_title = known
        # If the index stopped naming this chat, recover its first-message title.
        if not indexed_title or names.get(info['external_id']):
            fresh[key] = known
            return {**info, 'title': names.get(info['external_id']) or info['title']} if provider == 'codex' and info else info
    describe = _describe_codex if provider == 'codex' else _describe_claude
    info = describe(path, names, project)
    fresh[key] = (signature, info, names.get(info['external_id']) if provider == 'codex' and info else None)
    return info


def catalog(force=False, limit=500, head_cache=None, on_slow=None, *, project=None):
    """`head_cache` is a private file that keeps what compressed rollouts hold across runs."""
    # `at` starts at 0, which is not "just now" on Python 3.9, where the clock starts near 0 too.
    if not force and _CACHE.get('project') == project and _CACHE['at'] and time.monotonic() - _CACHE['at'] < 10:
        return _CACHE['items']
    aliases = _read_index()
    names = {key: value[-1] for key, value in aliases.items()}
    candidates = []
    for provider, roots in ROOTS.items():
        for root in roots:
            if not root.is_dir():
                continue
            for parent, directories, files in os.walk(root, followlinks=False):
                directories[:] = [d for d in directories if d != 'subagents']
                for name in files:
                    path = Path(parent) / name
                    # While a rollout is being compressed both forms exist, holding the same records.
                    if name.endswith(COMPRESSED) and name[:-4] in files:
                        continue
                    if (name.endswith('.jsonl') or name.endswith(COMPRESSED)) and allowed(path, provider):
                        try:
                            status = path.stat()
                        except OSError:
                            continue
                        if status.st_size:
                            candidates.append((status.st_mtime, provider, path, status))
    newest = sorted(candidates, key=lambda row: row[0], reverse=True)[:5000]
    heads = _compressed_heads([(row[3], row[2]) for row in newest if is_compressed(row[2])], head_cache, on_slow, project)
    plain_heads = {}
    grouped = {}
    excluded = set()
    unread = []
    for mtime, provider, path, status in newest:
        try:
            if is_compressed(path):
                if str(path) not in heads:
                    unread.append(path)
                    continue
                info = heads[str(path)][2]
                info = info and {**info, 'title': names.get(info['external_id']) or info['title']}
            else:
                info = _plain_head(path, provider, status, names, plain_heads, project)
        except OSError:
            continue
        if not info:
            continue  # Sub-threads belong to their parent chat, not the picker.
        key = (provider, info['external_id'])
        if project is not None and not info.get('eligible'):
            excluded.add(key)
            continue
        entry = grouped.get(key)
        # A resumed Claude session is filed under its parent's ID, but a person knows it by its own.
        stem = [path.stem] if provider == 'claude' and path.stem != info['external_id'] else []
        if entry:
            if info.get('file_identity'):
                entry['file_identity'] = True
            entry['paths'].insert(0, str(path.resolve()))
            entry['aliases'] += stem
            continue
        external_id = info['external_id']
        suffix = external_id[-12:] if project is None else hashlib.sha256(external_id.encode()).hexdigest()[:8]
        title = info['title'] or f'{provider.title()} conversation · {suffix}'
        grouped[key] = {'id': hashlib.sha256((provider + '\0' + external_id).encode()).hexdigest(), 'provider': provider,
                        'external_id': external_id, 'title': title, 'aliases': aliases.get(external_id, []) if provider == 'codex' else stem,
                        'project': info['project'], 'updated_at': datetime.fromtimestamp(mtime, timezone.utc).isoformat(),
                        'path': str(path.resolve()), 'paths': [str(path.resolve())]}
        if info.get('file_identity'):
            grouped[key]['file_identity'] = True
    _PLAIN_HEADS.clear()
    _PLAIN_HEADS.update(plain_heads)
    # With no zstd, only the rollout named after a thread can be tied to it, and that is its oldest,
    # so it is the first to be compressed. That is enough to know a chat's history is not all readable.
    unlinked = 0
    for path in unread:
        match = _ROLLOUT_ID.search(path.name)
        entry = grouped.get(('codex', match.group(1))) if match else None
        if entry:
            entry['paths'].append(str(path.resolve()))
        else:
            unlinked += 1
    for key in excluded:
        grouped.pop(key, None)
    can_read = bool(zstd_tool())
    for entry in grouped.values():
        if entry['provider'] == 'codex':
            # A rollout's name starts with when it began. Its mtime moves when it is copied or restored.
            entry['paths'].sort(key=lambda value: Path(value).name)
            if not can_read and any(is_compressed(path) for path in entry['paths']):
                entry['needs_zstd'] = True
    items = sorted(grouped.values(), key=lambda entry: entry['updated_at'], reverse=True)[:limit]
    _CACHE.update(at=time.monotonic(), items=items, unread=unlinked, project=project)
    return items


def unread_compressed():
    """How many compressed logs the last scan could not tie to a chat, because this computer has no zstd."""
    return _CACHE['unread']


def public_entry(entry):
    return {key: value for key, value in entry.items() if key not in ('path', 'paths')}


def find_source(identifier):
    # An opaque ID is resolved against known roots; callers cannot submit a path.
    for entry in catalog(force=True):
        if entry['id'] == identifier:
            return entry
    raise SourceError('This conversation is no longer in the local catalog. Refresh the picker or import an export.')


def match_sources(query, entries=None):
    """Find chats by name or ID the way a person refers to them."""
    needle = query.strip().lower()
    entries = catalog(force=True) if entries is None else entries
    exact = [e for e in entries if needle in (e['external_id'].lower(), e['title'].lower()) or needle in [a.lower() for a in e.get('aliases', [])]]
    if exact:
        return exact
    return [e for e in entries if e['external_id'].lower().startswith(needle)
            or needle in e['title'].lower() or any(needle in a.lower() for a in e.get('aliases', []))]


def parse_export(raw):
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        raise SourceError('Choose a JSON conversation export. Plain text is not automatically assigned to speakers.') from None
    if isinstance(value, list) and value and all(isinstance(v, dict) and 'role' in v for v in value):
        rows = value
    elif isinstance(value, dict) and isinstance(value.get('messages'), list):
        rows = value['messages']
    elif isinstance(value, dict) and isinstance(value.get('chat_messages'), list):
        rows = [{'role': 'user' if m.get('sender') == 'human' else 'assistant', 'content': m.get('text', ''), 'id': m.get('uuid'), 'timestamp': m.get('created_at', '')} for m in value['chat_messages'] if isinstance(m, dict) and m.get('sender') in ('human', 'assistant')]
    elif isinstance(value, dict) and isinstance(value.get('mapping'), dict):
        mapping = value['mapping']; current = value.get('current_node'); chain = []; seen = set()
        while isinstance(current, str) and current and current in mapping and current not in seen:
            seen.add(current); node = mapping[current]
            if not isinstance(node, dict):
                raise SourceError('Unsupported conversation mapping node.')
            if isinstance(node.get('message'), dict):
                chain.append(node['message'])
            current = node.get('parent')
        rows = []
        for m in reversed(chain):
            author = m.get('author'); content = m.get('content')
            role = author.get('role') if isinstance(author, dict) else None
            parts = content.get('parts', []) if isinstance(content, dict) else []
            if not isinstance(parts, list):
                parts = []
            if m.get('channel') != 'analysis':
                rows.append({'role': role, 'content': '\n'.join(p for p in parts if isinstance(p, str)), 'id': m.get('id'), 'timestamp': str(m.get('create_time') or '')})
    else:
        raise SourceError('Unsupported export. Use one conversation with messages, chat_messages, or a ChatGPT mapping; do not upload an entire account archive.')
    messages = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or row.get('role') not in ('user', 'assistant') or row.get('channel') == 'analysis':
            continue
        # JSON inside a string: half an emoji only appears now, after the request's own checks.
        text = _valid_text(visible_text(row.get('content')))
        text = _human_text(text) if row['role'] == 'user' else text
        if text.strip():
            messages.append({'external_id': _valid_text(str(row.get('id') or f'import-{index}')), 'role': row['role'], 'content': text, 'timestamp': _valid_text(export_timestamp(row.get('timestamp')))})
    if not messages or len(messages) > 10000:
        raise SourceError('The export must contain 1–10,000 supported visible messages.')
    return messages


def export_timestamp(value):
    if not value:
        return ''
    try:
        if isinstance(value, (int, float)) or re.fullmatch(r'\d+(?:\.\d+)?', str(value)):
            return datetime.fromtimestamp(float(value), timezone.utc).isoformat()
    except (ValueError, OverflowError, OSError):
        return ''
    return str(value)[:80]
