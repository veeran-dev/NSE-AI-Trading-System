"""Store charges on each fill, and prices without rounding away slippage."""
from alembic import op


revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE fills
            ALTER COLUMN price TYPE NUMERIC(16,6),
            ADD COLUMN charges NUMERIC(12,2) NOT NULL DEFAULT 0 CHECK (charges >= 0),
            ADD COLUMN charge_adjustment NUMERIC(12,2) NOT NULL DEFAULT 0
    """)
    op.execute("ALTER TABLE positions ALTER COLUMN avg_entry TYPE NUMERIC(16,6)")


def downgrade() -> None:
    op.execute("ALTER TABLE positions ALTER COLUMN avg_entry TYPE NUMERIC(12,4)")
    op.execute("""
        ALTER TABLE fills
            DROP COLUMN charge_adjustment,
            DROP COLUMN charges,
            ALTER COLUMN price TYPE NUMERIC(12,2)
    """)
