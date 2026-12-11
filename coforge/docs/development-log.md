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

## Final project delivery

The [final project evidence](final-project-evidence.md) records the four demo features, design choices, AI-assisted development, and how to verify and release a change. Keep supporting run links and review findings with the pull request.

## One-paste chat sharing

- The project issues a short-lived setup code. The installer gives the assistant read-only project access and starts a separate per-user sharing helper. macOS uses launchd, and Linux uses user systemd. SQLite stores each account’s private chat catalog and only publishes a transcript after its owner picks Share.
- Rehearsal on macOS used a temporary home, a spare project folder and generated Codex and Claude Code logs. After the setup program exited, each background helper listed only its own eligible chat. The other account could read the selected chat, receive new messages with auto-sync on and fetch a manual update after it was turned off.


## Per-chat project controls

- Each shared chat has an unlink icon under Download. Confirmation names the chat and project. Removing a chat immediately excludes it from shared history, exports and AI inputs. The computer keeps syncing the other selected chats.
- A three-chat browser rehearsal on one paired device verified cancellation, removal of two chats, continued updates for the third, and reconnection from the picker.

## New user sign-up

- Both sign-up forms now accept a name, email and password. This replaces the earlier server-code requirement. A new account starts with an empty Projects page. Registering from a project invitation grants membership in that project in the same request.
- The release browser tests cover public registration and invited registration against temporary SQLite and check that unrelated projects stay private.
