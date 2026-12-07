"""Cuentas de los empleados y bóveda de contraseñas cifrada en el navegador (IT interno; decisión del usuario, 20/10/2026:
«control de datos como usuarios / correos / contraseñas», opción b: la bóveda dentro de MASupport).

- cuentas: cuentas de acceso de cada empleado o compartidas (sin contraseña).
- bovedas: sal y clave de datos envuelta (la frase nunca llega al servidor).
- credenciales: entradas cifradas en el navegador.
- usuarios.acceso_boveda: quién del equipo puede abrir la bóveda (el administrador, siempre).

Revisión: 0033
Anterior: 0032
Fecha: 2026-10-20
"""
from alembic import op
import sqlalchemy as sa


revision = '0033'
down_revision = '0032'
branch_labels = None
depends_on = None

_CONDICION = "tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid"


def _rls(tabla: str) -> None:
    op.execute(f"ALTER TABLE {tabla} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {tabla} FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY aislamiento_empresa ON {tabla} USING ({_CONDICION}) WITH CHECK ({_CONDICION})")


def upgrade() -> None:
    op.add_column('usuarios', sa.Column('acceso_boveda', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table('cuentas',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('contacto_id', sa.Uuid(), nullable=True),
    sa.Column('empresa_id', sa.Uuid(), nullable=True),
    sa.Column('sede_id', sa.Uuid(), nullable=True),
    sa.Column('tipo', sa.String(length=14), nullable=False),
    sa.Column('servicio', sa.String(length=120), nullable=False),
    sa.Column('usuario', sa.String(length=254), nullable=False),
    sa.Column('correo', sa.String(length=254), nullable=False),
    sa.Column('licencias', sa.String(length=500), nullable=False),
    sa.Column('mfa', sa.String(length=2), nullable=False),
    sa.Column('estado', sa.String(length=10), nullable=False),
    sa.Column('ultimo_acceso', sa.DateTime(timezone=True), nullable=True),
    sa.Column('origen', sa.String(length=8), nullable=False),
    sa.Column('ref_externa', sa.String(length=120), nullable=False, server_default=''),
    sa.Column('notas', sa.Text(), nullable=False),
    sa.Column('creado', sa.DateTime(timezone=True), nullable=False),
    sa.Column('actualizado', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['contacto_id'], ['contactos.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['empresa_id'], ['empresas.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['sede_id'], ['sedes.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id'))
    op.create_index('ix_cuentas_tenant_id', 'cuentas', ['tenant_id'])
    op.create_index('ix_cuenta_contacto', 'cuentas', ['tenant_id', 'contacto_id'])
    op.create_index('ix_cuentas_empresa_id', 'cuentas', ['empresa_id'])
    op.create_index('ix_cuentas_sede_id', 'cuentas', ['sede_id'])
    _rls('cuentas')
    op.create_table('bovedas',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('sal', sa.String(length=64), nullable=False),
    sa.Column('iteraciones', sa.Integer(), nullable=False),
    sa.Column('clave_envuelta', sa.Text(), nullable=False),
    sa.Column('creada_por_id', sa.Uuid(), nullable=True),
    sa.Column('creado', sa.DateTime(timezone=True), nullable=False),
    sa.Column('frase_cambiada', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['creada_por_id'], ['usuarios.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', name='uq_boveda_empresa'))
    op.create_index('ix_bovedas_tenant_id', 'bovedas', ['tenant_id'])
    _rls('bovedas')
    op.create_table('credenciales',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('titulo', sa.String(length=160), nullable=False),
    sa.Column('cuenta_id', sa.Uuid(), nullable=True),
    sa.Column('equipo_id', sa.Uuid(), nullable=True),
    sa.Column('contacto_id', sa.Uuid(), nullable=True),
    sa.Column('sede_id', sa.Uuid(), nullable=True),
    sa.Column('cifrado', sa.Text(), nullable=False),
    sa.Column('creado_por_id', sa.Uuid(), nullable=True),
    sa.Column('creado', sa.DateTime(timezone=True), nullable=False),
    sa.Column('actualizado', sa.DateTime(timezone=True), nullable=False),
    sa.Column('actualizado_por_id', sa.Uuid(), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['cuenta_id'], ['cuentas.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['equipo_id'], ['equipos.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['contacto_id'], ['contactos.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['sede_id'], ['sedes.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['creado_por_id'], ['usuarios.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['actualizado_por_id'], ['usuarios.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id'))
    for col in ('tenant_id', 'cuenta_id', 'equipo_id', 'contacto_id', 'sede_id'):
        op.create_index(f'ix_credenciales_{col}', 'credenciales', [col])
    _rls('credenciales')


def downgrade() -> None:
    op.drop_table('credenciales')
    op.drop_table('bovedas')
    op.drop_table('cuentas')
    op.drop_column('usuarios', 'acceso_boveda')
