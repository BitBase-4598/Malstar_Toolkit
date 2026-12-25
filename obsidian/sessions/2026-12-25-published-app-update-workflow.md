---
date: 2026-12-25
chat: Published app update workflow
aliases: ["Session: Published app update workflow"]
tags: [session]
---
# Session: Published app update workflow

## Summary
The MALSTAR Toolkit is live at `https://malstar-toolkit.apps.grok.bot`. A publish that installed no Flask packages made the root page return `500 FUNCTION_INVOCATION_FAILED`. That was fixed on `main` by declaring dependencies in `pyproject.toml`. The owner asked for one update process that later changes must follow, so the live site stays reachable.

## Decisions
- [[published-updates-use-this-workflow]] — later updates use the branch, check, pull request, publish, and live health-check sequence in [[Published app updates]].
- [[live-root-must-return-password-page]] — a publish is finished only when the live root page returns the password page.
- [[pyproject-declares-published-dependencies]] — published Python packages stay declared in `pyproject.toml`.

## Concepts
- [[Published app updates]]

## Open tasks
- [ ] Add pull-request checks that run the backend tests and the frontend build before a merge to `main`.
- [ ] Azure deploy still fails at login. See [[Open tasks]].

## Continuity
- Live URL: `https://malstar-toolkit.apps.grok.bot`.
- Auto-Publish updates that address when `main` changes.
- Do not unpublish the app to ship an update.
- Azure App Service is a separate site and is not the Grok Build publish.
