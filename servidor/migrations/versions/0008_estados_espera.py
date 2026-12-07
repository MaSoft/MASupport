"""Estados «Esperando al cliente» y «Esperando a un tercero» con motivo, y «Aparcado»

Revisión: 0008
Anterior: 0007
Fecha: 2026-10-17
"""
from alembic import op
import sqlalchemy as sa


revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('tickets', sa.Column('motivo_espera', sa.String(length=300), nullable=False, server_default=''))


def downgrade() -> None:
    op.drop_column('tickets', 'motivo_espera')
