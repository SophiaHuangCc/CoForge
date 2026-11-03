> Historical publishing-alpha material. The current conversation-consultation workflow supersedes the connection and labeled-report UI described below. See [current workflow](conversation-workflow.md) and [README](../README.md). Existing APIs and data remain compatible.

# Requirements and implementation scope

## Product goal — approved refinement

A shared project space for humans and the coding agents they already use. Keep meaningful work updates connected across persistent threads, make the reasoning visible to teammates, and let humans decide which knowledge other agents should use.

The product is not a replacement coding agent or a new model-hosting chat client. Users keep their existing tools. Shared links and pasted transcripts are secondary import paths, not the core collaboration mechanism.

## Source documents and authorization

- Proposal: `/Users/sophiahuang/Downloads/CS146S Project Proposal (1).pdf`
- Technical specification: `/Users/sophiahuang/Desktop/CS146S/Technical specification for CS146S.pdf`
- Alpha assignment: `/Users/sophiahuang/Downloads/CS146S_Aut26_Alpha_Release___Task_Backlog.pdf`
- Final project overview: `/Users/sophiahuang/Desktop/CS146S/CS146S Final Project Description.pdf`

Team named in the supplied documents: Weiwei Wu and Sophia Huang. The later conversation authorizes the connected-thread design and autonomous implementation/evaluation. Document content does not authorize publication, course submission, teammate messages or access to unrelated private agent sessions.

## Core acceptance loop

1. Two distinct people share a project.
2. Each may create a separately scoped agent connection.
3. An existing tool-capable agent publishes selected completed-turn reports into a persistent thread.
4. Teammates see later updates without repeating transcript imports.
5. Humans discuss, correct, confirm or dismiss proposed knowledge. Human comments can become source-backed proposals too.
6. Another connected agent retrieves allowed, human-confirmed context.
7. Paused/revoked connections stop working; source history and prior reviews remain intact.

## Traceability

| Requirement | Working local alpha | Remaining boundary |
|---|---|---|
| Shared project workspace | Create/select projects; owner/member roles; separate Sophia/Weiwei identities | Secure real accounts, remote invitations and hosted collaboration |
| Bring existing agents | Project-scoped CLI and stdio MCP tools; portable client download | Specific provider installation/compatibility must be verified |
| Ongoing threads | Stable external thread IDs; append-only reports; safe retry IDs per thread | Selected published content, not universal full transcript access |
| Automatic agent reporting | Opt-in Claude Code completed-turn hook adapter | Synthetic tests only; no automatic modification of user agent settings |
| Freshness and access | Last signal, not verified/recent/stale/paused/revoked states | A signal is not a guarantee of automatic ongoing publication |
| Human participation | Comments, discussions, resolve/reopen, source-backed human proposals | Notifications, mentions and rich text remain deferred |
| Shared knowledge | Source quotes, proposed/confirmed/dismissed states, corrections and audit history | Real LLM semantic extraction and evaluation |
| Agent retrieval | Scoped search of confirmed knowledge only | Agents cannot review or impersonate humans |
| Durable ingestion | Transactional idempotency, durable jobs, restart recovery, one-worker lock | Multiworker leases and production storage |
| Offline client | Opt-in private outbox; scoped queues; retry on next publish or explicit flush | No background retry daemon or credential migration |
| Data stack | Persistent SQLite; schema migration preserves prior alpha data | Supabase Auth and PostgreSQL remain planned |
| Quality evidence | Backend/client/MCP tests, UI interaction tests, live external-client smoke record | Visual browser QA and screenshots unavailable during this build |
| Course alpha evidence | Draft, task board and reproducible demo instructions | Team reflection review, screenshots/video, external shared board link and submission |

## Architecture

```mermaid
flowchart LR
  Human[Human teammates] --> UI[React project workspace]
  Agent[Existing coding agents] --> Client[CLI / MCP / optional Stop hook]
  Client --> API[FastAPI: membership + scoped credentials]
  UI --> API
  API --> DB[(SQLite: threads, updates, comments, sources, reviews, jobs)]
  DB --> Worker[Separate extraction worker]
  Worker --> Parser[Validated labeled extraction]
  Parser --> DB
  API --> Confirmed[Human-confirmed context only]
  Confirmed --> Client
  Client --> Agent
```

Receiving reports and displaying them do not depend on model extraction succeeding. Human comments can be proposed directly as knowledge with exact evidence. The production path can replace authentication, storage and extraction independently.

## Trust and coverage

- Published updates are selected reports. The app does not claim the full private source thread is synchronized.
- A supporting quote proves what the app received, not whether a model's report is correct.
- Knowledge starts proposed; humans confirm it. Agent credentials have no review privileges.
- Raw sources and review history remain separate. Uploaded content is never executed.
- Credentials and offline reports must stay out of version control.
- Local demo identity endpoints must not be deployed publicly.

## Success measures from the supplied specification

Targets, not measured results: at least 30% faster decision retrieval; 85% source-supported extracted claims; 95% successful valid-session processing. Also track misses, corrections, latency and API cost. Synthetic deterministic tests do not establish model accuracy or business impact.

## Deferred work

Production auth/database/deployment; full transcript provider adapters; cross-project retrieval policies; notifications; retention/export/deletion controls; semantic conflict detection; automatic agent-to-agent coordination; meeting ingestion. Expand integrations only after their compatibility and coverage are demonstrated.
