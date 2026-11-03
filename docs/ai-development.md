> Historical publishing-alpha material. The current conversation-consultation workflow supersedes the connection and labeled-report UI described below. See [current workflow](conversation-workflow.md) and [README](../README.md). Existing APIs and data remain compatible.

# AI-assisted development notes

## Actual tool usage in this implementation

Codex read the supplied PDF text, derived the local alpha scope, generated implementation files, created tests, ran them, built the UI, and drafted the backlog and handoff documentation. This record describes this session, not unobserved work by either teammate.

User instruction (excerpt): “create the workspace and do the initial version of it. also the proposal and tech spec is attached”.

Implementation constraints translated from the documents:
- Preserve transcripts separately and retain evidence with each item.
- Separate API ingestion from background extraction.
- Distinguish proposed and confirmed decisions.
- Check membership at private resource boundaries.
- Provide mock extraction without API costs.

## Observed challenges and changes

- Python packages were not initially installed; network downloads required sandbox escalation.
- Node existed in the course workspace but was not in PATH. The launcher now detects it.
- Dependency audit flagged the initially selected Vite release; the pinned version was updated to 6.4.5, with zero reported npm vulnerabilities after installation.
- The first seed run exposed a missing SQL parameter. It was corrected before creating the fixtures.
- TypeScript caught a JSX handler delimiter error. It was corrected before the successful build.
- Port 8000 was already occupied by another application. This project uses API port 8010 and leaves the existing process alone.
- Browser host access was unavailable, and native-app access was slow. Automated tests and build results do not substitute for full visual/browser verification.

## Team follow-up

Add your own prompt examples, what you changed, review findings and actual experience. Do not use this file as evidence that Claude Code was used; it was not used in this implementation. Claude Code appears only as a synthetic fixture source label and a proposed future tool.

## Connected-workspace refinement

The user clarified that the product should resemble a shared working space for humans and their existing agents, with ongoing connected threads. The implementation was revised accordingly: common publishing/retrieval tools, persistent thread updates, human comments/decisions, scoped connections and explicit synchronization coverage. Public conversation links were deprioritized.

Evaluation led to changes rather than only status reports: separate human/agent privileges; per-thread retry identity; private offline outbox; worker exclusion/recovery; dialog focus preservation; and non-overlapping polling. The resulting tests verify behavior and limits, while the documentation distinguishes actual external-client checks from unverified provider installations and unavailable visual QA.
