"""Dominios: el nombre es de la primera empresa que lo VERIFICA (decisión del usuario, 18/10/2026).

Antes «host» era único aunque no estuviera verificado: una empresa podía dar de alta el dominio de otra sin verificarlo y
bloquearle el alta. Ahora varias empresas pueden solicitarlo, pero solo puede haber uno verificado por nombre (índice único
parcial) y, como mucho, una solicitud por empresa.

Revisión: 0027
Anterior: 0026
Fecha: 2026-10-18
"""
from alembic import op
import sqlalchemy as sa


revision = '0027'
down_revision = '0026'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint('dominios_host_key', 'dominios', type_='unique')
    op.create_index('uq_dominio_verificado', 'dominios', ['host'], unique=True, postgresql_where=sa.text('verificado'))
    op.create_unique_constraint('uq_dominio_empresa', 'dominios', ['tenant_id', 'host'])
    op.create_index('ix_dominios_host', 'dominios', ['host'])


def downgrade() -> None:
    # Vuelve a «un nombre, una fila»: se retiran antes las solicitudes sin verificar que choquen.
    op.execute("""DELETE FROM dominios d WHERE NOT d.verificado AND EXISTS (
                      SELECT 1 FROM dominios o WHERE o.host = d.host AND o.id <> d.id AND (o.verificado OR o.creado < d.creado))""")
    op.drop_index('ix_dominios_host', table_name='dominios')
    op.drop_constraint('uq_dominio_empresa', 'dominios', type_='unique')
    op.drop_index('uq_dominio_verificado', table_name='dominios')
    op.create_unique_constraint('dominios_host_key', 'dominios', ['host'])
