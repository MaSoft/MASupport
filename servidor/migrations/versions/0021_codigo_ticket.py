"""Código visible de cada ticket (formato de numeración elegido una vez por el administrador, p. ej. «INC-001000») y el
número que tenía antes de renumerar, para que los enlaces y correos antiguos sigan llevando a su ticket.

Revisión: 0021
Anterior: 0020
Fecha: 2026-10-18
"""
from alembic import op
import sqlalchemy as sa


revision = '0021'
down_revision = '0020'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('tickets', sa.Column('codigo', sa.String(24), nullable=True))
    op.add_column('tickets', sa.Column('numero_anterior', sa.Integer(), nullable=True))
    # Con FORCE RLS y sin app.tenant_id, el UPDATE no vería ninguna fila (ni siquiera el propietario): se quita y se pone.
    op.execute("ALTER TABLE tickets NO FORCE ROW LEVEL SECURITY")
    op.execute("UPDATE tickets SET codigo = '#' || numero")
    op.execute("ALTER TABLE tickets FORCE ROW LEVEL SECURITY")
    op.alter_column('tickets', 'codigo', nullable=False)
    op.create_unique_constraint('uq_ticket_codigo', 'tickets', ['tenant_id', 'codigo'])
    op.create_index('ix_ticket_numero_anterior', 'tickets', ['tenant_id', 'numero_anterior'])


def downgrade() -> None:
    # Los números nuevos se quedan: el formato elegido no se deshace al bajar de versión.
    op.drop_index('ix_ticket_numero_anterior', 'tickets')
    op.drop_constraint('uq_ticket_codigo', 'tickets', type_='unique')
    op.drop_column('tickets', 'numero_anterior')
    op.drop_column('tickets', 'codigo')
