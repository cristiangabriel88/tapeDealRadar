"""Programmatic Alembic access, so no alembic.ini is needed on the Pi."""

from __future__ import annotations

from alembic import command
from alembic.config import Config

from retroradar.config import Settings


def alembic_config(settings: Settings) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", "retroradar:migrations")
    cfg.set_main_option("sqlalchemy.url", settings.db_url)
    return cfg


def upgrade(settings: Settings, revision: str = "head") -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    command.upgrade(alembic_config(settings), revision)


def make_revision(settings: Settings, message: str) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    command.revision(alembic_config(settings), message=message, autogenerate=True)
