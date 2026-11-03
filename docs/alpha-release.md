> Historical publishing-alpha material. The current conversation-consultation workflow supersedes the connection and labeled-report UI described below. See [current workflow](conversation-workflow.md) and [README](../README.md). Existing APIs and data remain compatible.

# Alpha release & task backlog — team-review draft

**Project:** CoForge for AI-Assisted Software Development

**Team:** Weiwei Wu and Sophia Huang

**Assignment deadline:** November 5, 11:59 p.m.

## Early working demo

The alpha is a project workspace for human teammates and the coding agents they already use. Instead of making users repeatedly upload full transcripts, agents can publish selected updates through a common Python client or MCP tool interface. New reports append to a persistent thread. Humans can discuss the work, inspect evidence, correct knowledge, confirm decisions and resolve discussions. Approved context can then be retrieved by another connected agent.

Connections have separate project-scoped credentials, optional confirmed-context retrieval access, last-signal indicators, and pause/revocation controls. Identical update retries are deduplicated within each thread. A separate worker handles extraction; original reports remain visible when extraction fails. An optional private outbox preserves unsent reports for retry. Human comments can also become source-backed knowledge proposals, so useful context does not have to originate with an agent.

**Working locally:** project membership using two demo identities; connected threads; common-client/MCP publication and retrieval; human discussion/review; source inspection; audit history; durable jobs/recovery; credential controls; optional outbox; snapshot fallback. The live integration check uses real external client processes and explicitly synthetic content. Its record is `docs/evidence/live-collaboration.json`.

**Incomplete or substituted:** local identities replace production authentication, SQLite replaces PostgreSQL, and a labeled deterministic parser replaces app-side LLM extraction. A Claude Code completed-turn hook adapter exists and has synthetic tests, but no real agent hook was installed. Provider-wide synchronization and hosted cross-computer access are not implemented. Browser layout verification was unavailable.

**Demo evidence:** insert screenshots or a short recording following `docs/demo-checklist.md`. This draft does not claim visual evidence has been captured.

## Documented backlog

The local Kanban board at `http://127.0.0.1:5173/backlog.html` contains task titles, descriptions, statuses, priorities and proposed owners. Status changes persist in that browser and can be exported as JSON. It is a local planning tool; it has not been published as an external shared tracker.

Near-term priorities are production authentication, PostgreSQL, real provider installation verification, browser end-to-end/visual QA, retention decisions, and deployment. Add screenshots or the chosen shared tracker URL before submission. Task owners are suggestions pending team agreement.

## AI/LLM integration reflection — factual draft

Codex was used to translate the proposal and subsequent product discussion into the architecture, frontend, backend, clients, automated tests, backlog and documentation. The key design refinement was to make persistent human/agent threads central, with transcript imports as a fallback. This preserved the intent of a shared collaboration space rather than creating another coding agent.

Iterative checks identified concrete problems: credential privileges needed to distinguish humans from agents; retries needed to be scoped by thread; reports could be lost during network failures without a durable outbox; worker startup could interfere with another worker; and successful compilation did not prove usable interactions. Tests and implementation were revised around those failures. The frontend dependency resolver also failed during a security update; explicit peers and a patched test runner restored a reproducible install with no reported npm vulnerabilities.

Limits remain: UI interaction tests do not replace visual browser checks, evidence quotes prove only what the app received, and synthetic events do not establish real provider compatibility. The team should add its own actual experience, prompt changes and lessons from using the app. This draft does not claim measured time savings, teammate opinions or Claude Code usage during implementation.

## Before submission

Capture visual evidence, verify at least one real user-agent installation, confirm assignees, review the reflection, publish/link the team backlog, and fit the final document to approximately 1–2 pages. Nothing has been submitted.
