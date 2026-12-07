"""Quién registró el parte de la asistencia (decisión del usuario, 20/10/2026): en el PDF, el recuadro del técnico se
rellena con su usuario de MASupport (el técnico no firma en pantalla; el cliente, o quien esté, sí). Puede registrarlo el
técnico que la hace o el responsable de su empresa externa: por eso se guarda y no se supone.

Revisión: 0031
Anterior: 0030
Fecha: 2026-10-20
"""
from alembic import op
import sqlalchemy as sa


revision = '0031'
down_revision = '0030'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('asistencias', sa.Column('parte_por_id', sa.Uuid(), nullable=True))
    op.create_foreign_key('fk_asistencias_parte_por', 'asistencias', 'usuarios', ['parte_por_id'], ['id'], ondelete='SET NULL')


def downgrade() -> None:
    op.drop_constraint('fk_asistencias_parte_por', 'asistencias', type_='foreignkey')
    op.drop_column('asistencias', 'parte_por_id')
