"""CLI entry point: `retroradar web|worker|sweep|recheck|estimate|reclassify|migrate|makemigration|hash-password`."""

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


def _cmd_sweep(args) -> int:
    from retroradar.db import make_engine, make_session_factory, session_scope
    from retroradar.jobs.sweep import SweepAlreadyRunning, SweepSettings, run_sweep

    settings = get_settings()
    configure_logging("WARNING")  # progress lines are printed; keep logs for real problems
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    factory = make_session_factory(make_engine(settings))
    with session_scope(factory) as s:
        options = SweepSettings.load(s).options(
            sources=args.source or None,
            include_daily=True if args.daily else (False if args.no_daily else None),
            verify=not args.no_verify,
            trigger="cli",
        )
    if args.verify_cap is not None:
        options.verify_cap = args.verify_cap
    try:
        result = run_sweep(factory, options, progress=lambda m: print(m, flush=True))
    except SweepAlreadyRunning as exc:
        print(f"Not started: {exc}.", file=sys.stderr)
        return 2
    print()
    for s in result["sources"]:
        print(
            f"{s['key']:>10}: {s['status']:<8} requests={s['requests']:<4} seen={s['seen']:<4} new={s['new']:<4}"
            f" changed={s['changed']:<3} verified={s['verified']} gone={s['gone']}"
        )
        for err in s["errors"][:5]:
            print(f"{'':>12}! {err}")
    return 0 if all(s["status"] != "FAILED" for s in result["sources"]) else 1


def _cmd_recheck(args) -> int:
    from retroradar.db import make_engine, make_session_factory
    from retroradar.jobs.sweep import recheck_listing

    factory = make_session_factory(make_engine(get_settings()))
    print(recheck_listing(factory, args.listing_id))
    return 0


def _cmd_estimate(args) -> int:
    from retroradar.db import make_engine, make_session_factory
    from retroradar.jobs.estimate import run_repair_estimates

    configure_logging("WARNING")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    factory = make_session_factory(make_engine(get_settings()))
    result = run_repair_estimates(factory, cap=args.cap, force=args.force, progress=lambda m: print(m, flush=True))
    print(f"Searched {result['searched']} model(s), found {result['comps']} prices.")
    return 1 if result["blocked"] else 0


def _cmd_reclassify(_args) -> int:
    from sqlalchemy import select

    from retroradar.db import make_engine, make_session_factory, session_scope
    from retroradar.models import Listing
    from retroradar.pipeline.ingest import classify

    factory = make_session_factory(make_engine(get_settings()))
    with session_scope(factory) as s:
        listings = s.scalars(select(Listing)).all()
        for listing in listings:
            classify(listing)
        relevant = sum(x.is_relevant for x in listings)
        broken = sum(x.is_relevant and x.is_broken for x in listings)
        clear = sum(x.is_relevant and x.is_broken and x.model_key is not None for x in listings)
    print(f"{len(listings)} listings: {relevant} tape gear, {broken} of them broken, {clear} with a clear model.")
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
    sw = sub.add_parser("sweep", help="collect listings now (same as the 07:00 sweep)")
    sw.add_argument("--source", action="append", help="only this source key (repeatable): olx, publi24, lajumate")
    daily = sw.add_mutually_exclusive_group()
    daily.add_argument("--daily", action="store_true", help="force the model/keyword searches")
    daily.add_argument("--no-daily", action="store_true", help="skip the model/keyword searches")
    sw.add_argument("--no-verify", action="store_true", help="skip ad-page availability checks")
    sw.add_argument("--verify-cap", type=int, help="max ad pages checked per source (default: as on Settings)")
    sw.set_defaults(func=_cmd_sweep)
    rc = sub.add_parser("recheck", help="re-check one listing's availability (one request)")
    rc.add_argument("listing_id", type=int)
    rc.set_defaults(func=_cmd_recheck)
    es = sub.add_parser("estimate", help="look up working-unit prices for broken listings on OLX")
    es.add_argument("--cap", type=int, default=30, help="max models searched (one request each, default 30)")
    es.add_argument("--force", action="store_true", help="search again even if searched recently")
    es.set_defaults(func=_cmd_estimate)
    sub.add_parser("reclassify", help="re-run tape-gear/broken/model detection on stored listings").set_defaults(
        func=_cmd_reclassify
    )
    sub.add_parser("migrate", help="upgrade the database schema").set_defaults(func=_cmd_migrate)
    mk = sub.add_parser("makemigration", help="autogenerate a migration (development)")
    mk.add_argument("message")
    mk.set_defaults(func=_cmd_makemigration)
    sub.add_parser("hash-password", help="create the login password hash").set_defaults(func=_cmd_hash_password)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
