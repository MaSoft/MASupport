"""Base de conocimiento (artículos y su relación con los tickets), registro de usos de la IA y sugerencia de la IA en
cada ticket

Revisión: 0003
Anterior: 0002
Fecha: 2026-10-17
"""
import os

from alembic import op
import sqlalchemy as sa


revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None

# Mismo aislamiento que en 0001 y 0002: lista fija de las tablas de esta revisión.
TABLAS_EMPRESA = ("articulos_conocimiento", "ticket_articulos", "usos_ia")
_CONDICION = "tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid"
# Búsqueda de texto en español (sin servicios externos). La misma expresión la usa app/servicios/conocimiento.py.
_TEXTO = ("to_tsvector('spanish', coalesce(titulo, '') || ' ' || coalesce(sintomas, '') || ' ' || coalesce(causa, '') || ' ' "
          "|| coalesce(solucion, '') || ' ' || coalesce(etiquetas, '') || ' ' || coalesce(ambito, '') || ' ' || coalesce(categoria, ''))")


def _rls() -> None:
    for tabla in TABLAS_EMPRESA:
        op.execute(f"ALTER TABLE {tabla} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {tabla} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY aislamiento_empresa ON {tabla} USING ({_CONDICION}) WITH CHECK ({_CONDICION})")
    rol = os.environ.get("MASUPPORT_ROL_APP", "masupport_app")
    tablas = ", ".join(TABLAS_EMPRESA)
    op.execute(f"""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{rol}') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON {tablas} TO {rol};
            END IF;
        END $$;""")


def upgrade() -> None:
    op.add_column('tickets', sa.Column('ia', sa.JSON(), nullable=True))
    op.create_table('articulos_conocimiento',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('titulo', sa.String(length=200), nullable=False),
    sa.Column('sintomas', sa.Text(), nullable=False),
    sa.Column('causa', sa.Text(), nullable=False),
    sa.Column('solucion', sa.Text(), nullable=False),
    sa.Column('categoria', sa.String(length=60), nullable=False),
    sa.Column('etiquetas', sa.String(length=300), nullable=False),
    sa.Column('ambito', sa.String(length=200), nullable=False),
    sa.Column('estado', sa.String(length=10), nullable=False),
    sa.Column('publico', sa.Boolean(), nullable=False),
    sa.Column('origen', sa.String(length=10), nullable=False),
    sa.Column('ticket_origen_id', sa.Uuid(), nullable=True),
    sa.Column('creado_por_id', sa.Uuid(), nullable=True),
    sa.Column('revisado_por_id', sa.Uuid(), nullable=True),
    sa.Column('creado', sa.DateTime(timezone=True), nullable=False),
    sa.Column('actualizado', sa.DateTime(timezone=True), nullable=False),
    sa.Column('usos', sa.Integer(), nullable=False),
    sa.Column('aciertos', sa.Integer(), nullable=False),
    sa.Column('fallos', sa.Integer(), nullable=False),
    sa.Column('ultima_vez', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['ticket_origen_id'], ['tickets.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['creado_por_id'], ['usuarios.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['revisado_por_id'], ['usuarios.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_articulos_conocimiento_tenant_id'), 'articulos_conocimiento', ['tenant_id'], unique=False)
    op.create_index('ix_articulo_estado', 'articulos_conocimiento', ['tenant_id', 'estado'], unique=False)
    op.execute(f"CREATE INDEX ix_articulo_busqueda ON articulos_conocimiento USING gin ({_TEXTO})")
    op.create_table('ticket_articulos',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('ticket_id', sa.Uuid(), nullable=False),
    sa.Column('articulo_id', sa.Uuid(), nullable=False),
    sa.Column('automatico', sa.Boolean(), nullable=False),
    sa.Column('resultado', sa.String(length=10), nullable=False),
    sa.Column('por_id', sa.Uuid(), nullable=True),
    sa.Column('creado', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['ticket_id'], ['tickets.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['articulo_id'], ['articulos_conocimiento.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['por_id'], ['usuarios.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('ticket_id', 'articulo_id', name='uq_ticket_articulo')
    )
    op.create_index(op.f('ix_ticket_articulos_tenant_id'), 'ticket_articulos', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_ticket_articulos_ticket_id'), 'ticket_articulos', ['ticket_id'], unique=False)
    op.create_index(op.f('ix_ticket_articulos_articulo_id'), 'ticket_articulos', ['articulo_id'], unique=False)
    op.create_table('usos_ia',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('usuario_id', sa.Uuid(), nullable=True),
    sa.Column('ticket_id', sa.Uuid(), nullable=True),
    sa.Column('funcion', sa.String(length=20), nullable=False),
    sa.Column('proveedor', sa.String(length=20), nullable=False),
    sa.Column('modelo', sa.String(length=80), nullable=False),
    sa.Column('tokens_entrada', sa.Integer(), nullable=False),
    sa.Column('tokens_salida', sa.Integer(), nullable=False),
    sa.Column('ok', sa.Boolean(), nullable=False),
    sa.Column('error', sa.String(length=300), nullable=False),
    sa.Column('creado', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['usuario_id'], ['usuarios.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['ticket_id'], ['tickets.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_usos_ia_tenant_id'), 'usos_ia', ['tenant_id'], unique=False)
    op.create_index('ix_uso_ia_creado', 'usos_ia', ['tenant_id', 'creado'], unique=False)
    _rls()


def downgrade() -> None:
    op.drop_table('usos_ia')
    op.drop_table('ticket_articulos')
    op.execute("DROP INDEX IF EXISTS ix_articulo_busqueda")
    op.drop_table('articulos_conocimiento')
    op.drop_column('tickets', 'ia')
