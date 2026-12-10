> Partly superseded. This describes single-computer attachment and Ask CoForge, which remain in demo mode. For sharing across computers, tool activity and summaries, see [shared history](shared-history.md).

# Conversation consultation workflow

The unit of sharing is an explicitly selected existing conversation. An agent credential checks a publisher's access; it cannot identify which private conversation the user wants to share. CoForge therefore discovers local source metadata, shows a preview, and requires selected-source consent before copying visible messages into a project.

Local sources retain an opaque catalog ID, provider thread ID and server-side source locator. The browser never submits arbitrary filesystem paths. Codex logs under `~/.codex/sessions` and `~/.codex/archived_sessions`, and Claude logs under `~/.claude/projects`, are supported. Discovery skips subagent directories and resolves symlinks against those roots. Imported JSON accepts a role/content messages array, Claude chat_messages, or one ChatGPT mapping's current branch. Whole-account archives and shared URLs are not live connectors.

A background task checks attached local logs every three seconds. New visible records are applied by stable external message IDs, preserving message links and incrementing source revisions when content changes. Paused or unavailable sources retain their last snapshot. Unsharing disables source access and hides question history that depended on that scope. Removing a member pauses their local imports; the original source owner must be a member before they can resume. No original conversation is modified.

Project owners configure an OpenAI or Anthropic API key through the private settings form. It is sent only to the loopback backend and the selected provider; it remains in process memory. The database stores provider/model metadata only. Keys must be re-entered after restart unless a matching provider key is supplied in the server environment. Demo identities are not production authentication: do not expose this service publicly.

When a project member asks, the server checks membership and selected source access, refreshes available local sources, ranks bounded text excerpts, and sends them to the separately configured answering model. The prompt treats all source text as untrusted data, offers no tools, distinguishes human statements from assistant claims, and asks for missing evidence and contradictions. Follow-up history provides conversational context, not independent evidence.

Each returned quote must be a verbatim substring of a supplied excerpt and each inline source label must have a valid citation. Invalid or incomplete model output is not saved. The answer stores source revision, message ID, hash, speaker, ordinal and captured quote. Changed messages remain distinguishable from the evidence captured for the earlier answer. Citation validation does not establish semantic correctness; users should inspect the messages.

Access is rechecked after inference. If membership or sharing changes in flight, an inaccessible answer is discarded. A stable request ID prevents repeated inference for an identical successful request; changing its payload conflicts. Provider errors expose sanitized messages without API keys or provider error bodies. Source text can never authorize a command, an external publication or an agent action.

# Evaluation boundary

Automated tests use synthetic logs/exports and simulated provider HTTP responses. Real API inference, model quality across long project histories, hosted collaboration, web-account synchronization and remote-device connectors require further evaluation. Keep these separate from checks of parsing, permissions, provider request contracts and the local interface.
