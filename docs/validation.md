# Validation and release limits

## Current conversation-consultation iteration

`bash scripts/check.sh` runs the backend suite, React interaction tests, strict TypeScript and the Vite production build. Synthetic tests cover:

- Explicit selected-thread attachment and consent, preview redaction, excluded system/tool/reasoning content, source path constraints and supported exports.
- Appending messages without duplicates, revision changes, pause/resume, unavailable-source preservation, and membership removal stopping source imports.
- Project-scoped source access, owner-only model setup, keys excluded from database/API responses, safe request-validation errors and no fake answer when a model is missing.
- OpenAI Responses and Anthropic Messages request contracts through simulated HTTP transports; exact citation checks, provider failures, request deduplication, follow-ups, stale evidence and source withdrawal during inference.
- React conversation selection, preview/consent, both provider choices with private key entry, asking and inspecting citations, follow-ups, unsharing, identity changes, error retention, dialog focus and hostile text rendering.

The original backend publishing/client/worker tests remain to protect stored legacy data and compatible APIs. Two dependency deprecation warnings remain (Starlette HTTPX compatibility and an AnyIO alias); no failures or warnings are suppressed.

## Live review

The local services were restarted successfully on ports 5173 and 8010. Native Chrome access worked in this iteration, although the browser extension host was unavailable. Conversations and Ask CoTaste were reviewed using accessibility trees and screenshots on the desktop. Source preview/import behavior, model settings and additional screens are checked as described in the development log. This is not a mobile-width visual audit or a full accessibility assessment.

Model APIs have not been invoked with a real key. Provider tests simulate HTTP responses; they establish request/validation behavior, not live model availability, billing, answer quality or retrieval recall. The user will configure either provider privately in the app. No actual private user conversation was automatically attached for testing.

## Earlier evidence

`docs/evidence/live-collaboration.json` and `claude-mcp-compatibility.json` record earlier synthetic publishing/MCP checks. They do not validate the new consultation workflow or universal synchronization. Earlier dependency audit records also remain historical artifacts; they were not rerun in this iteration.

## Production limits

Authentication uses two local demo identities. Remote access, hosted accounts, device-specific connectors, production retention/deletion and deployment remain unfinished. Local logs and exports exclude non-text context and hidden reasoning. The retrieval budget can omit relevant evidence, and exact quote validation cannot prove a generated interpretation is correct.

The specification's retrieval-improvement and supported-claim targets have not been measured with real users or live models. Passing synthetic tests does not establish them. Source code is published to the CoTaste GitHub repository. No deployment or course submission was performed.
