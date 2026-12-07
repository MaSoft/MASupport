"""Doble factor obligatorio por cuenta

Revisión: 0016
Anterior: 0015
Fecha: 2026-10-18
"""
from alembic import op
import sqlalchemy as sa


revision = '0016'
down_revision = '0015'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Vacío = lo de su rol (admin y coordinador obligatorio), así nadie cambia al actualizar.
    op.add_column('usuarios', sa.Column('exige_2fa', sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column('usuarios', 'exige_2fa')
