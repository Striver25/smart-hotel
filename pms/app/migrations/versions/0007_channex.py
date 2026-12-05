"""Channel manager (Channex): room and rate plan mappings, OTA bookings, booking messages and what was sent.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-05 18:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('channex_rooms',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('room_type_id', sa.Integer(), nullable=False),
    sa.Column('cx_room_type_id', sa.String(length=40), nullable=False),
    sa.Column('title', sa.String(length=120), nullable=False),
    sa.ForeignKeyConstraint(['room_type_id'], ['room_types.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('cx_room_type_id'),
    sa.UniqueConstraint('room_type_id')
    )
    op.create_table('channex_rate_plans',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('room_type_id', sa.Integer(), nullable=False),
    sa.Column('cx_rate_plan_id', sa.String(length=40), nullable=False),
    sa.Column('title', sa.String(length=120), nullable=False),
    sa.Column('percent', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['room_type_id'], ['room_types.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('cx_rate_plan_id')
    )
    op.create_table('channex_bookings',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('cx_booking_id', sa.String(length=40), nullable=False),
    sa.Column('room_index', sa.Integer(), nullable=False),
    sa.Column('reservation_id', sa.Integer(), nullable=False),
    sa.Column('ota_name', sa.String(length=60), nullable=False),
    sa.Column('ota_code', sa.String(length=80), nullable=False),
    sa.ForeignKeyConstraint(['reservation_id'], ['reservations.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('cx_booking_id', 'room_index')
    )
    op.create_index(op.f('ix_channex_bookings_cx_booking_id'), 'channex_bookings', ['cx_booking_id'], unique=False)
    op.create_table('channex_revisions',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('cx_revision_id', sa.String(length=40), nullable=False),
    sa.Column('cx_booking_id', sa.String(length=40), nullable=False),
    sa.Column('status', sa.String(length=12), nullable=False),
    sa.Column('ota_name', sa.String(length=60), nullable=False),
    sa.Column('ota_code', sa.String(length=80), nullable=False),
    sa.Column('guest', sa.String(length=120), nullable=False),
    sa.Column('arrival', sa.Date(), nullable=True),
    sa.Column('departure', sa.Date(), nullable=True),
    sa.Column('result', sa.String(length=12), nullable=False),
    sa.Column('message', sa.Text(), nullable=False),
    sa.Column('reservations', sa.String(length=200), nullable=False),
    sa.Column('payload', sa.Text(), nullable=False),
    sa.Column('received_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('resolved_by', sa.String(length=60), nullable=True),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('cx_revision_id')
    )
    op.create_index(op.f('ix_channex_revisions_cx_booking_id'), 'channex_revisions', ['cx_booking_id'], unique=False)
    op.create_table('channex_sent',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=6), nullable=False),
    sa.Column('cx_id', sa.String(length=40), nullable=False),
    sa.Column('day', sa.Date(), nullable=False),
    sa.Column('value', sa.BigInteger(), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('kind', 'cx_id', 'day')
    )


def downgrade():
    op.drop_table('channex_sent')
    op.drop_index(op.f('ix_channex_revisions_cx_booking_id'), table_name='channex_revisions')
    op.drop_table('channex_revisions')
    op.drop_index(op.f('ix_channex_bookings_cx_booking_id'), table_name='channex_bookings')
    op.drop_table('channex_bookings')
    op.drop_table('channex_rate_plans')
    op.drop_table('channex_rooms')
