"""Fotos de perfil del personal (con aceptación)

Revisión: 0017
Anterior: 0016
Fecha: 2026-10-18
"""
from alembic import op
import sqlalchemy as sa


revision = '0017'
down_revision = '0016'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('usuarios', sa.Column('foto_ruta', sa.String(length=300), nullable=True))
    op.add_column('usuarios', sa.Column('foto_pendiente_ruta', sa.String(length=300), nullable=True))
    op.add_column('usuarios', sa.Column('foto_pendiente_en', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column('usuarios', 'foto_pendiente_en')
    op.drop_column('usuarios', 'foto_pendiente_ruta')
    op.drop_column('usuarios', 'foto_ruta')
