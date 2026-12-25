---
tags: [concept]
---
# Published app updates

How to ship a later change to the live MALSTAR Toolkit without leaving the public site down.

## Definition
The live app is the Grok Build publish at `https://malstar-toolkit.apps.grok.bot`. It is public. A signed-out visit shows the shared password page. The host reads `DATABASE_URL` (Postgres) and `ADMIN_PASSWORD`. Future updates follow [[published-updates-use-this-workflow]].

Azure App Service is a separate deploy. Its GitHub Actions job currently fails at Azure login, so an Azure result is not proof that the Grok Build app is healthy. See [[Open tasks]].

## Workflow

### 1. Start from current main
Fetch `origin/main`. Create a feature branch from that commit. Do not commit the update straight onto `main`.

### 2. Make the change on the branch
Keep the existing toolkit features, the password gate, and the published entrypoint in `app.py`. If Python packages change, update both `requirements.txt` and `[project] dependencies` in `pyproject.toml`. The published host installs from `pyproject.toml` when that file is present.

### 3. Verify on the branch before opening the pull request
Run all of these and keep the output:

```bash
backend/.venv/bin/python -m pytest backend/tests -q
cd frontend && npm ci && npm run build
```

Then start the app the way the published host does, with the password gate on, and check:

- `GET /` returns HTTP 200 and the password page.
- A wrong password stays on the password page.
- The correct password opens the toolkit.
- A fresh visit without the unlock cookie still sees the password page.
- The screens the change touches still load after unlock.

A local server on this machine is only a check. It is not the live app.

### 4. Open a pull request into main
Push the branch and open a pull request into `main`. Do not merge while required checks are failing or still running. Review comments that block the change must be fixed or answered first.

### 5. Merge only after the pull request is ready
Merge into `main` only when the branch checks have passed and the pull request has no merge conflict. Merging is what updates the live app: Grok Build Auto-Publish rebuilds `main` and replaces the previous version at the same address.

### 6. Check the live site after publish
Wait until the publish finishes. Then check `https://malstar-toolkit.apps.grok.bot/`:

- The publish card reports success.
- `GET /` returns HTTP 200.
- The body is the password page, not `500 FUNCTION_INVOCATION_FAILED` and not a blank error.
- After unlock, the changed screen works.

If the publish is still running, the previous live version should stay up. Do not start a second publish while one is deploying.

### 7. Roll back if the new version cannot be opened
If the publish succeeds but the live root page fails, restore the last good commit on `main` and let Auto-Publish run again. Then repeat step 6. Keep the same address. Do not unpublish the app to ship an update.

## What keeps the site reachable
- Work stays on a branch until the checks pass, so a broken change does not become the live version.
- A publish that fails its build or security review does not replace a healthy live version.
- A publish that goes live and then crashes on startup can still take the root page down. Step 6 and step 7 are required for that case.
- The address stays `https://malstar-toolkit.apps.grok.bot` unless the owner changes it in Publish Settings.

## Related
- [[published-updates-use-this-workflow]]
- [[live-root-must-return-password-page]]
- [[pyproject-declares-published-dependencies]]
- [[MALSTAR Ops]]

## Sessions
- [[Session: Published app update workflow]]
