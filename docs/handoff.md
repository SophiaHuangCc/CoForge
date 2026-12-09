# Partner handoff

The current app shares specific existing conversations and answers teammate questions about them. Start from the repository root with `bash scripts/dev.sh`, then open http://127.0.0.1:5173. On a fresh machine, install Python 3.12+ and Node 22 and run `bash scripts/setup.sh` first. Run `bash scripts/check.sh` before committing changes.

## Current implementation

- Conversations: discover local Codex/Claude logs, preview and explicitly attach a selected thread; watch for visible-message updates or import one JSON snapshot.
- Ask CoTaste: separate OpenAI or Anthropic model API, scoped source retrieval, exact-quote citations and shared follow-up history.
- People: local demo membership and identity switching. Removing a source owner pauses their imports.
- Keys remain in backend memory; project/source/answer data is in SQLite. Original agent conversations are never modified.
- Legacy publishing APIs remain for compatibility. Their old UI components and unused frontend types were removed. The downloaded `cotaste-client/` directory is local-only; maintained client source is `clients/`.

## Next work

1. **Diagnose actual provider inference.** The user reported that an OpenAI key connected but asking failed. The screenshot could not be read, so the exact error is unconfirmed. Current setup only lists models and validates a selected ID; it does not prove generation, billing/credits or structured-output compatibility. Inspect the actual error code privately. Distinguish quota/credit errors, rate limits, permissions and unsupported model/request errors. Do not print keys or full provider error bodies. Add a deliberate generation test and clearer setup status if useful; any test inference can incur API charges.
2. **Improve conversation readability.** Message bodies currently render as verbatim text in a `pre` element. The user reported unreadable/raw-looking content; whether this is Markdown, IDE metadata or another shape remains unconfirmed. Reproduce on an explicitly selected source. Add safe formatting and separate presentation metadata from message text while preserving original evidence and citation hashes. Never render source HTML unsanitized.
3. **Evaluate real answers.** Existing provider tests simulate HTTP. Verify real compatible models, retrieval coverage, conflicting sources, attribution, latency and cost with authorized sources. Do not automatically attach private logs.
4. **Remote collaboration.** Authentication is still a local identity selector. Hosted identities, invitations, per-device selected-source connectors and deployment are unfinished. Keep current services loopback-only.

## Validation at handoff

60 backend tests, 10 React interaction tests, TypeScript and production build passed before cleanup; rerun checks for current evidence. Native Chrome desktop review and local API discovery succeeded. No live provider inference or mobile visual audit is claimed. Earlier evidence files remain explicitly historical.

The `.env`, runtime databases, API keys, dependencies and user-downloaded client are excluded from Git. A clone will not contain the user's attached private conversations, runtime keys or local project database. Provider keys must be configured privately in the running app.
