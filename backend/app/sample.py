"""A sample project so one person can try CoForge alone.

POST /workspaces/sample creates a private project that the caller owns, with two
fictional teammates (they cannot sign in), three shared coding conversations,
summaries in the same format the model produces, and a few commits. One teammate
hands work to the caller by first name, so "Handed to you" is populated. Every
name says "(sample)" and the project description says it is fictional.

With a model configured, "Refresh summary" on a sample conversation runs the real
summarizer on these messages, so the sample also demonstrates live summaries.
"""
import json
import uuid
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends
from .auth import names, user
from .conversations import apply_messages
from .db import connect
from .summaries import store_summary

router = APIRouter()
SAMPLE_PREFIX = 'sample-'
DESCRIPTION = 'Sample project with fictional teammates, made for trying CoForge. Nothing here is real.'


def ago(**delta):
    return (datetime.now(timezone.utc) - timedelta(**delta)).strftime('%Y-%m-%dT%H:%M:%S.000Z')


def item(text, message, quote, **extra):
    return {'text': text, 'message': message, 'quote': quote, **extra}


def conversations(me_first):
    """(owner key, provider, title, files, minutes ago, messages, summary). Quotes are exact substrings of the cited message."""
    return [
        ('maya', 'claude', 'Switch sign-in to magic links', ['src/auth/magicLink.ts', 'src/auth/routes.ts', 'src/emails/MagicLink.tsx', 'tests/auth.test.ts'], 95, [
            ('user', 'Passwords keep causing support tickets. Can we replace sign-in with email magic links? Keep Google sign-in as is.'),
            ('assistant', 'Yes. Two options: (1) magic links that expire after 15 minutes, (2) six-digit codes typed into the app. Links are fewer steps on desktop; codes work better when people open email on their phone. I would start with links.'),
            ('user', "Go with magic links, 15 minutes is fine. We'll add codes later only if mobile users complain."),
            ('assistant', 'Done. I added src/auth/magicLink.ts (token creation and one-time verification), a POST /auth/magic-link route, and the MagicLink email template. Tokens are stored hashed and deleted after use. All 14 auth tests pass.'),
            ('user', 'Should we rate limit the email endpoint?'),
            ('assistant', 'I would limit it to 5 requests per email per hour, but I have not added it: it needs the Redis instance and that is not configured in staging yet.'),
            ('user', f"OK, leave the rate limit for now. {me_first} owns the email copy, so I'll ask {me_first} to review the wording in the MagicLink template before we ship."),
        ], {
            'headline': 'Replaced password sign-in with 15-minute email magic links; Google sign-in unchanged. Rate limiting is still open.',
            'since_last': ('Maya asked whether the agent could handle rate limiting; it is postponed until Redis exists in staging. '
                           f'The finished email template now waits for {me_first} to review the wording.'),
            'early': {'minutes': 160, 'through': 4, 'decisions': 1, 'status': 'in_progress',
                      'since_last': ('Maya asked to replace passwords, which cause most support tickets. The agent compared email links '
                                     'with six-digit codes; Maya chose 15-minute links, and the agent built them and the email template.')},
            'recap': ('Maya and Claude Code replaced password sign-in with "magic links": people type their email and click a link that '
                      'works once for 15 minutes, which should cut the password-reset support tickets. Google sign-in is unchanged. '
                      'Limiting how often the email can be requested is postponed until Redis exists in staging, and the email '
                      f'wording is waiting for {me_first} to review before it ships.'),
            'status': 'in_progress',
            'decisions': [
                item('People sign in with a one-time email link (valid 15 minutes) instead of a password', 3, 'Go with magic links, 15 minutes is fine.',
                     decided_by='agreed', topic='Sign-in', why='Passwords caused most support tickets; six-digit codes come later only if mobile users complain.'),
                item('Sign-in links are stored scrambled (hashed) and deleted after one use', 4, 'Tokens are stored hashed and deleted after use.',
                     decided_by='assistant', topic='Sign-in', why='A leaked database cannot be used to sign in; Maya did not explicitly confirm this.'),
            ],
            'changes': [
                item('Added token creation and one-time verification in src/auth/magicLink.ts', 4, 'I added src/auth/magicLink.ts'),
                item('Added the POST /auth/magic-link route and the MagicLink email template', 4, 'a POST /auth/magic-link route, and the MagicLink email template'),
            ],
            'open_questions': [
                item('Rate limiting the email endpoint waits on Redis in staging', 6, 'it needs the Redis instance and that is not configured in staging yet'),
            ],
            'handoffs': [
                item('Review the wording of the MagicLink email template before shipping', 7, 'review the wording in the MagicLink template before we ship', to=me_first),
            ],
            'next_steps': ['Review email copy', 'Add rate limit once Redis is in staging'],
        }),
        ('leo', 'codex', 'Fix flaky itinerary sync test', ['tests/itinerarySync.test.ts', 'src/sync/queue.ts'], 240, [
            ('user', 'itinerarySync.test.ts fails about 1 in 5 runs on CI. Find out why.'),
            ('assistant', 'The test waits a real 500 ms for the sync queue to flush, and CI machines are sometimes slower than that. The queue code itself is fine.'),
            ('assistant', 'Two fixes: use fake timers in the test, or make the queue expose a flush() promise the test can await. flush() is cleaner and also useful for the logout path.'),
            ('user', 'Add flush() and use it in the test. No fake timers.'),
            ('assistant', 'Added SyncQueue.flush() in src/sync/queue.ts and switched the test to await it. 200 consecutive local runs passed.'),
        ], {
            'headline': 'Found the flaky itinerary sync test was timing-dependent; fixed with a new SyncQueue.flush() and the test now awaits it.',
            'since_last': 'Leo had the agent find why a test failed one run in five, chose a real fix over faking time, and the test now passes reliably.',
            'recap': ('The itinerary sync test failed about one run in five because it waited a fixed half second. Leo had the agent add a '
                      'way to wait until syncing is really finished (flush), and the test now uses it; 200 runs in a row passed.'),
            'status': 'done',
            'decisions': [
                item('Tests wait for syncing to finish (SyncQueue.flush) instead of faking the clock', 4, 'Add flush() and use it in the test. No fake timers.',
                     decided_by='human', topic='Testing', why='It fixes the flaky test for real and the same flush is useful when people log out.'),
            ],
            'changes': [
                item('Added SyncQueue.flush() and switched the test to await it', 5, 'Added SyncQueue.flush() in src/sync/queue.ts'),
            ],
            'open_questions': [],
            'handoffs': [],
            'next_steps': ['Use flush() on logout too'],
        }),
        ('maya', 'codex', 'Explore offline mode for itineraries', ['docs/offline-mode.md'], 30, [
            ('user', 'Look into offline mode for the itinerary screen. Just research, no code yet.'),
            ('assistant', 'I compared IndexedDB with a service-worker cache. I recommend IndexedDB for itinerary data because edits need to be queued and merged, and wrote the comparison to docs/offline-mode.md.'),
            ('user', 'Thanks. Not sure yet. Do we need conflict resolution if two people edit the same day offline?'),
            ('assistant', 'Yes, if shared trips can be edited offline. Simplest is last-write-wins per field; safer is showing both versions. That is a product choice.'),
        ], {
            'headline': 'Researched offline mode for itineraries; agent suggests IndexedDB, but nothing is decided and conflict handling is an open product question.',
            'since_last': 'Maya asked for offline-mode research only. The agent compared two storage options and raised the question of conflicting offline edits.',
            'recap': ('Maya asked for research only, no code: how the itinerary screen could work offline. The agent compared two browser '
                      'storage options and leans towards IndexedDB, but Maya has not agreed yet. The open product question is what '
                      'happens when two people edit the same day while offline.'),
            'status': 'exploring',
            'decisions': [
                item('Offline itineraries would be stored in the browser database (IndexedDB)', 2, 'I recommend IndexedDB for itinerary data',
                     decided_by='assistant', topic='Offline mode', why='Only the agent recommends it so far: edits made offline need to be queued and merged later.'),
            ],
            'changes': [
                item('Wrote the storage comparison to docs/offline-mode.md', 2, 'wrote the comparison to docs/offline-mode.md'),
            ],
            'open_questions': [
                item('How to resolve conflicts when two people edit the same day offline', 3, 'Do we need conflict resolution if two people edit the same day offline?'),
            ],
            'handoffs': [],
            'next_steps': ['Decide conflict policy with the team'],
        }),
    ]


