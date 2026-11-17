"""foreign sources: listings.pickup_only

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-17 18:00:00

OLX's "no courier" used to be stored as shipping_available=False ("pickup only"); it only means OLX's own
delivery isn't used, so those values become "not stated". Run `retroradar reclassify` afterwards to fill
pickup_only for stored listings.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("listings", schema=None) as batch_op:
        batch_op.add_column(sa.Column("pickup_only", sa.Boolean(), server_default=sa.text("0"), nullable=False))
    op.execute(
        "UPDATE listings SET shipping_available = NULL WHERE shipping_available = 0 "
        "AND source_id IN (SELECT id FROM sources WHERE key = 'olx')"
    )


def downgrade() -> None:
    with op.batch_alter_table("listings", schema=None) as batch_op:
        batch_op.drop_column("pickup_only")
