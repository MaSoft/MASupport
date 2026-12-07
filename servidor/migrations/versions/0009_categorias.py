"""Categorías de ticket (lista de cada empresa de soporte) y tipo «notificación»

Revisión: 0009
Anterior: 0008
Fecha: 2026-10-17
"""
import os

from alembic import op
import sqlalchemy as sa


revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None

_CONDICION = "tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid"


def upgrade() -> None:
    op.create_table('categorias',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('nombre', sa.String(length=60), nullable=False),
    sa.Column('orden', sa.Integer(), nullable=False),
    sa.Column('activa', sa.Boolean(), nullable=False),
    sa.Column('creado', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'nombre', name='uq_categoria_nombre')
    )
    op.create_index(op.f('ix_categorias_tenant_id'), 'categorias', ['tenant_id'], unique=False)
    op.add_column('tickets', sa.Column('categoria_id', sa.Uuid(), nullable=True))
    op.create_foreign_key('fk_tickets_categoria', 'tickets', 'categorias', ['categoria_id'], ['id'], ondelete='SET NULL')
    op.create_index(op.f('ix_tickets_categoria_id'), 'tickets', ['categoria_id'], unique=False)
    op.execute("ALTER TABLE categorias ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE categorias FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY aislamiento_empresa ON categorias USING ({_CONDICION}) WITH CHECK ({_CONDICION})")
    rol = os.environ.get("MASUPPORT_ROL_APP", "masupport_app")
    op.execute(f"""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{rol}') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON categorias TO {rol};
            END IF;
        END $$;""")


def downgrade() -> None:
    op.drop_index(op.f('ix_tickets_categoria_id'), table_name='tickets')
    op.drop_constraint('fk_tickets_categoria', 'tickets', type_='foreignkey')
    op.drop_column('tickets', 'categoria_id')
    op.drop_table('categorias')
