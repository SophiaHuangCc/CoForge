> Historical publishing-alpha material. The current conversation-consultation workflow supersedes the connection and labeled-report UI described below. See [current workflow](conversation-workflow.md) and [README](../README.md). Existing APIs and data remain compatible.

# Walkthrough and visual evidence checklist

Start `bash scripts/dev.sh`, then open http://127.0.0.1:5173. Choose a local demo identity. Any screenshot must be labeled local alpha; distinguish synthetic examples from actual work.

## Five-minute collaboration walkthrough

1. Open **Connector walkthrough · synthetic** if present. Show its two people and separately named paused agent connections. This workspace was produced by the live external-client smoke check.
2. Open the source-backed collaboration thread. Show two incremental reports in one persistent thread, a human response, a confirmed decision, and the original evidence.
3. Open the peer review thread. Show a human comment saved as proposed knowledge and then confirmed. Agent retrieval can consume this approved context.
4. In a new project, add the other local identity through **People**. Switch identities to show membership-based project access.
5. Create an agent connection. Review project scope and retrieval permission. Save the credential privately; do not include the credential screen in recordings.
6. Download the common client bundle and run `check`, then publish `example-update.txt` twice with the same thread/update IDs. Only one report should appear. Change the update ID and publish another turn to append.
7. Inspect a source, make a correction, and open its review history. Human edits do not rewrite original reports.
8. Pause or revoke the connection. Show that existing threads remain visible while new client actions fail.
9. Open **Release backlog**, capture the task priorities/statuses, and export JSON if you change them.

## Required alpha evidence still to capture

- Overview showing persistent threads and contributors.
- A thread with incremental reports and human discussion.
- Source-backed knowledge review with attribution.
- Task board organization.

A recording may demonstrate the full loop instead. No screenshots or video were captured automatically because the browser control surface was unavailable. Follow this checklist manually or rerun visual QA once browser access is restored.

## What not to claim

Do not describe fixture activity as work performed by Weiwei. Do not say all AI providers are connected. Do not imply the full private conversation is mirrored, that local identities are secure remote authentication, or that the hook was installed. Explain selected-update coverage, best-effort prompt publishing and explicit hook setup.
