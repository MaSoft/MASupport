"""Sin cantidades económicas: fuera el precio por hora del cliente, las tarifas de las subcontratas y los importes de las
asistencias (decisión del 18/10/2026: MASupport solo lleva tiempos; la facturación va en los programas de cada empresa)

Revisión: 0019
Anterior: 0018
Fecha: 2026-10-18
"""
from alembic import op
import sqlalchemy as sa


revision = '0019'
down_revision = '0018'
branch_labels = None
depends_on = None

_COLUMNAS = (("empresas", "precio_hora_cents"), ("empresas_externas", "precio_hora_cents"),
             ("empresas_externas", "precio_desplazamiento_cents"), ("empresas_externas", "minimo_minutos"),
             ("asistencias", "coste_cents"), ("asistencias", "importe_cliente_cents"))


def upgrade() -> None:
    for tabla, columna in _COLUMNAS:
        op.drop_column(tabla, columna)


def downgrade() -> None:
    # Vuelven las columnas, a cero: los valores borrados no se recuperan.
    for tabla, columna in _COLUMNAS:
        op.add_column(tabla, sa.Column(columna, sa.Integer(), nullable=False, server_default='0'))
