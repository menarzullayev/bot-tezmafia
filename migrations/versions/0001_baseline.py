"""Baseline: the schema the application creates (0008.43, 0008.45).

A new database gets every table that is missing. An existing database (created before Alembic) is only stamped
with this revision: `alembic stamp 0001`, so its tables and rows are not touched.
"""

from alembic import op

from tezmafia.shared.infrastructure.db_models import Base

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    Base.metadata.create_all(bind=op.get_bind(), checkfirst=True)


def downgrade() -> None:
    raise NotImplementedError("the baseline is not reversible: dropping it would drop the game data")
