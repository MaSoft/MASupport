"""Marca de atención del ticket: reabierto por el cliente o con respuesta del cliente (colores de la lista)

Revisión: 0012
Anterior: 0011
Fecha: 2026-10-17
"""
from alembic import op
import sqlalchemy as sa


revision = '0012'
down_revision = '0011'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('tickets', sa.Column('atencion', sa.String(length=10), nullable=False, server_default=''))


def downgrade() -> None:
    op.drop_column('tickets', 'atencion')
