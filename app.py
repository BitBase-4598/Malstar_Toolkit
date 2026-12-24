"""Published entrypoint. Import the Flask app so the host can bundle backend modules."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = str(ROOT / "backend")
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

from malstar_server import app  # noqa: E402

__all__ = ["app"]


if __name__ == "__main__":
    from malstar_server import run

    run()
