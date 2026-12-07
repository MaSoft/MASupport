"""Asistente de IA por persona (decisión del usuario, 19/10/2026): el administrador decide por rol quién puede usar la IA
(Tenant.ajustes["ia_roles"]) y, en cada cuenta, una excepción: «si» (permitir siempre), «no» (denegar siempre) o vacío
(según su rol).

Revisión: 0030
Anterior: 0029
Fecha: 2026-10-19
"""
from alembic import op
import sqlalchemy as sa


revision = '0030'
down_revision = '0029'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('usuarios', sa.Column('ia', sa.String(length=2), nullable=True))


def downgrade() -> None:
    op.drop_column('usuarios', 'ia')
