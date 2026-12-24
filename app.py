"""Grok Build / Vercel entrypoint. Re-exports the Flask app from backend/app.py."""

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

_SPEC = importlib.util.spec_from_file_location("malstar_backend_app", BACKEND / "app.py")
_MODULE = importlib.util.module_from_spec(_SPEC)
sys.modules["malstar_backend_app"] = _MODULE
_SPEC.loader.exec_module(_MODULE)

app = _MODULE.app
