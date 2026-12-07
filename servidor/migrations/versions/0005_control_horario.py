"""Control horario: registro diario de jornada (art. 34.9 ET) que no se puede modificar ni borrar, y correcciones

Revisión: 0005
Anterior: 0004
Fecha: 2026-10-17
"""
import os

from alembic import op
import sqlalchemy as sa


revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None

TABLAS_EMPRESA = ("fichajes", "correcciones_fichaje")
_CONDICION = "tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid"


def _rls(rol: str) -> None:
    for tabla in TABLAS_EMPRESA:
        op.execute(f"ALTER TABLE {tabla} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {tabla} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY aislamiento_empresa ON {tabla} USING ({_CONDICION}) WITH CHECK ({_CONDICION})")
    # La aplicación solo puede AÑADIR fichajes; las correcciones sí cambian de estado.
    op.execute(f"""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{rol}') THEN
                REVOKE ALL ON fichajes, correcciones_fichaje FROM {rol};
                GRANT SELECT, INSERT ON fichajes TO {rol};
                GRANT SELECT, INSERT, UPDATE ON correcciones_fichaje TO {rol};
            END IF;
        END $$;""")


def upgrade() -> None:
    rol = os.environ.get("MASUPPORT_ROL_APP", "masupport_app")
    op.add_column('usuarios', sa.Column('registra_jornada', sa.Boolean(), nullable=False, server_default='true'))
    op.create_table('fichajes',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('usuario_id', sa.Uuid(), nullable=False),
    sa.Column('usuario_nombre', sa.String(length=120), nullable=False),
    sa.Column('tipo', sa.String(length=10), nullable=False),
    sa.Column('momento', sa.DateTime(timezone=True), nullable=False),
    sa.Column('registrado', sa.DateTime(timezone=True), nullable=False),
    sa.Column('origen', sa.String(length=12), nullable=False),
    sa.Column('ip', sa.String(length=45), nullable=True),
    sa.Column('motivo', sa.String(length=300), nullable=False),
    sa.Column('anula_id', sa.Uuid(), nullable=True),
    sa.Column('correccion_id', sa.Uuid(), nullable=True),
    sa.Column('anterior', sa.String(length=64), nullable=False),
    sa.Column('huella', sa.String(length=64), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['usuario_id'], ['usuarios.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['anula_id'], ['fichajes.id']),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_fichajes_tenant_id'), 'fichajes', ['tenant_id'], unique=False)
    op.create_index('ix_fichaje_usuario_momento', 'fichajes', ['tenant_id', 'usuario_id', 'momento'], unique=False)
    op.create_table('correcciones_fichaje',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('usuario_id', sa.Uuid(), nullable=False),
    sa.Column('solicitado_por_id', sa.Uuid(), nullable=True),
    sa.Column('accion', sa.String(length=8), nullable=False),
    sa.Column('tipo', sa.String(length=10), nullable=False),
    sa.Column('momento', sa.DateTime(timezone=True), nullable=True),
    sa.Column('fichaje_id', sa.Uuid(), nullable=True),
    sa.Column('motivo', sa.String(length=500), nullable=False),
    sa.Column('estado', sa.String(length=10), nullable=False),
    sa.Column('revisado_por_id', sa.Uuid(), nullable=True),
    sa.Column('revisado_en', sa.DateTime(timezone=True), nullable=True),
    sa.Column('respuesta', sa.String(length=500), nullable=False),
    sa.Column('creado', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['usuario_id'], ['usuarios.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['solicitado_por_id'], ['usuarios.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['revisado_por_id'], ['usuarios.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['fichaje_id'], ['fichajes.id']),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_correcciones_fichaje_tenant_id'), 'correcciones_fichaje', ['tenant_id'], unique=False)
    op.create_index(op.f('ix_correcciones_fichaje_usuario_id'), 'correcciones_fichaje', ['usuario_id'], unique=False)
    _rls(rol)
    # Segunda barrera, por si alguien concede permisos de más: el rol de la aplicación nunca cambia ni borra un fichaje.
    # (El borrado en cascada al dar de baja una empresa de soporte lo hace el propietario de la tabla.)
    op.execute(f"""
        CREATE FUNCTION fichajes_inalterables() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF current_user = '{rol}' THEN
                RAISE EXCEPTION 'El registro de jornada no se puede modificar ni borrar: usa una corrección';
            END IF;
            RETURN COALESCE(OLD, NEW);
        END $$;""")
    op.execute("CREATE TRIGGER fichajes_inalterables BEFORE UPDATE OR DELETE ON fichajes FOR EACH ROW EXECUTE FUNCTION fichajes_inalterables()")
    # Conservación: 4 años (art. 34.9 ET). Pasado el plazo se destruyen (minimización, art. 5.1.e RGPD). Es la única
    # vía de borrado y la ejecuta el trabajo diario: función del propietario, solo para la empresa fijada en la sesión.
    op.execute("""
        CREATE FUNCTION purgar_fichajes(limite timestamptz) RETURNS integer LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = public AS $$
        DECLARE n integer;
        BEGIN
            DELETE FROM correcciones_fichaje WHERE creado < limite
                AND tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid;
            DELETE FROM fichajes f WHERE f.momento < limite
                AND f.tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid
                AND NOT EXISTS (SELECT 1 FROM fichajes g WHERE g.anula_id = f.id AND g.momento >= limite)
                AND NOT EXISTS (SELECT 1 FROM correcciones_fichaje c WHERE c.fichaje_id = f.id);
            GET DIAGNOSTICS n = ROW_COUNT;
            RETURN n;
        END $$;""")
    op.execute("REVOKE ALL ON FUNCTION purgar_fichajes(timestamptz) FROM PUBLIC")
    op.execute(f"""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{rol}') THEN
                GRANT EXECUTE ON FUNCTION purgar_fichajes(timestamptz) TO {rol};
            END IF;
        END $$;""")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS purgar_fichajes(timestamptz)")
    op.execute("DROP TRIGGER IF EXISTS fichajes_inalterables ON fichajes")
    op.execute("DROP FUNCTION IF EXISTS fichajes_inalterables()")
    op.drop_table('correcciones_fichaje')
    op.drop_table('fichajes')
    op.drop_column('usuarios', 'registra_jornada')
