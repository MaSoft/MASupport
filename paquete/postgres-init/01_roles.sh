#!/bin/sh
# Solo se ejecuta la primera vez (base de datos vacía). Crea los dos roles de MASupport:
#  - masupport_owner: propietario de las tablas (lo usa únicamente el servicio «migrar»).
#  - masupport_app:   la aplicación; sin BYPASSRLS, sin crear tablas ni roles.
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<SQL
CREATE ROLE masupport_owner LOGIN PASSWORD '${MASUPPORT_OWNER_PASSWORD}' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE ROLE masupport_app   LOGIN PASSWORD '${MASUPPORT_APP_PASSWORD}'   NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
ALTER DATABASE ${POSTGRES_DB} OWNER TO masupport_owner;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
ALTER SCHEMA public OWNER TO masupport_owner;
GRANT USAGE ON SCHEMA public TO masupport_app;
REVOKE CREATE ON SCHEMA public FROM masupport_app;
SQL
