# Validation and release limits

## Automated checks

Run `bash scripts/check.sh` for the current result. At the release checkpoint:

- Backend/client/protocol suite: **36 passing tests**.
- React interaction suite: **13 passing tests** in jsdom.
- Strict TypeScript check and Vite production build: passed.
- Fresh `npm ci` using the lockfile: passed.
- npm dependency audit after patching the test runner: zero reported vulnerabilities.
- Python dependency audit after updating FastAPI/Starlette and pytest: zero reported vulnerabilities. Reports are saved in `docs/evidence/`.

Backend coverage includes two human identities; membership denial across resources; owner-only controls; agent permissions; credential secrecy; pause/revocation; immutable sources; confirmed-only retrieval; idempotent and concurrent publishing; turn IDs scoped per thread; human-authored proposals; extraction failures; unsupported quotes; malformed output; restart recovery; worker exclusion; migration preserving reviews; portable bundle content; hook project/transcript limits; outbox isolation/recovery; stdio MCP lifecycle/validation; stale human-edit conflicts; untrusted Host rejection; and seed preservation of queued user work; and member removal that revokes credentials without deleting history.

UI coverage exercises local sign-in, persistent-thread display, human comments, confirmation, resolution, corrections preserving source evidence, human-comment proposals, one-time credential setup, identity switching, knowledge search, form errors dialog focus, slow polling and hostile text rendering. These are component-level tests with mocked HTTP responses, not a browser layout test.

Knowledge revisions prevent the UI from silently overwriting a newer human correction. Conflicts preserve the draft and offer an explicit reload.

The test dependencies emit two deprecation warnings (HTTPX compatibility and an AnyIO alias). They do not fail the pinned suite; no failures or warnings were suppressed. Runtime Python dependencies are locked in `backend/requirements.lock`; frontend and test dependencies are locked in `frontend/package-lock.json`. The frontend `.npmrc` disables npm's automatic peer expansion after its resolver failed; all test peers used here are explicitly declared and `npm ci` was verified.

## Live integration evidence

`scripts/smoke_collaboration.py` calls the running app through its frontend proxy and uses separate common-client/MCP processes against the API. It demonstrates selected synthetic reports, not fabricated teammate work. The credential-free record is `docs/evidence/live-collaboration.json`.

The check covers two people, separately scoped agents, connection verification, thread append, identical retry, background extraction, human discussion/review, confirmed-context retrieval, human-authored knowledge, evidence inspection, thread resolution and paused connections. It retains a clearly labeled synthetic workspace for review.

## Readability check

Increased secondary text to a 10px floor and darkened muted text. Computed contrast checks for five known text/background pairs pass the 4.5:1 normal-text threshold; see `docs/evidence/text-contrast.json`. This is not a full accessibility audit or a substitute for browser layout/zoom verification.

## Browser and provider verification limits

The browser automation host was unavailable. Native Chrome access repeatedly returned `cgWindowNotFound`. A final inventory recheck did not restore browser access. No successful visual review, mobile-width browser test, screenshot or video capture is claimed.

The common client and MCP adapter were exercised as actual external processes. The Claude Code hook was tested with synthetic transcript events but was not installed into the user's agent configuration. The installed Claude Code 2.1.293 CLI successfully connected to the adapter in an isolated temporary configuration; see `docs/evidence/claude-mcp-compatibility.json`. This did not invoke a model or modify the user’s actual Claude settings. Actual project installation, automatic turn publishing and a model-initiated tool call remain unverified. No agent subscription was invoked or billed by this build.

## Production limits

No Supabase or external LLM credentials were present. Human authentication remains an explicit local identity selector; extraction remains deterministic. PostgreSQL, hosted multiuser access, production session security, retention/deletion policies and real provider extraction quality remain unfinished. Nothing was deployed, pushed to a remote repository or submitted for the course.

The specification's 30% retrieval improvement, 85% supported-claim target and 95% processing target have not been measured with real users or models. Passing synthetic tests does not establish those outcomes.
