"""IT interino como rol propio (usuario del equipo atado a una empresa cliente) en lugar de nivel de contacto.

Los contactos que tenían el nivel «it_interino» pasan a «usuario»: el IT del cliente se da de alta ahora en
Administración › Equipo con el rol «IT interino» y su empresa.

Revisión: 0022
Anterior: 0021
Fecha: 2026-10-18
"""
from alembic import op
import sqlalchemy as sa


revision = '0022'
down_revision = '0021'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('usuarios', sa.Column('empresa_id', sa.Uuid(), nullable=True))
    op.create_foreign_key('fk_usuario_empresa', 'usuarios', 'empresas', ['empresa_id'], ['id'], ondelete='SET NULL')
    op.create_index('ix_usuarios_empresa_id', 'usuarios', ['empresa_id'])
    # Con FORCE RLS y sin app.tenant_id, el UPDATE no vería ninguna fila (ni siquiera el propietario): se quita y se pone.
    op.execute("ALTER TABLE contactos NO FORCE ROW LEVEL SECURITY")
    op.execute("UPDATE contactos SET nivel = 'usuario' WHERE nivel = 'it_interino'")
    op.execute("ALTER TABLE contactos FORCE ROW LEVEL SECURITY")


def downgrade() -> None:
    # Las cuentas con el rol it_interino se dan de baja: la versión anterior no conoce ese rol.
    op.execute("ALTER TABLE usuarios NO FORCE ROW LEVEL SECURITY")
    op.execute("UPDATE usuarios SET activo = false WHERE rol = 'it_interino'")
    op.execute("ALTER TABLE usuarios FORCE ROW LEVEL SECURITY")
    op.drop_index('ix_usuarios_empresa_id', 'usuarios')
    op.drop_constraint('fk_usuario_empresa', 'usuarios', type_='foreignkey')
    op.drop_column('usuarios', 'empresa_id')
