"""create missing portfolio project photos table

Revision ID: f9fcd49a802f
Revises: b37a54e69a7c
Create Date: 2026-11-28 23:59:11.755613

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f9fcd49a802f'
down_revision: Union[str, Sequence[str], None] = 'b37a54e69a7c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create portfolio_project_photos if it does not already exist.

    This migration is a corrective fix: revision b37a54e69a7c contained the
    correct DDL but was recorded as applied in the alembic_version table on the
    production Neon database without the table actually being created (the version
    row was either stamped manually or the migration ran against a different
    database).  This revision re-attempts the creation idempotently so that
    running it against a database where the table already exists is a no-op.
    """
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    tables = inspector.get_table_names()

    if 'portfolio_project_photos' in tables:
        # Table already exists — nothing to do.
        return

    op.create_table(
        'portfolio_project_photos',
        # Primary key — mirrors Mapped[int] with index=True
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        # FK → portfolios.id ON DELETE CASCADE — nullable=False
        sa.Column(
            'portfolio_id',
            sa.Integer(),
            sa.ForeignKey('portfolios.id', ondelete='CASCADE'),
            nullable=False,
        ),
        # FK → users.id ON DELETE CASCADE — nullable=False
        sa.Column(
            'user_id',
            sa.Integer(),
            sa.ForeignKey('users.id', ondelete='CASCADE'),
            nullable=False,
        ),
        # Optional text fields
        sa.Column('project_name', sa.String(length=200), nullable=True),
        sa.Column('project_index', sa.Integer(), nullable=True),
        # Required URL — nullable=False
        sa.Column('photo_url', sa.String(length=1000), nullable=False),
        sa.Column('storage_path', sa.String(length=500), nullable=True),
        sa.Column('caption', sa.String(length=255), nullable=True),
        # display_order default 0 — nullable=False
        sa.Column(
            'display_order',
            sa.Integer(),
            nullable=False,
            server_default=sa.text('0'),
        ),
        # Timestamps with server-side defaults — nullable=False
        sa.Column(
            'created_at',
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            'updated_at',
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )

    # Individual-column indexes (mirror mapped_column(..., index=True))
    op.create_index('ix_portfolio_project_photos_id', 'portfolio_project_photos', ['id'])
    op.create_index('ix_portfolio_project_photos_portfolio_id', 'portfolio_project_photos', ['portfolio_id'])
    op.create_index('ix_portfolio_project_photos_user_id', 'portfolio_project_photos', ['user_id'])

    # Composite index from __table_args__:
    #   Index("idx_project_photos_portfolio_project", "portfolio_id", "project_name")
    op.create_index(
        'idx_project_photos_portfolio_project',
        'portfolio_project_photos',
        ['portfolio_id', 'project_name'],
    )


def downgrade() -> None:
    """Drop portfolio_project_photos if it exists.

    WARNING: this permanently deletes all project-photo records.  Only run a
    downgrade in a development or staging environment after confirming no
    production data will be lost.
    """
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    tables = inspector.get_table_names()

    if 'portfolio_project_photos' not in tables:
        return

    op.drop_index('idx_project_photos_portfolio_project', table_name='portfolio_project_photos')
    op.drop_index('ix_portfolio_project_photos_user_id', table_name='portfolio_project_photos')
    op.drop_index('ix_portfolio_project_photos_portfolio_id', table_name='portfolio_project_photos')
    op.drop_index('ix_portfolio_project_photos_id', table_name='portfolio_project_photos')
    op.drop_table('portfolio_project_photos')
