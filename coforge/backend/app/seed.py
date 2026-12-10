"""Synthetic examples only. Idempotent and additive; never erase existing work."""
import hashlib
import secrets
import uuid
from .db import connect, initialize
from .extraction import extract

EXAMPLES = [
 ('sophia','Designing the context ingestion pipeline','Codex', '''Developer: How should we get conversations into a shared workspace?
Goal: Give teammates useful context without replacing their existing coding tools.
Decision: Connect agents through a common project-scoped publishing interface.
Discovery: Separating ingestion from extraction keeps the interface responsive.
Question: How should we show a connection that has stopped sending updates?'''),
 ('weiwei','Keeping knowledge grounded in evidence','Claude Code', '''Developer: We need to know where a generated decision came from.
Decision: Store original updates separately and keep a supporting quote for each item.
Discovery: A quote plus a source link makes review easier than a summary alone.
Assumption: Extracted decisions remain proposals until a human confirms them.
Question: How should we handle a correction that changes the meaning of the source?'''),
 ('sophia','Planning the collaborative alpha','Common client', '''Developer: Let's define a complete human and agent collaboration demo.
Goal: Demonstrate two people working with their own agents in persistent project threads.
Decision: Humans can discuss and review reports; agents can retrieve confirmed context.
Assumption: Local demo identities are enough for evaluation, not public deployment.
Question: What retention policy should we use before enabling real team transcripts?''')
]


def record_demo_seed(db):
    """Record only the reserved fixture's setup; return True for its first run.

    Also called in the project-delete transaction for legacy databases that
    were never opened by this version of the development launcher.
    """
    db.execute("CREATE TABLE IF NOT EXISTS fixture_seed_state(id TEXT PRIMARY KEY CHECK(id='demo-workspace'))")
    return db.execute("INSERT OR IGNORE INTO fixture_seed_state(id) VALUES('demo-workspace')").rowcount == 1


