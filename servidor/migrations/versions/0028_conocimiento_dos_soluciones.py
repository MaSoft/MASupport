"""Base de conocimiento: cada artículo con DOS soluciones, la interna y la a mostrar (orden del usuario, 18/10/2026).

Antes «publico» marcaba el artículo entero como «a mostrar» o «interno». Ahora el mismo artículo tiene la solución interna
(«solucion»: el equipo y los niveles de «niveles_ver») y la solución a mostrar («solucion_mostrar»: siempre los contactos).
Los que ya eran «a mostrar» pasan su solución a «solucion_mostrar» y la mantienen también como interna.

Revisión: 0028
Anterior: 0027
Fecha: 2026-10-18
"""
from alembic import op
import sqlalchemy as sa


revision = '0028'
down_revision = '0027'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('articulos_conocimiento', sa.Column('solucion_mostrar', sa.Text(), nullable=False, server_default=''))
    # Con FORCE ROW LEVEL SECURITY el UPDATE no vería ninguna fila: se quita un momento (lo hace el propietario).
    op.execute("ALTER TABLE articulos_conocimiento NO FORCE ROW LEVEL SECURITY")
    op.execute("UPDATE articulos_conocimiento SET solucion_mostrar = solucion WHERE publico")
    op.execute("ALTER TABLE articulos_conocimiento FORCE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_column('articulos_conocimiento', 'solucion_mostrar')
