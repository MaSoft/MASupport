"""Ciclo de vida de los equipos de IT interno (sugerencias aceptadas por el usuario, 20/10/2026): renovación prevista y
avisos de garantía, licencias de software con avisos de caducidad, y actas de entrega firmadas.

Revisión: 0034
Anterior: 0033
Fecha: 2026-10-20
"""
from alembic import op
import sqlalchemy as sa


revision = '0034'
down_revision = '0033'
branch_labels = None
depends_on = None

_CONDICION = "tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid"


def _rls(tabla: str) -> None:
    op.execute(f"ALTER TABLE {tabla} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {tabla} FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY aislamiento_empresa ON {tabla} USING ({_CONDICION}) WITH CHECK ({_CONDICION})")


def upgrade() -> None:
    for col in ('renovacion_prevista', 'aviso_garantia_en', 'aviso_renovacion_en'):
        op.add_column('equipos', sa.Column(col, sa.Date(), nullable=True))
    op.create_table('licencias',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('producto', sa.String(length=160), nullable=False),
    sa.Column('proveedor', sa.String(length=160), nullable=False),
    sa.Column('tipo', sa.String(length=12), nullable=False),
    sa.Column('puestos', sa.Integer(), nullable=False),
    sa.Column('caduca', sa.Date(), nullable=True),
    sa.Column('aviso_dias', sa.Integer(), nullable=False),
    sa.Column('avisado_en', sa.Date(), nullable=True),
    sa.Column('sede_id', sa.Uuid(), nullable=True),
    sa.Column('notas', sa.Text(), nullable=False),
    sa.Column('activa', sa.Boolean(), nullable=False),
    sa.Column('creado', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['sede_id'], ['sedes.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id'))
    op.create_index('ix_licencias_tenant_id', 'licencias', ['tenant_id'])
    op.create_index('ix_licencias_sede_id', 'licencias', ['sede_id'])
    _rls('licencias')
    op.create_table('licencias_asignaciones',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('licencia_id', sa.Uuid(), nullable=False),
    sa.Column('equipo_id', sa.Uuid(), nullable=True),
    sa.Column('contacto_id', sa.Uuid(), nullable=True),
    sa.Column('creado', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['licencia_id'], ['licencias.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['equipo_id'], ['equipos.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['contacto_id'], ['contactos.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'))
    for col in ('tenant_id', 'licencia_id', 'equipo_id', 'contacto_id'):
        op.create_index(f'ix_licencias_asignaciones_{col}', 'licencias_asignaciones', [col])
    _rls('licencias_asignaciones')
    op.create_table('actas_entrega',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('numero', sa.Integer(), nullable=False),
    sa.Column('equipo_id', sa.Uuid(), nullable=True),
    sa.Column('contacto_id', sa.Uuid(), nullable=True),
    sa.Column('tipo', sa.String(length=10), nullable=False),
    sa.Column('accesorios', sa.String(length=500), nullable=False),
    sa.Column('estado_equipo', sa.String(length=300), nullable=False),
    sa.Column('observaciones', sa.Text(), nullable=False),
    sa.Column('firmante_nombre', sa.String(length=160), nullable=False),
    sa.Column('firma_ruta', sa.String(length=300), nullable=True),
    sa.Column('pdf_ruta', sa.String(length=300), nullable=True),
    sa.Column('pdf_sha256', sa.String(length=64), nullable=False),
    sa.Column('creado_por_id', sa.Uuid(), nullable=True),
    sa.Column('creado', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['equipo_id'], ['equipos.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['contacto_id'], ['contactos.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['creado_por_id'], ['usuarios.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'numero', name='uq_acta_numero'))
    for col in ('tenant_id', 'equipo_id', 'contacto_id'):
        op.create_index(f'ix_actas_entrega_{col}', 'actas_entrega', [col])
    _rls('actas_entrega')


def downgrade() -> None:
    op.drop_table('actas_entrega')
    op.drop_table('licencias_asignaciones')
    op.drop_table('licencias')
    for col in ('aviso_renovacion_en', 'aviso_garantia_en', 'renovacion_prevista'):
        op.drop_column('equipos', col)