def main():
    initialize()
    created = False
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if not record_demo_seed(db):
            print('Synthetic setup already recorded. Existing work and deletions preserved.')
            return
        if not db.execute("SELECT id FROM workspaces WHERE id='demo-workspace'").fetchone():
            created = True
            db.execute('INSERT INTO workspaces VALUES(?,?,?)', ('demo-workspace','CoForge','Synthetic collaboration examples. No real teammate activity.'))
            db.executemany('INSERT INTO memberships VALUES(?,?,?)', [('demo-workspace','sophia','owner'),('demo-workspace','weiwei','member')])
            for uid,title,source,transcript in EXAMPLES:
                sid = str(uuid.uuid4())
                result=extract(transcript)
                db.execute("INSERT INTO sessions(id,workspace_id,user_id,title,transcript,source,status,summary) VALUES(?,?,?,?,?,?,'completed',?)", (sid,'demo-workspace',uid,title,transcript,source,result.summary))
                for item in result.items:
                    db.execute('INSERT INTO knowledge(id,session_id,category,content,quote) VALUES(?,?,?,?,?)',(str(uuid.uuid4()),sid,item.category,item.content,item.quote))
        # Expose existing synthetic snapshots as paused historical threads. Do not
        # alter transcripts or pretend these fixtures are live connections.
        for uid in ('sophia','weiwei'):
            cid = 'synthetic-connection-' + uid
            db.execute('''INSERT OR IGNORE INTO agent_connections(id,workspace_id,owner_id,name,provider,token_hash,state)
                          VALUES(?,?,?,?,?,?,'paused')''', (cid,'demo-workspace',uid,'Example agent · synthetic','Synthetic fixtures',hashlib.sha256(secrets.token_bytes(32)).hexdigest()))
        for row in db.execute("SELECT * FROM sessions WHERE workspace_id='demo-workspace'").fetchall():
            # Only fixture-shaped sessions authored by this seed; never attach a
            # user's later imports to a fabricated connection.
            legacy = [
                'Developer: How should we get conversations into a shared workspace?\nGoal: Give teammates useful context without requiring direct agent integrations.\nDecision: Start with manually pasted transcripts through a single ingestion API.\nDiscovery: Separating ingestion from extraction keeps the interface responsive.\nQuestion: Which transcript export formats should we support next?',
                'Developer: We need to know where a generated decision came from.\nDecision: Store original transcripts separately and keep a supporting quote for each item.\nDiscovery: A quote plus a source link makes review much easier than a summary alone.\nAssumption: Extracted decisions remain proposals until a teammate confirms them.\nQuestion: How should we handle a correction that changes the meaning of the source?',
                "Developer: Let's define a demo we can run without external credentials.\nGoal: Demonstrate ingestion, extraction, a shared activity feed, and knowledge review.\nDecision: Use SQLite and a deterministic mock extractor for the local alpha.\nAssumption: One worker and one demo identity are sufficient for this initial local demo.\nQuestion: What retention policy should we use before enabling real team transcripts?"
            ]
            if row['transcript'] not in {e[3] for e in EXAMPLES} | set(legacy):
                continue
            if db.execute('SELECT 1 FROM thread_updates WHERE session_id=?',(row['id'],)).fetchone():
                continue
            tid,cid=str(uuid.uuid4()),'synthetic-connection-'+row['user_id']
            db.execute("INSERT INTO threads(id,workspace_id,connection_id,owner_id,external_id,title,coverage) VALUES(?,?,?,?,?,?,'synthetic_example')", (tid,'demo-workspace',cid,row['user_id'],row['id'],row['title']))
            db.execute('INSERT INTO thread_updates(id,thread_id,connection_id,external_id,payload_hash,session_id) VALUES(?,?,?,?,?,?)', (str(uuid.uuid4()),tid,cid,row['id'],hashlib.sha256(row['transcript'].encode()).hexdigest(),row['id']))
            db.execute('INSERT INTO comments(id,thread_id,user_id,content) VALUES(?,?,?,?)', (str(uuid.uuid4()),tid,'weiwei' if row['user_id']=='sophia' else 'sophia','Synthetic example comment: Let’s keep the evidence attached and review this together.'))
        # Clearly labeled message-level examples for the current consultation UI.
        # Never attach real local logs or fabricate model-generated answers.
        from .conversations import apply_messages
        examples = [
            ('example-auth-conversation', 'sophia', 'codex', 'Authentication design · example', [
                ('user', 'How should teammates sign in to our coding collaboration workspace?'),
                ('assistant', 'For the local alpha, use two explicit demo identities. Production should use real authenticated accounts and check project membership on every private request.'),
                ('user', 'Agreed on demo identities for the alpha. Keep the server on localhost. We still need to choose a hosted authentication provider.'),
                ('assistant', 'That leaves hosted authentication unresolved. A provider label or a connected agent token does not select a conversation or grant access to its history.'),
            ]),
            ('example-context-conversation', 'weiwei', 'claude', 'Conversation sharing · example', [
                ('user', 'My partner should be able to ask why I made a coding decision without entering my original AI thread. How should that work?'),
                ('assistant', 'Let you choose one existing conversation, preview the visible human and assistant messages, and explicitly attach it to the project. A separate answering model can consult those shared messages and cite them.'),
                ('user', 'Yes. Watch that exact local conversation for new messages. Exports should clearly say snapshot. Keep the original coding thread unchanged.'),
                ('assistant', 'Use message-level citations and show when sources were last imported. Do not equate an assistant suggestion with a confirmed human decision. Remote devices and web-only conversations still need additional connectors.'),
            ]),
        ]
        for cid, uid, provider, title, messages in examples:
            if db.execute('SELECT 1 FROM conversations WHERE id=?',(cid,)).fetchone():
                continue
            db.execute("INSERT INTO conversations(id,workspace_id,owner_id,provider,external_id,title,source_kind,state) VALUES(?,?,?,?,?,?,'example','snapshot')",(cid,'demo-workspace',uid,provider,cid,title))
            apply_messages(db,cid,[{'external_id':f'{cid}-{index}','role':role,'content':content,'timestamp':''} for index,(role,content) in enumerate(messages)])
        if created:
            for row in db.execute("SELECT k.* FROM knowledge k JOIN sessions s ON s.id=k.session_id WHERE s.workspace_id='demo-workspace' AND k.category='decision' LIMIT 2").fetchall():
                db.execute("UPDATE knowledge SET status='confirmed',edited_by='sophia' WHERE id=?", (row['id'],))
                db.execute('INSERT INTO edits(knowledge_id,user_id,old_content,new_content,old_status,new_status) VALUES(?,?,?,?,?,?)', (row['id'],'sophia',row['content'],row['content'],'proposed','confirmed'))
    print('Synthetic examples ready. Paused fixture connections are not real agent activity. Existing data preserved.')

if __name__ == '__main__':
    main()
