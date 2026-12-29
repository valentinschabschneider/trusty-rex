"""Add api keys and change log

Revision ID: 9a4c6f2e0d81
Revises: 3e8b1d5c7f20
Create Date: 2026-12-29 22:10:00.000000

"""
from alembic import op
import sqlalchemy as sa
import sqlmodel.sql.sqltypes


# revision identifiers, used by Alembic.
revision = '9a4c6f2e0d81'
down_revision = '3e8b1d5c7f20'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('api_key',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('name', sqlmodel.sql.sqltypes.AutoString(length=100), nullable=False),
    sa.Column('key_hash', sqlmodel.sql.sqltypes.AutoString(length=64), nullable=False),
    sa.Column('logbooks', sa.JSON(), nullable=False),
    sa.Column('read_only', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_api_key_name'), 'api_key', ['name'], unique=True)
    op.create_index(op.f('ix_api_key_key_hash'), 'api_key', ['key_hash'], unique=True)
    op.create_table('change_log',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('actor', sqlmodel.sql.sqltypes.AutoString(length=100), nullable=False),
    sa.Column('action', sqlmodel.sql.sqltypes.AutoString(length=50), nullable=False),
    sa.Column('logbook_key', sqlmodel.sql.sqltypes.AutoString(length=255), nullable=True),
    sa.Column('record_key', sqlmodel.sql.sqltypes.AutoString(length=255), nullable=True),
    sa.Column('record_state_id', sa.Uuid(), nullable=True),
    sa.Column('details', sa.JSON(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_change_log_logbook_key'), 'change_log', ['logbook_key'], unique=False)


def downgrade():
    op.drop_index(op.f('ix_change_log_logbook_key'), table_name='change_log')
    op.drop_table('change_log')
    op.drop_index(op.f('ix_api_key_key_hash'), table_name='api_key')
    op.drop_index(op.f('ix_api_key_name'), table_name='api_key')
    op.drop_table('api_key')
