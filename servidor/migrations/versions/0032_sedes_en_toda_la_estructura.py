"""Sedes en toda la estructura técnica de IT interno (decisión del usuario, 20/10/2026): «se pueda aislar la información
por sedes o verlas todas juntas, con técnicos asignados a cada una, e inventario por sedes / departamentos / usuarios».

- usuarios_sedes: sedes de cada persona del equipo (sin ninguna = todas).
- tickets.sede_id y equipos.sede_id: de partida, la sede de su departamento (se rellenan aquí los que ya hay).

Revisión: 0032
Anterior: 0031
Fecha: 2026-10-20
"""
from alembic import op
import sqlalchemy as sa


revision = '0032'
down_revision = '0031'
branch_labels = None
depends_on = None

_CONDICION = "tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid"


def upgrade() -> None:
    op.create_table('usuarios_sedes',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('usuario_id', sa.Uuid(), nullable=False),
    sa.Column('sede_id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['usuario_id'], ['usuarios.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['sede_id'], ['sedes.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('usuario_id', 'sede_id', name='uq_usuario_sede'))
    for col in ('tenant_id', 'usuario_id', 'sede_id'):
        op.create_index(f'ix_usuarios_sedes_{col}', 'usuarios_sedes', [col])
    op.execute("ALTER TABLE usuarios_sedes ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE usuarios_sedes FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY aislamiento_empresa ON usuarios_sedes USING ({_CONDICION}) WITH CHECK ({_CONDICION})")
    for tabla in ('tickets', 'equipos'):
        op.add_column(tabla, sa.Column('sede_id', sa.Uuid(), nullable=True))
        op.create_foreign_key(f'fk_{tabla}_sede', tabla, 'sedes', ['sede_id'], ['id'], ondelete='SET NULL')
        op.create_index(f'ix_{tabla}_sede_id', tabla, ['sede_id'])
        # Con FORCE RLS y sin app.tenant_id, el UPDATE no vería ninguna fila (lección del 17/10/2026): se quita y se
        # vuelve a poner dentro de la misma migración.
        op.execute(f"ALTER TABLE {tabla} NO FORCE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE empresas NO FORCE ROW LEVEL SECURITY")
        op.execute(f"UPDATE {tabla} x SET sede_id = e.sede_id FROM empresas e "
                   f"WHERE x.empresa_id = e.id AND e.sede_id IS NOT NULL AND x.sede_id IS NULL")
        op.execute("ALTER TABLE empresas FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {tabla} FORCE ROW LEVEL SECURITY")


def downgrade() -> None:
    for tabla in ('equipos', 'tickets'):
        op.drop_index(f'ix_{tabla}_sede_id', table_name=tabla)
        op.drop_constraint(f'fk_{tabla}_sede', tabla, type_='foreignkey')
        op.drop_column(tabla, 'sede_id')
    op.drop_table('usuarios_sedes')
