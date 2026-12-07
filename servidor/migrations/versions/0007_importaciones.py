"""Exportación e importación de datos: referencia de origen (sin duplicados al repetir) e importaciones

Revisión: 0007
Anterior: 0006
Fecha: 2026-10-17
"""
import os

from alembic import op
import sqlalchemy as sa


revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None

_CONDICION = "tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid"
_CON_REF = ("empresas", "contactos", "tickets", "articulos_conocimiento")


def upgrade() -> None:
    for tabla in _CON_REF:
        op.add_column(tabla, sa.Column('ref_externa', sa.String(length=120), nullable=False, server_default=''))
        # Única por empresa de soporte, solo si la hay: lo creado a mano no lleva referencia.
        op.create_index(f'uq_{tabla}_ref_externa', tabla, ['tenant_id', 'ref_externa'], unique=True,
                        postgresql_where=sa.text("ref_externa <> ''"))
    op.create_table('importaciones',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('creado_por_id', sa.Uuid(), nullable=True),
    sa.Column('via', sa.String(length=12), nullable=False),
    sa.Column('programa', sa.String(length=20), nullable=False),
    sa.Column('nombre', sa.String(length=200), nullable=False),
    sa.Column('estado', sa.String(length=10), nullable=False),
    sa.Column('que', sa.JSON(), nullable=False),
    sa.Column('conjuntos', sa.JSON(), nullable=False),
    sa.Column('progreso', sa.JSON(), nullable=False),
    sa.Column('registro', sa.Text(), nullable=False),
    sa.Column('credenciales', sa.Text(), nullable=False),
    sa.Column('archivo', sa.String(length=300), nullable=False),
    sa.Column('creado', sa.DateTime(timezone=True), nullable=False),
    sa.Column('terminado', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['creado_por_id'], ['usuarios.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_importaciones_tenant_id'), 'importaciones', ['tenant_id'], unique=False)
    op.execute("ALTER TABLE importaciones ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE importaciones FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY aislamiento_empresa ON importaciones USING ({_CONDICION}) WITH CHECK ({_CONDICION})")
    rol = os.environ.get("MASUPPORT_ROL_APP", "masupport_app")
    op.execute(f"""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{rol}') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON importaciones TO {rol};
            END IF;
        END $$;""")


def downgrade() -> None:
    op.drop_table('importaciones')
    for tabla in _CON_REF:
        op.drop_index(f'uq_{tabla}_ref_externa', table_name=tabla)
        op.drop_column(tabla, 'ref_externa')
