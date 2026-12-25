---
status: active
tags: [statement]
---
# live-root-must-return-password-page

After each publish, `https://malstar-toolkit.apps.grok.bot/` must return HTTP 200 and the shared password page. A `500` or a missing password page means the update is not done, even if the publish card says the build finished.

## Concepts
- [[Published app updates]]

## Source
- [[Session: Published app update workflow]]
