"""Importación de equipos desde Intune (Microsoft Graph) por empresa cliente

Revisión: 0014
Anterior: 0013
Fecha: 2026-10-18
"""
from alembic import op
import sqlalchemy as sa


revision = '0014'
down_revision = '0013'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('empresas', sa.Column('intune_cifrado', sa.Text(), nullable=False, server_default=''))
    op.add_column('empresas', sa.Column('intune_sincronizado', sa.DateTime(timezone=True), nullable=True))
    op.add_column('empresas', sa.Column('intune_resultado', sa.String(length=300), nullable=False, server_default=''))
    op.add_column('equipos', sa.Column('intune_id', sa.String(length=64), nullable=False, server_default=''))
    op.add_column('equipos', sa.Column('intune', sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column('equipos', 'intune')
    op.drop_column('equipos', 'intune_id')
    op.drop_column('empresas', 'intune_resultado')
    op.drop_column('empresas', 'intune_sincronizado')
    op.drop_column('empresas', 'intune_cifrado')
