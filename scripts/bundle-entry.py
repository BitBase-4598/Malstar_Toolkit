#!/usr/bin/env python3
"""Write a root app.py that can load the Flask app without reading backend files."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
SKIP_DIRS = {"tests", "__pycache__", ".venv"}


def module_name(path: Path) -> str:
    relative = path.relative_to(BACKEND).with_suffix("")
    parts = list(relative.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def collect():
    sources = {}
    packages = []
    for path in sorted(BACKEND.rglob("*.py")):
        if any(part in SKIP_DIRS for part in path.relative_to(BACKEND).parts):
            continue
        name = module_name(path)
        if not name or name == "app":
            continue
        sources[name] = path.read_text(encoding="utf-8")
        if path.name == "__init__.py":
            packages.append(name)
    return sources, packages


def render(sources, packages) -> str:
    payload = json.dumps(sources, ensure_ascii=False, indent=2)
    package_list = json.dumps(packages)
    return f'''"""Published entrypoint. Load the Flask app from backend files, or from the bundled sources."""

import importlib.abc
import importlib.machinery
import sys
from pathlib import Path

_HERE = globals().get("__file__")
ROOT = Path(_HERE).resolve().parent if _HERE else Path.cwd()
BACKEND = ROOT / "backend"
SOURCES = {payload}
PACKAGES = set({package_list})


class _EmbeddedLoader(importlib.abc.Loader):
    def create_module(self, spec):
        return None

    def exec_module(self, module):
        name = module.__name__
        relative = name.replace(".", "/")
        if name in PACKAGES:
            module.__file__ = str(BACKEND / relative / "__init__.py")
            module.__path__ = [str(BACKEND / relative)]
        else:
            module.__file__ = str(BACKEND / (relative + ".py"))
        exec(compile(SOURCES[name], module.__file__, "exec"), module.__dict__)


class _EmbeddedFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname not in SOURCES:
            return None
        loader = _EmbeddedLoader()
        relative = fullname.replace(".", "/")
        if fullname in PACKAGES:
            origin = str(BACKEND / relative / "__init__.py")
            search = [str(BACKEND / relative)]
        else:
            origin = str(BACKEND / (relative + ".py"))
            search = None
        spec = importlib.machinery.ModuleSpec(
            fullname,
            loader,
            origin=origin,
            is_package=fullname in PACKAGES,
        )
        if search is not None:
            spec.submodule_search_locations = search
        return spec


def _backend_sources_present():
    return (BACKEND / "malstar_server.py").is_file() or (BACKEND / "malstar_server.pyc").is_file()


if _backend_sources_present():
    backend = str(BACKEND)
    if backend not in sys.path:
        sys.path.insert(0, backend)
elif not any(isinstance(finder, _EmbeddedFinder) for finder in sys.meta_path):
    sys.meta_path.insert(0, _EmbeddedFinder())

from malstar_server import app  # noqa: E402

__all__ = ["app"]


if __name__ == "__main__":
    from malstar_server import run

    run()
'''


def main():
    sources, packages = collect()
    if "malstar_server" not in sources:
        raise SystemExit("backend/malstar_server.py is missing")
    (ROOT / "app.py").write_text(render(sources, packages), encoding="utf-8")
    print(f"bundled {len(sources)} modules into app.py")


if __name__ == "__main__":
    main()
