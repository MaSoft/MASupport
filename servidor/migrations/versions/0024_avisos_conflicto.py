"""Avisos permanentes al administrador de los escalados por «Situación de conflicto» (con captura si se borra el ticket).

Los escalados de conflicto que ya existen reciben su aviso.

Revisión: 0024
Anterior: 0023
Fecha: 2026-10-18
"""
import os

from alembic import op
import sqlalchemy as sa


revision = '0024'
down_revision = '0023'
branch_labels = None
depends_on = None

_CONDICION = "tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid"
# Tablas que se leen o escriben para crear los avisos de los conflictos que ya hay (con FORCE RLS no se vería nada).
_LEIDAS = ("escalados", "tickets", "usuarios", "empresas")


def upgrade() -> None:
    op.create_table('avisos_conflicto',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('ticket_id', sa.Uuid(), nullable=True),
    sa.Column('escalado_id', sa.Uuid(), nullable=True),
    sa.Column('ticket_codigo', sa.String(24), nullable=False, server_default=''),
    sa.Column('ticket_asunto', sa.String(250), nullable=False, server_default=''),
    sa.Column('empresa_nombre', sa.String(200), nullable=False, server_default=''),
    sa.Column('tecnico_nombre', sa.String(160), nullable=False, server_default=''),
    sa.Column('por_id', sa.Uuid(), nullable=True),
    sa.Column('por_nombre', sa.String(160), nullable=False, server_default=''),
    sa.Column('motivo', sa.Text(), nullable=False, server_default=''),
    sa.Column('creado', sa.DateTime(timezone=True), nullable=False),
    sa.Column('captura', sa.JSON(), nullable=True),
    sa.Column('capturado_en', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revisado_en', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revisado_por_nombre', sa.String(160), nullable=False, server_default=''),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['ticket_id'], ['tickets.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['escalado_id'], ['escalados.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['por_id'], ['usuarios.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id'))
    op.create_index('ix_avisos_conflicto_tenant_id', 'avisos_conflicto', ['tenant_id'])
    op.create_index('ix_avisos_conflicto_ticket_id', 'avisos_conflicto', ['ticket_id'])
    # Los conflictos que ya existen: su aviso con los datos de ahora (antes de activar la seguridad por filas de la tabla).
    for t in _LEIDAS:
        op.execute(f"ALTER TABLE {t} NO FORCE ROW LEVEL SECURITY")
    op.execute("""
        INSERT INTO avisos_conflicto (id, tenant_id, ticket_id, escalado_id, ticket_codigo, ticket_asunto, empresa_nombre,
                                      tecnico_nombre, por_id, por_nombre, motivo, creado, revisado_por_nombre)
        SELECT gen_random_uuid(), e.tenant_id, e.ticket_id, e.id, t.codigo, t.asunto, coalesce(em.nombre, ''),
               coalesce(ua.nombre, ''), e.por_id, coalesce(up.nombre, ''), e.motivo, e.creado, ''
        FROM escalados e JOIN tickets t ON t.id = e.ticket_id
        LEFT JOIN empresas em ON em.id = t.empresa_id
        LEFT JOIN usuarios ua ON ua.id = t.asignado_id
        LEFT JOIN usuarios up ON up.id = e.por_id
        WHERE e.tipo = 'conflicto'""")
    for t in _LEIDAS:
        op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE avisos_conflicto ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE avisos_conflicto FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY aislamiento_empresa ON avisos_conflicto USING ({_CONDICION}) WITH CHECK ({_CONDICION})")
    # Sin DELETE para la aplicación (los permisos por defecto de la 0001 lo darían): el aviso es permanente. Las acciones
    # de las claves ajenas (SET NULL al borrar el ticket) las hace el propietario.
    rol = os.environ.get("MASUPPORT_ROL_APP", "masupport_app")
    op.execute(f"""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{rol}') THEN
                GRANT SELECT, INSERT, UPDATE ON avisos_conflicto TO {rol};
                REVOKE DELETE, TRUNCATE ON avisos_conflicto FROM {rol};
            END IF;
        END $$;""")


def downgrade() -> None:
    op.drop_table('avisos_conflicto')
