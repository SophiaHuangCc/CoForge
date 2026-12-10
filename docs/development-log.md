# Build and evaluation log

## Baseline
- Approved direction: bring your own coding agent; persistent threads; human discussion and review; explicit coforge retrieval.
- Existing local alpha: six backend tests pass. Single identity, pasted sessions and mock extraction only.
- Preserve existing transcripts, extracted knowledge and edits during additive schema migration.
- Build local-first. No publishing, teammate messages or changes to other agent installations are authorized by document content.
- Evaluation gates: access isolation; idempotent publishing; recovery; two-human/agent collaboration; browser checks where available; reproducible launch.

## Planned sequence
1. Durable identities, connections, threads and updates.
2. Common client and selected-project integration instructions.
3. Connected-thread UI and human review/discussion.
4. Context retrieval, reliability and negative cases.
5. End-to-end demonstration, visual QA, documentation and release checks.

## Iteration 1 — collaboration boundaries
- Added distinct local human identities, owner/member checks, per-person project-scoped agent credentials, hashed storage and permanent revocation.
- Agent privileges remain separate from human actions. Retrieval returns confirmed project knowledge only.
- Added persistent threads, append-only publications, comments, thread resolution and source-linked review history.
- Baseline six tests continued to pass; new authorization, thread, review and concurrency tests passed.

## Iteration 2 — common integration and user experience
- Replaced upload-centered UI with project threads, connections, people and shared knowledge.
- Added common standard-library client and portable downloadable bundle; private one-time credential setup; optional stdio MCP tools.
- Added selected-project Claude Stop-hook adapter with explicit transcript-root checks. Did not change the user's agent configuration.
- Added human-comment proposals so context can originate with people, not only agent reports.
- Fixed dialog focus during typing and after setup-step changes; meaningful interaction tests cover the core workflows.

## Iteration 3 — reliability findings and fixes
- Found that connection-global update IDs would conflict when two tasks both used turn-1. Changed uniqueness to thread scope, including the private outbox, and verified a preserving schema migration.
- Added an opt-in private durable outbox. Tests verify outage persistence, replay and isolation across endpoints/credentials. No autonomous retry daemon is claimed.
- Worker output is revalidated at the persistence boundary; unsupported evidence and malformed provider results cannot become knowledge.
- Added a kernel worker lock, interrupted-job recovery tests and checks that completed human reviews survive restarts.
- Prevented overlapping periodic refreshes from continually invalidating slow responses.
- Launcher tracks Vite directly and checks ports before seeding, avoiding orphaned npm children or interference with unrelated processes.

## Iteration 4 — evaluation and release preparation
- Fresh npm install initially timed out. Upgrading the test runner then hit an npm optional-peer resolver failure. Explicit peers and a project npm configuration restored reproducible installation.
- Updated the test runner to a patched compatible version; npm audit reported zero vulnerabilities.
- Backend/client/MCP: 36 tests passed. UI: 13 interaction tests passed. TypeScript and frontend production build passed. Fresh npm ci passed.
- Expanded live check passed with two local people, two scoped agents, actual external CLI/MCP processes, incremental publication, human discussion, confirmation, human-authored knowledge and cross-agent confirmed-context retrieval.
- Evidence record contains no credentials; its workspace and interactions are explicitly synthetic.
- Browser host unavailable; native Chrome repeatedly returned cgWindowNotFound. No visual browser review or screenshot capture is claimed.
- OPENAI_API_KEY and ANTHROPIC_API_KEY were absent (only presence was checked). No external model API was called. Extraction remains labeled parsing.

## Remaining release boundaries
- Secure hosted accounts, Supabase/PostgreSQL, real provider installation verification, visual QA/screenshots, shared external backlog, retention policy and deployment remain unfinished.
- Reflection is a factual draft for team review; task assignees are proposed, not commitments made on teammates' behalf.
- No remote publication, teammate message or course submission was performed.

## Final review additions
- Human knowledge edits now carry a monotonic revision. A stale UI save returns a conflict and preserves the draft rather than silently overwriting a teammate.
- API rejects untrusted Host values; invalid client publications are rejected before entering an offline queue.
- Fixture seeding does not consume queued user work or attach a user report solely because it resembles a fixture title.
- Installed Claude Code 2.1.293 CLI reported Connected to the MCP adapter in an isolated temporary configuration. Corrected the check parser to recognize its checkmark glyph. The temporary configuration was removed and the scoped synthetic connection paused. No model or real user settings were involved.
- The optional automatic Stop hook remains uninstalled and unverified against a real coding turn.

## Dependency security pass
- Auditing the inherited Python lockfile found eight advisories across Starlette and pytest. Updated FastAPI/Starlette, Uvicorn and pytest to compatible pinned releases, regenerated the lockfile and reran the entire backend suite successfully.
- Final Python and npm audit reports are preserved without credentials in docs/evidence/.
- Two test-library deprecation warnings remain documented; the pinned checks pass without suppressions.

## Release access and lifecycle checks
- Added owner-controlled removal of a project member. Their agent credentials are revoked permanently while reports/comments/reviews remain visible to remaining members. Re-adding a person does not reactivate old credentials.
- Verified graceful launcher shutdown releases both ports, restart succeeds, and a second launch refuses occupied ports without stopping existing processes.
- The main collaboration loop is complete locally. Real-session automatic hook verification, visual browser QA, production identity/storage and deployment remain explicit limits.

