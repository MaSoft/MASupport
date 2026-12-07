"""Configuración de MASupport (variables de entorno o .env). Ningún secreto en el código."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Ajustes(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "development"
    # Clave para firmar (CSRF, enlaces) y para derivar la de cifrado de secretos guardados (HKDF).
    app_secret_key: str
    jwt_secret_key: str
    jwt_expire_minutes: int = 600

    # Conexión de la aplicación: rol SIN permiso para saltarse la seguridad por filas (RLS).
    database_url: str
    # Conexión de las migraciones (rol propietario de las tablas). Si falta, se usa database_url.
    database_url_migraciones: str | None = None
    redis_url: str | None = None

    # Dominio BASE del servicio: ahí está /plataforma (superadministrador), cada empresa recibe al darla de alta su dirección
    # automática «nombre.<base>» (DNS comodín *.<base>) y a él apuntan los CNAME de sus dominios propios. No es de ninguna
    # empresa (0.22.0, decisión del usuario del 20/10/2026: masupport.es).
    plataforma_host: str = "masupport.es"
    # Esquema público (https fuera de desarrollo) para los enlaces de los correos.
    esquema_publico: str = "https"

    almacen_ruta: Path = Path("./almacen")
    adjunto_max_bytes: int = 15 * 1024 * 1024
    peticion_max_bytes: int = 40 * 1024 * 1024

    # Correo de la plataforma (invitaciones de superadministración y avisos si una empresa no tiene buzón propio).
    smtp_host: str | None = None
    smtp_puerto: int = 587
    smtp_usuario: str | None = None
    smtp_clave: str | None = None
    smtp_remitente: str | None = None
    smtp_seguridad: str = "starttls"  # starttls | ssl | ninguna

    trabajos_ciclo_segundos: int = 60

    @model_validator(mode="after")
    def _validar(self) -> "Ajustes":
        if self.smtp_seguridad not in ("starttls", "ssl", "ninguna"):
            raise ValueError("SMTP_SEGURIDAD debe ser starttls, ssl o ninguna")
        self.plataforma_host = self.plataforma_host.strip().lower()
        if self.app_env == "development":
            return self
        # Fuera de desarrollo no se arranca con claves cortas o de ejemplo: con ellas cualquiera podría firmar
        # sesiones o descifrar las contraseñas de los buzones guardadas.
        for nombre in ("app_secret_key", "jwt_secret_key"):
            valor = getattr(self, nombre)
            if len(valor) < 32 or valor.startswith("cambia-esto"):
                raise ValueError(f"{nombre.upper()} debe ser un valor aleatorio propio de al menos 32 caracteres")
        if self.app_secret_key == self.jwt_secret_key:
            raise ValueError("APP_SECRET_KEY y JWT_SECRET_KEY deben ser distintas")
        if self.esquema_publico != "https":
            raise ValueError("ESQUEMA_PUBLICO debe ser https fuera de desarrollo")
        return self

    @property
    def produccion(self) -> bool:
        return self.app_env != "development"


@lru_cache
def ajustes() -> Ajustes:
    return Ajustes()
