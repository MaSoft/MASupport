"""Escalado de tickets, destacados y seguimiento personales, archivos y técnicos de los proyectos

Revisión: 0013
Anterior: 0012
Fecha: 2026-10-18
"""
import os

from alembic import op
import sqlalchemy as sa


revision = '0013'
down_revision = '0012'
branch_labels = None
depends_on = None

_CONDICION = "tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid"
_TABLAS = ("escalados", "ticket_marcas", "ticket_novedades", "proyecto_tecnicos")


def _base(nombre, *columnas):
    op.create_table(nombre,
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    *columnas,
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'))
    op.create_index(op.f(f'ix_{nombre}_tenant_id'), nombre, ['tenant_id'], unique=False)


def upgrade() -> None:
    _base('escalados',
          sa.Column('ticket_id', sa.Uuid(), sa.ForeignKey('tickets.id', ondelete='CASCADE'), nullable=False, index=True),
          sa.Column('tipo', sa.String(length=15), nullable=False),
          sa.Column('motivo', sa.Text(), nullable=False),
          sa.Column('por_id', sa.Uuid(), sa.ForeignKey('usuarios.id', ondelete='SET NULL'), nullable=True),
          sa.Column('creado', sa.DateTime(timezone=True), nullable=False),
          sa.Column('atendido_en', sa.DateTime(timezone=True), nullable=True),
          sa.Column('atendido_por_id', sa.Uuid(), sa.ForeignKey('usuarios.id', ondelete='SET NULL'), nullable=True),
          sa.Column('respuesta', sa.Text(), nullable=False))
    _base('ticket_marcas',
          sa.Column('usuario_id', sa.Uuid(), sa.ForeignKey('usuarios.id', ondelete='CASCADE'), nullable=False, index=True),
          sa.Column('ticket_id', sa.Uuid(), sa.ForeignKey('tickets.id', ondelete='CASCADE'), nullable=False, index=True),
          sa.Column('tipo', sa.String(length=12), nullable=False),
          sa.Column('nota', sa.Text(), nullable=False),
          sa.Column('archivado', sa.Boolean(), nullable=False),
          sa.Column('creado', sa.DateTime(timezone=True), nullable=False),
          sa.UniqueConstraint('usuario_id', 'ticket_id', 'tipo', name='uq_ticket_marca'))
    _base('ticket_novedades',
          sa.Column('usuario_id', sa.Uuid(), sa.ForeignKey('usuarios.id', ondelete='CASCADE'), nullable=False, index=True),
          sa.Column('ticket_id', sa.Uuid(), sa.ForeignKey('tickets.id', ondelete='CASCADE'), nullable=False, index=True),
          sa.Column('texto', sa.String(length=300), nullable=False),
          sa.Column('leida', sa.Boolean(), nullable=False),
          sa.Column('creado', sa.DateTime(timezone=True), nullable=False))
    _base('proyecto_tecnicos',
          sa.Column('proyecto_id', sa.Uuid(), sa.ForeignKey('proyectos.id', ondelete='CASCADE'), nullable=False, index=True),
          sa.Column('usuario_id', sa.Uuid(), sa.ForeignKey('usuarios.id', ondelete='CASCADE'), nullable=False, index=True),
          sa.UniqueConstraint('proyecto_id', 'usuario_id', name='uq_proyecto_tecnico'))
    op.add_column('adjuntos', sa.Column('proyecto_id', sa.Uuid(), nullable=True))
    op.create_foreign_key('fk_adjuntos_proyecto', 'adjuntos', 'proyectos', ['proyecto_id'], ['id'], ondelete='CASCADE')
    op.create_index(op.f('ix_adjuntos_proyecto_id'), 'adjuntos', ['proyecto_id'], unique=False)
    op.add_column('proyectos', sa.Column('notas_equipo', sa.Text(), nullable=False, server_default=''))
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
    op.drop_column('proyectos', 'notas_equipo')
    op.drop_index(op.f('ix_adjuntos_proyecto_id'), table_name='adjuntos')
    op.drop_constraint('fk_adjuntos_proyecto', 'adjuntos', type_='foreignkey')
    op.drop_column('adjuntos', 'proyecto_id')
    for tabla in reversed(_TABLAS):
        op.drop_table(tabla)
