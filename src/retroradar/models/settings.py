"""Key → JSON store for user-editable settings and small runtime state (e.g. the worker heartbeat)."""

from __future__ import annotations

from dataclasses import asdict, fields
from datetime import datetime
from typing import Any, TypeVar

from sqlalchemy import JSON, DateTime, String
from sqlalchemy.orm import Mapped, Session, mapped_column

from retroradar.models.base import Base
from retroradar.timeutil import utcnow

T = TypeVar("T")


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


def get_value(session: Session, key: str, default: Any = None) -> Any:
    row = session.get(AppSetting, key)
    return default if row is None else row.value


def set_value(session: Session, key: str, value: Any) -> None:
    row = session.get(AppSetting, key)
    if row is None:
        session.add(AppSetting(key=key, value=value))
    else:
        row.value = value
        row.updated_at = utcnow()


def load_dataclass(session: Session, cls: type[T], key: str) -> T:
    """A settings dataclass from its stored JSON. Unknown keys are ignored; a value of the wrong type keeps the
    field's default, so an old or hand-edited row can't break a page."""
    stored = get_value(session, key) or {}
    values = {}
    for f in fields(cls):
        if f.name not in stored:
            continue
        kind, value = type(f.default), stored[f.name]
        if isinstance(value, kind) and not (kind is not bool and isinstance(value, bool)):
            values[f.name] = value
        elif kind is float and isinstance(value, int) and not isinstance(value, bool):
            values[f.name] = float(value)
    return cls(**values)


def save_dataclass(session: Session, obj: Any, key: str) -> None:
    set_value(session, key, asdict(obj))
