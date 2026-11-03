# Shared Context · connected collaboration alpha

A project workspace for humans and the coding agents they already use. Agents publish ongoing work into persistent threads; people discuss it, preserve source-backed insights and decide what becomes shared knowledge. Other connected agents can retrieve that confirmed context before their next task.

**This is a local alpha.** It uses two selectable demo identities, SQLite, a separate background worker, and deterministic labeled extraction. It is not a publicly deployed service and does not automatically connect every AI provider.

## Open and run

Open [shared-context.code-workspace](shared-context.code-workspace) in VS Code, then **Terminal → Run Task → Start local demo**.

Or, from this project folder:

```bash
bash scripts/dev.sh
```

- App: http://127.0.0.1:5173
- Backlog: http://127.0.0.1:5173/backlog.html
- API documentation: http://127.0.0.1:8010/docs
- Stop all services with Ctrl+C in the launcher terminal.

Dependencies are installed on this machine. On a fresh macOS/Linux machine, install Python 3.12+ and Node 22, run `bash scripts/setup.sh`, then `bash scripts/dev.sh`. The launcher also detects the course workspace's existing Node installation.

## The main workflow

1. Select **Sophia** or **Weiwei** as a local demo identity. This is a demo selector, not production sign-in.
2. Open **Shared Context** to inspect paused synthetic example threads, or **Connector walkthrough · synthetic** to review the live integration-check example if present.
3. Create your own project. In **People**, add the other local identity as a member.
4. Select **Connect an agent**, save its private project-scoped credential, and download the portable client bundle.
5. Give the client or MCP tools to an existing tool-capable agent. Run its check and publish a selected completed-turn update. New turns append to the same thread.
6. Open that thread, comment as a human, inspect source evidence, and confirm or correct knowledge. Human comments can also be saved as proposed project context.
7. Let another connected agent retrieve only the human-confirmed context it is allowed to read.
8. Pause or revoke a connection when needed. The historical thread remains available.

The frontend checks for updates every three seconds. That refresh interval does not make a disconnected agent publish automatically. See [Connect agents](docs/connect-agents.md) for common-client instructions, optional MCP configuration, the opt-in Claude Code hook and the private offline outbox.

## What works

- Project membership with two distinct local human identities, owner checks and member removal that revokes their agent access.
- Per-person, project-scoped, hashed agent credentials; publish-only or publish-and-read access; pause/resume/revoke.
- Persistent agent threads, incremental updates, exact retry deduplication scoped to each thread, and safe simultaneous publication.
- Human discussions, comments, resolve/reopen status, and source-backed proposals from human comments. Resolution stays under human control; new reports do not silently reopen a thread.
- Source viewing, proposed/confirmed/dismissed knowledge, corrections with stale-edit conflict protection, and attributed review history.
- Common Python publishing/retrieval client and a narrow stdio MCP tool adapter.
- Selected-project Claude Code completed-turn hook adapter (tested with synthetic events; not installed in your agent).
- Optional private outbox for offline reports; explicit flush and retry on the next publication.
- Durable background jobs, failed extraction retry, interrupted-job recovery, and a single-worker lock.
- Manual snapshot imports as a secondary fallback, without any claim of live-link synchronization.

## Explicit limits

Human authentication is a local demo, not Supabase. Cross-computer access needs a hosted HTTPS service and real authentication. The backend and dev frontend bind to loopback only.

No LLM API credentials were available, so extraction remains deterministic: lines beginning `Goal:`, `Decision:`, `Discovery:`, `Assumption:` or `Question:` become proposals. The connected agent may write those labels itself; this app does not incur model API costs. Unlabeled updates remain visible even when they yield no structured items.

Published updates are selected context, not necessarily the complete conversation in the original coding tool. Evidence verifies received content, not the truth of a model's claims. Prompt-driven publishing is best effort; the optional hook must be explicitly configured and validated for your agent version.

The task board is local to the browser, not a synchronized external tracker. Browser automation was unavailable during the build, so automated UI interaction tests do not establish visual layout correctness. Required screenshots/video remain to be captured. Production retention, deletion, Supabase/PostgreSQL, remote invitations, provider-wide compatibility and deployment are backlog work.

## Checks

```bash
bash scripts/check.sh
```

This runs backend tests, UI interaction tests, a strict TypeScript check and the frontend build. For the live integration demonstration, start the app, then run:

```bash
.venv/bin/python scripts/smoke_collaboration.py
```

It uses two real external client processes against the local service, with explicitly synthetic interactions. It leaves a labeled demo workspace and writes a credential-free record to `docs/evidence/live-collaboration.json`. The installed Claude Code 2.1.293 CLI also passed a separate isolated MCP handshake check; no model or actual user configuration was used. Neither check establishes automatic reporting from a real coding session.

## Structure

```text
frontend/src/         React project/thread, knowledge, connection and people UI
frontend/tests/       User interaction and dialog-focus tests
backend/app/auth.py   Demo human identities and scoped agent authentication
backend/app/main.py   Original snapshot/knowledge API
backend/app/collaboration.py  Connected threads, comments, clients and retrieval API
backend/app/db.py     Persistent schema and backward-compatible migration
backend/app/worker.py Separate durable extraction processor
clients/              Portable CLI, stdio MCP adapter and private outbox
scripts/              Setup, launcher, checks and live collaboration smoke check
docs/                 Requirements, development log, evidence, backlog and handoff
```

Runtime databases, backups, credentials, outboxes and dependencies are ignored by Git. The API and worker must use the same absolute `DATABASE_PATH`; the launcher sets it. Only one background worker per database is supported. Existing alpha transcripts and reviews are preserved by migration. The seed is idempotent and identifies examples as synthetic.

See [validation](docs/validation.md), [requirements](docs/requirements.md), [development log](docs/development-log.md), and the [alpha submission draft](docs/alpha-release.md). No remote repository has been published and nothing has been submitted for the course.
