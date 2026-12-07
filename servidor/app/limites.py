"""Límite de peticiones por IP (inicio de sesión, recuperación, API de vinculación). Con REDIS_URL se comparte entre
procesos; sin él, en memoria (desarrollo)."""

from slowapi import Limiter
from slowapi.util import get_remote_address

from app.config import ajustes

limitador = Limiter(key_func=get_remote_address, storage_uri=ajustes().redis_url or "memory://",
                    default_limits=[], headers_enabled=False)
