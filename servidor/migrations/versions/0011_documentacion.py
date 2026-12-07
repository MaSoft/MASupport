"""Documentación al personal: envíos de administración (nóminas, vacaciones, avisos…) con lectura y aceptación

Revisión: 0011
Anterior: 0010
Fecha: 2026-10-17
"""
import os

from alembic import op
import sqlalchemy as sa


revision = '0011'
down_revision = '0010'
branch_labels = None
depends_on = None

_CONDICION = "tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid"
_TABLAS = ("documentos", "documento_destinatarios")


def upgrade() -> None:
    op.create_table('documentos',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('tipo', sa.String(length=15), nullable=False),
    sa.Column('titulo', sa.String(length=200), nullable=False),
    sa.Column('texto', sa.Text(), nullable=False),
    sa.Column('pide_aceptacion', sa.Boolean(), nullable=False),
    sa.Column('archivo_nombre', sa.String(length=200), nullable=False),
    sa.Column('archivo_mime', sa.String(length=100), nullable=False),
    sa.Column('archivo_tamano', sa.Integer(), nullable=False),
    sa.Column('archivo_ruta', sa.String(length=300), nullable=False),
    sa.Column('archivo_sha256', sa.String(length=64), nullable=False),
    sa.Column('enviado_por_id', sa.Uuid(), nullable=True),
    sa.Column('retirado_en', sa.DateTime(timezone=True), nullable=True),
    sa.Column('retirado_por_id', sa.Uuid(), nullable=True),
    sa.Column('creado', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['enviado_por_id'], ['usuarios.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['retirado_por_id'], ['usuarios.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_documentos_tenant_id'), 'documentos', ['tenant_id'], unique=False)
    op.create_table('documento_destinatarios',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('documento_id', sa.Uuid(), nullable=False),
    sa.Column('usuario_id', sa.Uuid(), nullable=False),
    sa.Column('abierto_en', sa.DateTime(timezone=True), nullable=True),
    sa.Column('leido_en', sa.DateTime(timezone=True), nullable=True),
    sa.Column('leido_ip', sa.String(length=45), nullable=False),
    sa.Column('respuesta', sa.String(length=12), nullable=False),
    sa.Column('respuesta_en', sa.DateTime(timezone=True), nullable=True),
    sa.Column('respuesta_ip', sa.String(length=45), nullable=False),
    sa.Column('comentario', sa.Text(), nullable=False),
    sa.Column('aviso_sin_leer_en', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['documento_id'], ['documentos.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['usuario_id'], ['usuarios.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('documento_id', 'usuario_id', name='uq_documento_destinatario')
    )
    op.create_index(op.f('ix_documento_destinatarios_tenant_id'), 'documento_destinatarios', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_documento_destinatarios_documento_id'), 'documento_destinatarios', ['documento_id'], unique=False)
    op.create_index(op.f('ix_documento_destinatarios_usuario_id'), 'documento_destinatarios', ['usuario_id'], unique=False)
    rol = os.environ.get("MASUPPORT_ROL_APP", "masupport_app")
    for tabla in _TABLAS:
        op.execute(f"ALTER TABLE {tabla} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {tabla} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY aislamiento_empresa ON {tabla} USING ({_CONDICION}) WITH CHECK ({_CONDICION})")
        op.execute(f"""
            DO $$ BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{rol}') THEN
                    GRANT SELECT, INSERT, UPDATE, DELETE ON {tabla} TO {rol};
                END IF;
            END $$;""")


def downgrade() -> None:
    op.drop_table('documento_destinatarios')
    op.drop_table('documentos')
