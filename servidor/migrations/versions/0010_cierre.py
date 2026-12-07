"""Cómo se resolvió cada ticket (encuesta, resumen del trabajo o aviso), para coordinación y administración

Revisión: 0010
Anterior: 0009
Fecha: 2026-10-17
"""
from alembic import op
import sqlalchemy as sa


revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('tickets', sa.Column('cierre', sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column('tickets', 'cierre')
