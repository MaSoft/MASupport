"""Proyectos (tickets vinculados, presupuesto en horas), cronómetros con pausa y hasta dos en marcha por persona,
y diagnóstico de equipos enviado desde el portal

Revisión: 0004
Anterior: 0003
Fecha: 2026-10-17
"""
import os

from alembic import op
import sqlalchemy as sa


revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None

TABLAS_EMPRESA = ("proyectos", "diagnosticos_equipo")
_CONDICION = "tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid"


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
    # Cronómetros: uno por persona y ticket (antes, uno por persona), con estado y tiempo acumulado.
    op.drop_constraint('uq_cronometro_usuario', 'cronometros', type_='unique')
    op.add_column('cronometros', sa.Column('estado', sa.String(length=10), nullable=False, server_default='en_marcha'))
    op.add_column('cronometros', sa.Column('acumulado_seg', sa.Integer(), nullable=False, server_default='0'))
    op.create_unique_constraint('uq_cronometro_ticket', 'cronometros', ['tenant_id', 'usuario_id', 'ticket_id'])

    op.create_table('proyectos',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('numero', sa.Integer(), nullable=False),
    sa.Column('nombre', sa.String(length=160), nullable=False),
    sa.Column('empresa_id', sa.Uuid(), nullable=False),
    sa.Column('descripcion', sa.Text(), nullable=False),
    sa.Column('responsable_id', sa.Uuid(), nullable=True),
    sa.Column('estado', sa.String(length=10), nullable=False),
    sa.Column('minutos_presupuestados', sa.Integer(), nullable=False),
    sa.Column('fecha_inicio', sa.Date(), nullable=True),
    sa.Column('fecha_fin', sa.Date(), nullable=True),
    sa.Column('referencia', sa.String(length=80), nullable=False),
    sa.Column('aviso_nivel', sa.Integer(), nullable=False),
    sa.Column('creado_por_id', sa.Uuid(), nullable=True),
    sa.Column('creado', sa.DateTime(timezone=True), nullable=False),
    sa.Column('cerrado_en', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['empresa_id'], ['empresas.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['responsable_id'], ['usuarios.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['creado_por_id'], ['usuarios.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'numero', name='uq_proyecto_numero')
    )
    op.create_index(op.f('ix_proyectos_tenant_id'), 'proyectos', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_proyectos_empresa_id'), 'proyectos', ['empresa_id'], unique=False)
    op.add_column('tickets', sa.Column('proyecto_id', sa.Uuid(), nullable=True))
    op.create_foreign_key('fk_ticket_proyecto', 'tickets', 'proyectos', ['proyecto_id'], ['id'], ondelete='SET NULL')
    op.create_index(op.f('ix_tickets_proyecto_id'), 'tickets', ['proyecto_id'], unique=False)

    op.create_table('diagnosticos_equipo',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('usuario_id', sa.Uuid(), nullable=False),
    sa.Column('token_hash', sa.String(length=64), nullable=False),
    sa.Column('caduca', sa.DateTime(timezone=True), nullable=False),
    sa.Column('recibido_en', sa.DateTime(timezone=True), nullable=True),
    sa.Column('datos', sa.JSON(), nullable=True),
    sa.Column('ticket_id', sa.Uuid(), nullable=True),
    sa.Column('creado', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['usuario_id'], ['usuarios.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['ticket_id'], ['tickets.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('token_hash')
    )
    op.create_index(op.f('ix_diagnosticos_equipo_tenant_id'), 'diagnosticos_equipo', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_diagnosticos_equipo_usuario_id'), 'diagnosticos_equipo', ['usuario_id'], unique=False)
    _rls()


def downgrade() -> None:
    op.drop_table('diagnosticos_equipo')
    op.drop_index(op.f('ix_tickets_proyecto_id'), table_name='tickets')
    op.drop_constraint('fk_ticket_proyecto', 'tickets', type_='foreignkey')
    op.drop_column('tickets', 'proyecto_id')
    op.drop_table('proyectos')
    op.drop_constraint('uq_cronometro_ticket', 'cronometros', type_='unique')
    op.drop_column('cronometros', 'acumulado_seg')
    op.drop_column('cronometros', 'estado')
    op.create_unique_constraint('uq_cronometro_usuario', 'cronometros', ['tenant_id', 'usuario_id'])
