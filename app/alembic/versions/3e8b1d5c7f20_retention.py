"""Add retention to logbooks

Revision ID: 3e8b1d5c7f20
Revises: 7c2f4e9a1b3d
Create Date: 2026-12-29 22:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '3e8b1d5c7f20'
down_revision = '7c2f4e9a1b3d'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('logbook', sa.Column('retention_days', sa.Integer(), nullable=True))


def downgrade():
    op.drop_column('logbook', 'retention_days')