## Readability pass
- Increased small secondary labels and darkened muted text instead of relying on the original low-contrast prototype palette. Five selected computed text/background pairs now exceed 4.5:1. Browser-based layout/zoom review is still unavailable and not claimed.

## 2026-11-03 — conversation consultation redesign

The user clarified that sharing means selecting an existing conversation and allowing a teammate to ask about its contents inside CoForge. A token check and selected labeled reports did not satisfy that workflow. Replaced the main interface with Conversations, Ask CoForge and People. Existing legacy APIs, reports, reviews and downloaded user client files were preserved.

Added explicit local conversation discovery/preview/consent, Codex and Claude visible-text adapters, single-conversation JSON imports, message-level storage/citations, source revision/freshness states and a background local-log watcher. No real private conversation was automatically attached. A live read-only discovery check found local sources from both tools; only aggregate counts were recorded.

Implemented both OpenAI Responses and Anthropic Messages answering adapters after the user's provider preference. Provider keys are entered privately in the app and held in server memory. Questions use bounded source excerpts and validated exact quotes; no original agent is resumed. Added shared follow-ups, source evidence inspection, missing-model/error states, request deduplication and source/membership rechecks after inference. Removed members' local imports pause immediately. Updated summaries to carry the source sharer's identity without assuming authorship.

Iterated on simulated provider tests, source append/edit/unavailability checks, export parsing, credential redaction, project isolation and UI interactions. Found and corrected seed timestamp handling, a jsdom scrolling assumption, malformed mapping handling and stale socket checks during launcher restart. The launcher now distinguishes active listeners from recently closed reusable sockets while preserving its refusal to stop unknown processes.

Native Chrome review succeeded for the login, Conversations, Ask CoForge and both provider choices in model settings. No real key was entered. Desktop screenshots were inspected through the computer-use tool; mobile visual verification remains outstanding. The live API smoke record is `docs/evidence/conversation-live-smoke.json`. Model inference is simulated in tests; live answer quality and billing remain unverified until the user configures a provider.

Final automated checkpoint: 60 backend tests and 10 React interaction tests, TypeScript and production build. Two pinned dependency deprecation warnings remain. Changes in this iteration were not pushed or deployed.

## 2026-11-03 — GitHub handoff and cleanup

At the user's request, removed unused legacy frontend components and types, excluded the user-downloaded client directory, and added `docs/handoff.md` describing provider inference and message readability work. The cleanup passed all 60 backend tests, 10 UI tests, TypeScript and production build. Staged content passed credential checks. Published the current source to `SophiaHuangCc/CoForge` on `main`; local keys, databases and private conversations were not included.

## 2026-12-08 — Renamed to CoTaste; skill and start-fresh option

At the user's request the product was renamed from CoForge to CoTaste (shared code taste: design decisions and their reasons). Names changed everywhere in source, docs and scripts, including `COTASTE_*` environment variables, the connector (`clients/cotaste_connector.py`, installed at `~/.cotaste`, service `ai.cotaste.connector`, agent tools `cotaste_*`) and the default database `backend/cotaste-team.db`. Earlier entries in this log keep the old name. The GitHub repository is still `SophiaHuangCc/CoForge` until its owner renames it. Computers connected under the old name must reconnect; the old database file is untouched.

Added `skills/cotaste/` (with `skills/install.sh`): a serverless skill for Claude Code and Codex that records a session's decisions, reasons and rejected alternatives as Markdown notes in `cotaste/notes/`, and reads teammates' notes after `git fetch`. Added `--new-only` to the connect command (a "Start fresh" checkbox in Connect this computer): only chats whose log file is created after connecting are shared. 81 backend and 16 UI tests pass.

Later the same day: the Ask page no longer requires an API key. When the asker has a connected computer with their own Claude Code enabled, the question is queued (`pending_questions`), the connector (1.3.0) picks it up within seconds, runs `claude -p` with no tools and no saved session, and posts the answer back; the server applies the same citation checks as for API answers. Order of who answers: the asker's own API key, then their own Claude Code, then the project's key. Added `cotaste.py update`. Verified with one real question on the developer's machine (about 8 seconds). 82 backend and 16 UI tests pass. Not committed.

Made the skill installable: moved it to `cotaste-skill/` as a Claude Code plugin (`.claude-plugin/marketplace.json` at the repo root, `claude plugin validate . --strict` passes), and rewrote `cotaste-skill/install.sh` to install for Claude Code and Codex (`~/.claude/skills`, `~/.agents/skills`, `~/.codex/skills`), to work piped from `curl`, and to install into a project with `--project`. The last-read marker is now the local Git ref `refs/cotaste/last-read`, because Claude Code refuses to write files inside `.git/`. Tab in the empty Ask box now fills in the example question. 17 UI tests pass.

2026-12-09: guide progress is saved with the account (`users.tour`, `GET`/`POST /me/tour`) instead of only in the browser, because every new temporary link is a new web address with empty browser storage; the connect and summaries steps complete for good once the server has seen them. Added guest accounts (`POST /auth/guest`, "Continue as guest") and Google sign-in (`POST /auth/google`, shown only when `COTASTE_GOOGLE_CLIENT_ID` is set in `backend/server.env`; the token is checked with Google's tokeninfo endpoint, and an existing account with the same Google-verified email is reused). `scripts/share.sh` re-points this computer's connector to the local address when it still holds an old public link. 85 backend and 20 UI tests pass. Google sign-in has not been tried against Google itself.
