"""Base de conocimiento: soluciones «Internas» (con los niveles de contacto que también las ven) y «A mostrar».

«A mostrar» es el antiguo «visible en el portal» (columna publico), así que los artículos existentes no cambian: los
públicos pasan a «A mostrar» y el resto a «Interna» sin niveles.

Revisión: 0025
Anterior: 0024
Fecha: 2026-10-18
"""
from alembic import op
import sqlalchemy as sa


revision = '0025'
down_revision = '0024'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('articulos_conocimiento', sa.Column('niveles_ver', sa.String(60), nullable=False, server_default=''))


def downgrade() -> None:
    op.drop_column('articulos_conocimiento', 'niveles_ver')
