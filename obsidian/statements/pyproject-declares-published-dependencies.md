---
status: active
tags: [statement]
---
# pyproject-declares-published-dependencies

The published host installs Python packages from `pyproject.toml` when that file is present. Runtime packages, including Flask, must stay listed in `[project] dependencies`. `requirements.txt` alone is not enough for the Grok Build publish.

## Concepts
- [[Published app updates]]

## Source
- [[Session: Published app update workflow]]
