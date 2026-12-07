"""Kilómetros de las asistencias (ida y vuelta) y fusión de tickets

Revisión: 0015
Anterior: 0014
Fecha: 2026-10-18
"""
from alembic import op
import sqlalchemy as sa


revision = '0015'
down_revision = '0014'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('asistencias', sa.Column('km', sa.Integer(), nullable=False, server_default='0'))
    op.alter_column('contactos', 'nivel', type_=sa.String(length=12), existing_nullable=False)
    op.add_column('tickets', sa.Column('fusionado_en_id', sa.Uuid(), nullable=True))
    op.create_foreign_key('fk_tickets_fusionado_en', 'tickets', 'tickets', ['fusionado_en_id'], ['id'], ondelete='SET NULL')


def downgrade() -> None:
    op.drop_constraint('fk_tickets_fusionado_en', 'tickets', type_='foreignkey')
    op.drop_column('tickets', 'fusionado_en_id')
    op.drop_column('asistencias', 'km')