COMMITS = [
    ('maya', 'add magic-link sign-in (no rate limit yet)', ['src/auth/magicLink.ts', 'src/auth/routes.ts', 'src/emails/MagicLink.tsx'], 80),
    ('leo', 'sync: add SyncQueue.flush(); deflake itinerary test', ['src/sync/queue.ts', 'tests/itinerarySync.test.ts'], 220),
    ('maya', 'docs: offline mode storage comparison', ['docs/offline-mode.md'], 25),
]


@router.post('/workspaces/sample', status_code=201)
def create_sample(uid=Depends(user)):
    wid = SAMPLE_PREFIX + uuid.uuid4().hex[:12]
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        me_first = (names(db, [uid])[uid] or 'you').split()[0]
        people = {}
        for key, name in (('maya', 'Maya Chen (sample)'), ('leo', 'Leo Park (sample)')):
            pid = 'sample-user-' + uuid.uuid4().hex[:12]
            # '!' is not a valid password hash, so sample teammates can never sign in.
            db.execute('INSERT INTO users(id,email,name,password_hash) VALUES(?,?,?,?)', (pid, pid + '@sample.coforge.invalid', name, '!'))
            people[key] = pid
        db.execute('INSERT INTO workspaces VALUES(?,?,?)', (wid, 'Sample: Trip planner app', DESCRIPTION))
        db.execute('INSERT INTO memberships VALUES(?,?,?)', (wid, uid, 'owner'))
        for pid in people.values():
            db.execute('INSERT INTO memberships VALUES(?,?,?)', (wid, pid, 'member'))
        for key, provider, title, files, minutes, messages, summary in conversations(me_first):
            cid = str(uuid.uuid4())
            start = minutes + 5 * len(messages)
            db.execute("INSERT INTO conversations(id,workspace_id,owner_id,provider,external_id,title,source_kind,state,project,files_touched,last_activity_at,title_locked) "
                       "VALUES(?,?,?,?,?,?,'device','watching','trip-planner',?,?,1)",
                       (cid, wid, people[key], provider, 'sample-' + cid, title, json.dumps(files), ago(minutes=minutes)))
            apply_messages(db, cid, [{'external_id': f'm{i}', 'role': role, 'content': text, 'timestamp': ago(minutes=start - 5 * i)}
                                     for i, (role, text) in enumerate(messages, 1)])
            ids = {r['ordinal']: r['id'] for r in db.execute('SELECT id,ordinal FROM conversation_messages WHERE conversation_id=? AND active=1', (cid,))}
            for group in ('decisions', 'changes', 'open_questions', 'handoffs'):
                for entry in summary[group]:
                    entry['message_id'] = ids[entry['message']]
            summary['coverage'] = {'messages': len(messages), 'omitted': 0, 'unsupported_items_dropped': 0}
            revision = db.execute('SELECT revision FROM conversations WHERE id=?', (cid,)).fetchone()['revision']
            early = summary.pop('early', None)
            if early:  # an earlier update, so the sample timeline shows how a chat evolves
                first = dict(summary, status=early['status'], since_last=early['since_last'], decisions=summary['decisions'][:early['decisions']],
                             open_questions=[], handoffs=[], coverage={'messages': early['through'], 'omitted': 0, 'unsupported_items_dropped': 0})
                store_summary(db, cid, revision, 'ai', first, 'sample summary (written by hand)', at=ago(minutes=early['minutes']))
            store_summary(db, cid, revision, 'ai', summary, 'sample summary (written by hand)', at=ago(minutes=minutes))
        for key, subject, files, minutes in COMMITS:
            db.execute('INSERT INTO commits(workspace_id,sha,user_id,author,subject,committed_at,files,branch) VALUES(?,?,?,?,?,?,?,?)',
                       (wid, uuid.uuid4().hex + uuid.uuid4().hex[:8], people[key], names(db, [people[key]])[people[key]], subject, ago(minutes=minutes), json.dumps(files), 'main'))
        # Start "since my last visit" before the sample activity.
        db.execute('INSERT INTO workspace_visits(workspace_id,user_id,seen_at) VALUES(?,?,?)', (wid, uid, ago(days=1)))
    return {'id': wid, 'name': 'Sample: Trip planner app', 'description': DESCRIPTION}
