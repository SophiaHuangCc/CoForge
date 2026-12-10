"""Project lifecycle actions over the shared store, never the source computers."""
from fastapi import APIRouter, Depends

from . import answering, summaries
from .auth import membership, user
from .db import checkpoint, connect

router = APIRouter()


@router.delete('/workspaces/{wid}')
def delete_project(wid: str, uid=Depends(user)):
    """Permanently remove one project and its shared copies in one transaction."""
    # Model configuration has a database part and an in-memory key. Serialize
    # both parts with deletion so a setup already in flight cannot restore a key.
    with answering.settings_lock(wid):
        with connect() as db:
            db.execute('BEGIN IMMEDIATE')
            membership(db, wid, uid, owner=True)
            if wid == 'demo-workspace':
                # Older development databases may be deleted through the API
                # before the updated seed ever runs. Preserve that deletion.
                from .seed import record_demo_seed
                record_demo_seed(db)
            conversations = [row['id'] for row in db.execute('SELECT id FROM conversations WHERE workspace_id=?', (wid,))]
            # Keep foreign keys enabled. They also reject a worker or other old
            # request attempting to save results after this transaction commits.
            # Use subqueries instead of a variable per child: projects can grow
            # beyond SQLite's bound-parameter limit.
            statements = (
                'DELETE FROM comment_sources WHERE comment_id IN (SELECT c.id FROM comments c JOIN threads t ON t.id=c.thread_id WHERE t.workspace_id=?)',
                'DELETE FROM comments WHERE thread_id IN (SELECT id FROM threads WHERE workspace_id=?)',
                'DELETE FROM thread_updates WHERE thread_id IN (SELECT id FROM threads WHERE workspace_id=?)',
                'DELETE FROM threads WHERE workspace_id=?',
                'DELETE FROM edits WHERE knowledge_id IN (SELECT k.id FROM knowledge k JOIN sessions s ON s.id=k.session_id WHERE s.workspace_id=?)',
                'DELETE FROM knowledge WHERE session_id IN (SELECT id FROM sessions WHERE workspace_id=?)',
                'DELETE FROM jobs WHERE session_id IN (SELECT id FROM sessions WHERE workspace_id=?)',
                'DELETE FROM sessions WHERE workspace_id=?',
                'DELETE FROM conversation_summaries WHERE conversation_id IN (SELECT id FROM conversations WHERE workspace_id=?)',
                'DELETE FROM conversation_messages WHERE conversation_id IN (SELECT id FROM conversations WHERE workspace_id=?)',
                'DELETE FROM conversations WHERE workspace_id=?',
                'DELETE FROM questions WHERE workspace_id=?',
                'DELETE FROM answering_settings WHERE workspace_id=?',
                'DELETE FROM invites WHERE workspace_id=?',
                'DELETE FROM agent_connections WHERE workspace_id=?',
                'DELETE FROM memberships WHERE workspace_id=?',
                'DELETE FROM workspaces WHERE id=?',
            )
            for statement in statements:
                db.execute(statement, (wid,))
        answering.forget(wid)
    for cid in conversations:
        summaries.forget_digest(cid)
    # Follow the existing shared-conversation purge policy after commit; no
    # private source files or other projects are read, rewritten or removed.
    checkpoint()
    return {'id': wid, 'status': 'deleted'}
