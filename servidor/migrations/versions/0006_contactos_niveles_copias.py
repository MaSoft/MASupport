"""Niveles de contacto (usuario, autorizado, directivo) y personas en copia de un ticket

Revisión: 0006
Anterior: 0005
Fecha: 2026-10-17
"""
import os

from alembic import op
import sqlalchemy as sa


revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None

_CONDICION = "tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid"


def upgrade() -> None:
    op.add_column('contactos', sa.Column('nivel', sa.String(length=10), nullable=False, server_default='usuario'))
    # Los contactos que ya existían veían «Pedidos» y «Equipos» en el portal: pasan a «autorizado» para no perderlo.
    # La tabla tiene RLS forzada (también para el propietario) y aquí no hay app.tenant_id: sin quitar FORCE un
    # momento, el UPDATE no vería ninguna fila. Va dentro de la transacción de la migración.
    op.execute("ALTER TABLE contactos NO FORCE ROW LEVEL SECURITY")
    op.execute("UPDATE contactos SET nivel = 'autorizado'")
    op.execute("ALTER TABLE contactos FORCE ROW LEVEL SECURITY")
    op.create_table('ticket_copias',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('ticket_id', sa.Uuid(), nullable=False),
    sa.Column('contacto_id', sa.Uuid(), nullable=True),
    sa.Column('email', sa.String(length=254), nullable=False),
    sa.Column('nombre', sa.String(length=160), nullable=False),
    sa.Column('puesto_por', sa.String(length=160), nullable=False),
    sa.Column('creado', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['ticket_id'], ['tickets.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['contacto_id'], ['contactos.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('ticket_id', 'email', name='uq_ticket_copia')
    )
    op.create_index(op.f('ix_ticket_copias_tenant_id'), 'ticket_copias', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_ticket_copias_ticket_id'), 'ticket_copias', ['ticket_id'], unique=False)
    op.create_index(op.f('ix_ticket_copias_contacto_id'), 'ticket_copias', ['contacto_id'], unique=False)
    op.execute("ALTER TABLE ticket_copias ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE ticket_copias FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY aislamiento_empresa ON ticket_copias USING ({_CONDICION}) WITH CHECK ({_CONDICION})")
    rol = os.environ.get("MASUPPORT_ROL_APP", "masupport_app")
    op.execute(f"""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{rol}') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON ticket_copias TO {rol};
            END IF;
        END $$;""")


def downgrade() -> None:
    op.drop_table('ticket_copias')
    op.drop_column('contactos', 'nivel')
