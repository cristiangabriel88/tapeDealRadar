"""Command-line entry point: `retroradar web | worker | migrate | makemigration | hash-password`."""

from __future__ import annotations

import argparse
import getpass
import sys

from retroradar.config import get_settings
from retroradar.logging import configure_logging


def _cmd_web(_args) -> int:
    import uvicorn

    settings = get_settings()
    configure_logging(settings.log_level)
    uvicorn.run(
        "retroradar.web.app:create_app",
        factory=True,
        host=settings.host,
        port=settings.port,
        workers=1,
        log_config=None,  # keep our JSON logging
    )
    return 0


def _cmd_worker(_args) -> int:
    from retroradar.jobs.worker import run_worker

    settings = get_settings()
    configure_logging(settings.log_level)
    run_worker(settings)
    return 0


def _cmd_migrate(_args) -> int:
    from retroradar.migrate import upgrade

    upgrade(get_settings())
    print("Database is at the latest migration.")
    return 0


def _cmd_makemigration(args) -> int:
    from retroradar.migrate import make_revision

    make_revision(get_settings(), args.message)
    return 0


def _cmd_hash_password(_args) -> int:
    from retroradar.security import hash_password

    first = getpass.getpass("New RetroRadar password: ")
    if len(first) < 10:
        print("Use at least 10 characters.", file=sys.stderr)
        return 1
    if getpass.getpass("Repeat password: ") != first:
        print("Passwords do not match.", file=sys.stderr)
        return 1
    print("\nPut this line in your env file:\n")
    print(f"RETRORADAR_PASSWORD_HASH='{hash_password(first)}'")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="retroradar")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("web", help="run the web interface").set_defaults(func=_cmd_web)
    sub.add_parser("worker", help="run the background scheduler").set_defaults(func=_cmd_worker)
    sub.add_parser("migrate", help="upgrade the database schema").set_defaults(func=_cmd_migrate)
    mk = sub.add_parser("makemigration", help="autogenerate a migration (development)")
    mk.add_argument("message")
    mk.set_defaults(func=_cmd_makemigration)
    sub.add_parser("hash-password", help="create the login password hash").set_defaults(
        func=_cmd_hash_password
    )
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
