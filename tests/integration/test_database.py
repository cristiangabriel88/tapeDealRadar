from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text

from retroradar.db import make_engine
from retroradar.models import Base


def test_upgrade_from_empty_creates_all_tables(migrated):
    engine = make_engine(migrated)
    tables = set(inspect(engine).get_table_names())
    engine.dispose()
    assert {"sources", "source_runs", "job_requests", "app_settings", "alembic_version"} <= tables


def test_migrations_match_models(migrated):
    """Fails if a model was changed without generating a migration."""
    engine = make_engine(migrated)
    with engine.connect() as conn:
        diff = compare_metadata(
            MigrationContext.configure(conn, opts={"render_as_batch": True}), Base.metadata
        )
    engine.dispose()
    assert diff == []


def test_sqlite_pragmas(migrated):
    engine = make_engine(migrated)
    with engine.connect() as conn:
        assert conn.execute(text("PRAGMA journal_mode")).scalar() == "wal"
        assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
        assert conn.execute(text("PRAGMA busy_timeout")).scalar() == 5000
    engine.dispose()
