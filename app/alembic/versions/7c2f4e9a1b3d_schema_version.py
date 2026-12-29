"""Add schema version and original data to record states

Revision ID: 7c2f4e9a1b3d
Revises: 1cbe38df0a0a
Create Date: 2026-12-29 20:40:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '7c2f4e9a1b3d'
down_revision = '1cbe38df0a0a'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('record_state', sa.Column('schema_version', sa.Integer(), nullable=True))
    op.add_column('record_state', sa.Column('original_data', sa.JSON(), nullable=True))
    op.add_column('record_state', sa.Column('original_meta', sa.JSON(), nullable=True))
    op.add_column('record_state', sa.Column('original_schema_version', sa.Integer(), nullable=True))


def downgrade():
    op.drop_column('record_state', 'original_schema_version')
    op.drop_column('record_state', 'original_meta')
    op.drop_column('record_state', 'original_data')
    op.drop_column('record_state', 'schema_version')
