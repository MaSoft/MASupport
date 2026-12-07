"""Tipo de dominio: «soporte» (como hasta ahora) u opcional «usuarios» (portada propia para los contactos).

Revisión: 0023
Anterior: 0022
Fecha: 2026-10-18
"""
from alembic import op
import sqlalchemy as sa


revision = '0023'
down_revision = '0022'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # server_default: los dominios que ya existen quedan como «soporte» sin tener que actualizar filas.
    op.add_column('dominios', sa.Column('tipo', sa.String(10), nullable=False, server_default='soporte'))


def downgrade() -> None:
    # La versión anterior no distingue tipos: un dominio de usuarios pasaría a ser uno más de soporte (todo el mundo
    # entraría por él), así que se quitan antes.
    op.execute("DELETE FROM dominios WHERE tipo = 'usuarios'")
    op.drop_column('dominios', 'tipo')
