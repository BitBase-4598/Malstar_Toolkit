"""Local entrypoint. Published hosts import malstar_server instead of this file."""

from malstar_server import app, create_app, ensure_migrated, run

__all__ = ["app", "create_app", "ensure_migrated", "run"]


if __name__ == "__main__":
    run()
