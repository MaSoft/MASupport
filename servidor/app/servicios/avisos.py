"""Avisos al personal y a los externos: en la campana de la web siempre; por correo y NTFY respetando su horario.

Desconexión digital (art. 88 LOPDGDD): fuera del horario de la persona, el correo y el NTFY se aplazan al inicio de su
siguiente jornada. Solo si la persona lo activa en su perfil, lo URGENTE sale también fuera de horario.
"""

from __future__ import annotations

import logging
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ajustes_empresa import ajuste
from app.modelos import Notificacion, Tenant, Usuario
from app.seguridad.cifrado import descifrar

log = logging.getLogger("masupport.avisos")


def horario_de(tenant: Tenant, usuario: Usuario) -> dict:
    return usuario.horario or ajuste(tenant, "horario")


def _hhmm(texto: str, defecto: time) -> time:
    try:
        h, m = texto.split(":")
        return time(int(h), int(m))
    except (ValueError, AttributeError):
        return defecto


def proximo_inicio(tenant: Tenant, usuario: Usuario, momento: datetime) -> datetime:
    """``momento`` si está dentro del horario; si no, el inicio de su siguiente jornada."""
    h = horario_de(tenant, usuario)
    dias = set(h.get("dias") or [0, 1, 2, 3, 4])
    ini, fin = _hhmm(h.get("inicio", "08:00"), time(8)), _hhmm(h.get("fin", "17:00"), time(17))
    zona = ZoneInfo(tenant.zona_horaria or "Europe/Madrid")
    local = momento.astimezone(zona)
    if local.weekday() in dias and ini <= local.time() < fin:
        return momento
    d = local.date()
    for i in range(8):
        dia = d + timedelta(days=i)
        if dia.weekday() not in dias:
            continue
        candidato = datetime.combine(dia, ini, zona)
        if candidato > local:
            return candidato.astimezone(timezone.utc)
    return momento


def notificar(db: Session, tenant: Tenant, usuario: Usuario | None, titulo: str, texto: str = "", enlace: str = "",
              urgente: bool = False) -> None:
    if usuario is None or not usuario.activo:
        return
    momento = datetime.now(timezone.utc)
    if not (urgente and usuario.urgentes_fuera_horario):
        momento = proximo_inicio(tenant, usuario, momento)
    db.add(Notificacion(tenant_id=tenant.id, usuario_id=usuario.id, titulo=titulo[:160], texto=texto[:500],
                        enlace=enlace[:300], urgente=urgente, enviar_desde=momento))


def notificar_varios(db: Session, tenant: Tenant, usuarios, titulo: str, texto: str = "", enlace: str = "",
                     urgente: bool = False, excepto=None) -> None:
    vistos = set()
    for u in usuarios:
        if u is None or u.id in vistos or (excepto is not None and u.id == excepto):
            continue
        vistos.add(u.id)
        notificar(db, tenant, u, titulo, texto, enlace, urgente)


def coordinadores(db: Session, tenant_id, sede_id=None) -> list[Usuario]:
    """Administradores y coordinadores. Con ``sede_id`` (IT interno con sedes, 0.23.0), solo los coordinadores que
    atienden esa sede (la tienen asignada o no tienen ninguna); los administradores, siempre."""
    lista = list(db.execute(select(Usuario).where(Usuario.tenant_id == tenant_id, Usuario.activo.is_(True),
                                                  Usuario.rol.in_(("admin", "coordinador")))).scalars())
    if sede_id is None:
        return lista
    from app.servicios import sedes
    atienden = sedes.atienden(db, tenant_id, sede_id)
    return [u for u in lista if u.rol == "admin" or u.id in atienden]


def enviar_ntfy(tenant: Tenant, tema: str, titulo: str, texto: str, enlace: str, urgente: bool) -> None:
    servidor = (ajuste(tenant, "ntfy_servidor") or "https://ntfy.sh").rstrip("/")
    if not servidor.startswith("https://"):
        return
    cabeceras = {"Title": titulo.encode("utf-8").decode("latin-1", "ignore"), "Priority": "5" if urgente else "3"}
    if enlace:
        cabeceras["Click"] = enlace
    token = descifrar(ajuste(tenant, "ntfy_token_cifrado"), "ntfy")
    if token:
        cabeceras["Authorization"] = f"Bearer {token}"
    try:
        httpx.post(f"{servidor}/{tema}", content=texto.encode("utf-8"), headers=cabeceras, timeout=10)
    except httpx.HTTPError as e:
        log.warning("NTFY no enviado: %s", e)
