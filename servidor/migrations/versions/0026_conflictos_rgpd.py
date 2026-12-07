"""Avisos de conflicto: decisiones del administrador cuando se suprime un contacto cuyos datos están en una captura.

Lista JSON de {contacto_id, nombre, email, telefono, desde, decision («» pendiente, «anonimizar» o «conservar»), por, en}.

Revisión: 0026
Anterior: 0025
Fecha: 2026-10-18
"""
from alembic import op
import sqlalchemy as sa


revision = '0026'
down_revision = '0025'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('avisos_conflicto', sa.Column('rgpd', sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column('avisos_conflicto', 'rgpd')
