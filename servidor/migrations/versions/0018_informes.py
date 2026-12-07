"""Informes en PDF para clientes con aprobación, responsables que los reciben y adjunto en el correo saliente

Revisión: 0018
Anterior: 0017
Fecha: 2026-10-18
"""
import os

from alembic import op
import sqlalchemy as sa


revision = '0018'
down_revision = '0017'
branch_labels = None
depends_on = None

_CONDICION = "tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid"


def upgrade() -> None:
    op.create_table('informes',
                    sa.Column('id', sa.Uuid(), nullable=False),
                    sa.Column('tenant_id', sa.Uuid(), nullable=False),
                    sa.Column('numero', sa.Integer(), nullable=False),
                    sa.Column('tipo', sa.String(length=10), nullable=False),
                    sa.Column('empresa_id', sa.Uuid(), sa.ForeignKey('empresas.id', ondelete='CASCADE'), nullable=False, index=True),
                    sa.Column('proyecto_id', sa.Uuid(), sa.ForeignKey('proyectos.id', ondelete='CASCADE'), nullable=True),
                    sa.Column('ticket_id', sa.Uuid(), sa.ForeignKey('tickets.id', ondelete='CASCADE'), nullable=True),
                    sa.Column('desde', sa.Date(), nullable=True),
                    sa.Column('hasta', sa.Date(), nullable=True),
                    sa.Column('nota', sa.Text(), nullable=False),
                    sa.Column('destinatarios', sa.JSON(), nullable=False),
                    sa.Column('estado', sa.String(length=10), nullable=False),
                    sa.Column('creado_por_id', sa.Uuid(), sa.ForeignKey('usuarios.id', ondelete='SET NULL'), nullable=True),
                    sa.Column('creado', sa.DateTime(timezone=True), nullable=False),
                    sa.Column('solicitado_en', sa.DateTime(timezone=True), nullable=True),
                    sa.Column('revisado_por_id', sa.Uuid(), sa.ForeignKey('usuarios.id', ondelete='SET NULL'), nullable=True),
                    sa.Column('revisado_en', sa.DateTime(timezone=True), nullable=True),
                    sa.Column('motivo_rechazo', sa.Text(), nullable=False),
                    sa.Column('enviado_en', sa.DateTime(timezone=True), nullable=True),
                    sa.Column('pdf_ruta', sa.String(length=300), nullable=True),
                    sa.Column('pdf_sha256', sa.String(length=64), nullable=False),
                    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
                    sa.PrimaryKeyConstraint('id'),
                    sa.UniqueConstraint('tenant_id', 'numero', name='uq_informe_numero'))
    op.create_index(op.f('ix_informes_tenant_id'), 'informes', ['tenant_id'], unique=False)
    op.add_column('contactos', sa.Column('recibe_informes', sa.Boolean(), nullable=False, server_default='false'))
    op.add_column('correos_salientes', sa.Column('adjunto_ruta', sa.String(length=300), nullable=False, server_default=''))
    op.add_column('correos_salientes', sa.Column('adjunto_nombre', sa.String(length=200), nullable=False, server_default=''))
    rol = os.environ.get("MASUPPORT_ROL_APP", "masupport_app")
    op.execute("ALTER TABLE informes ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE informes FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY aislamiento_empresa ON informes USING ({_CONDICION}) WITH CHECK ({_CONDICION})")
    op.execute(f"""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{rol}') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON informes TO {rol};
            END IF;
        END $$;""")


def downgrade() -> None:
    op.drop_column('correos_salientes', 'adjunto_nombre')
    op.drop_column('correos_salientes', 'adjunto_ruta')
    op.drop_column('contactos', 'recibe_informes')
    op.drop_table('informes')
