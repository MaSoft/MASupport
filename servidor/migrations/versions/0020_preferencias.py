"""Preferencias de cada persona (lo último elegido en pantallas que lo recuerdan, p. ej. la vista de Tickets)

Revisión: 0020
Anterior: 0019
Fecha: 2026-10-18
"""
from alembic import op
import sqlalchemy as sa


revision = '0020'
down_revision = '0019'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('usuarios', sa.Column('preferencias', sa.JSON(), nullable=False, server_default='{}'))


def downgrade() -> None:
    op.drop_column('usuarios', 'preferencias')
