"""Tipo de empresa (soporte multicliente o IT interno) y sedes opcionales (decisión del usuario, 18/10/2026).

- tenants.tipo: «soporte» (lo de siempre: empresas cliente) o «it_interno» (departamentos y empleados de la propia empresa).
  Se elige al crear la empresa; solo se cambia mientras no tenga datos.
- sedes: agrupación opcional de departamentos (p. ej. cada hotel de una cadena). empresas.sede_id.
- informes.sede_id: informe mensual de una sede entera (entonces empresa_id va vacío).

Revisión: 0028
Anterior: 0027
Fecha: 2026-10-18
"""
from alembic import op
import sqlalchemy as sa


revision = '0029'
down_revision = '0028'
branch_labels = None
depends_on = None

_CONDICION = "tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid"


def upgrade() -> None:
    op.add_column('tenants', sa.Column('tipo', sa.String(length=12), nullable=False, server_default='soporte'))
    op.create_table('sedes',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('nombre', sa.String(length=160), nullable=False),
    sa.Column('direccion', sa.String(length=300), nullable=False, server_default=''),
    sa.Column('telefono', sa.String(length=40), nullable=False, server_default=''),
    sa.Column('activa', sa.Boolean(), nullable=False, server_default=sa.true()),
    sa.Column('creado', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'nombre', name='uq_sede_nombre'))
    op.create_index('ix_sedes_tenant_id', 'sedes', ['tenant_id'])
    op.execute("ALTER TABLE sedes ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE sedes FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY aislamiento_empresa ON sedes USING ({_CONDICION}) WITH CHECK ({_CONDICION})")
    op.add_column('empresas', sa.Column('sede_id', sa.Uuid(), nullable=True))
    op.create_foreign_key('fk_empresas_sede', 'empresas', 'sedes', ['sede_id'], ['id'], ondelete='SET NULL')
    op.create_index('ix_empresas_sede_id', 'empresas', ['sede_id'])
    # Informe mensual de una sede entera (todos sus departamentos): sin empresa, con sede.
    op.alter_column('informes', 'empresa_id', nullable=True)
    op.add_column('informes', sa.Column('sede_id', sa.Uuid(), nullable=True))
    op.create_foreign_key('fk_informes_sede', 'informes', 'sedes', ['sede_id'], ['id'], ondelete='CASCADE')
    op.create_index('ix_informes_sede_id', 'informes', ['sede_id'])


def downgrade() -> None:
    op.execute("DELETE FROM informes WHERE empresa_id IS NULL")
    op.drop_index('ix_informes_sede_id', table_name='informes')
    op.drop_constraint('fk_informes_sede', 'informes', type_='foreignkey')
    op.drop_column('informes', 'sede_id')
    op.alter_column('informes', 'empresa_id', nullable=False)
    op.drop_index('ix_empresas_sede_id', table_name='empresas')
    op.drop_constraint('fk_empresas_sede', 'empresas', type_='foreignkey')
    op.drop_column('empresas', 'sede_id')
    op.drop_table('sedes')
    op.drop_column('tenants', 'tipo')
