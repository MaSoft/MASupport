"""Numeración de tickets: el administrador elige UNA VEZ el formato (prefijo y dígitos) y el número de comienzo, y los
tickets que ya existen se renumeran a ese formato.

- El código visible es «prefijo + número con ceros» (p. ej. «INC-001000»); sin prefijo, «#001000». Sin elegir formato,
  «#12» como siempre.
- El comienzo tiene que ser MAYOR que el número más alto que ya existe: así ningún número antiguo pasa a ser otro ticket
  (una respuesta a un correo viejo con «[#12]» acabaría en el ticket de otro cliente). Cada ticket guarda su número
  anterior («numero_anterior»): los enlaces y correos antiguos siguen llevando a él.
- Las rutas, la API y la aplicación móvil siguen usando el número entero; solo cambia lo que se ve.
- No se tocan los informes PDF ya aprobados (documentos enviados) ni los textos antiguos del historial.
- Queda bloqueado al aplicarlo (Tenant.ajustes["numeracion"]), con fecha, quién y cuántos tickets se renumeraron."""

from __future__ import annotations

import re
from datetime import datetime, timezone

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.modelos import ContadorTicket, Tenant, Ticket

PREFIJO = re.compile(r"^[A-Za-z][A-Za-z0-9-]{0,9}$")
MAX_DIGITOS = 8
MAX_NUMERO = 99_999_999


class ErrorNumeracion(Exception):
    pass


def config(tenant: Tenant) -> dict | None:
    """Formato aplicado de la empresa, o None si sigue con «#número»."""
    n = (tenant.ajustes or {}).get("numeracion")
    return n if isinstance(n, dict) and n.get("aplicada_en") else None


def formatear(numero: int, prefijo: str = "", digitos: int = 1) -> str:
    return (prefijo or "#") + str(numero).zfill(max(1, digitos))


def codigo(tenant: Tenant, numero: int) -> str:
    c = config(tenant)
    return formatear(numero, c["prefijo"], c["digitos"]) if c else f"#{numero}"


def validar(prefijo: str, digitos, inicio) -> tuple[str, int, int]:
    """Comprueba lo que llega del formulario; lanza ErrorNumeracion con un texto para el administrador."""
    prefijo = (prefijo or "").strip()
    if prefijo and not PREFIJO.match(prefijo):
        raise ErrorNumeracion("El prefijo empieza por una letra y lleva hasta 10 letras, números o guiones (p. ej. «INC-»).")
    if prefijo and prefijo[-1].isdigit():
        raise ErrorNumeracion("El prefijo no puede acabar en un número (no se distinguiría del número del ticket); "
                              "termínalo en letra o en guion, p. ej. «T2-».")
    try:
        digitos, inicio = int(str(digitos)), int(str(inicio))
    except ValueError:
        raise ErrorNumeracion("Los dígitos y el número de comienzo tienen que ser números enteros.") from None
    if not 1 <= digitos <= MAX_DIGITOS:
        raise ErrorNumeracion(f"Los dígitos van de 1 a {MAX_DIGITOS}.")
    if not 1 <= inicio <= MAX_NUMERO:
        raise ErrorNumeracion(f"El comienzo va de 1 a {MAX_NUMERO:,}.".replace(",", "."))
    return prefijo, digitos, inicio


def resumen(db: Session, tenant: Tenant) -> dict:
    """Cuántos tickets hay y el número más bajo y más alto (para el formulario y la confirmación)."""
    total, minimo, maximo = db.execute(select(func.count(), func.min(Ticket.numero), func.max(Ticket.numero))
                                       .where(Ticket.tenant_id == tenant.id)).one()
    contador = db.execute(select(ContadorTicket.ultimo).where(ContadorTicket.tenant_id == tenant.id)).scalar() or 0
    # El contador cuenta también números ya usados por tickets borrados: el comienzo tiene que superar los dos.
    return {"total": int(total or 0), "minimo": minimo, "maximo": max(int(maximo or 0), int(contador)),
            "minimo_inicio": max(int(maximo or 0), int(contador)) + 1}


def aplicar(db: Session, tenant: Tenant, prefijo: str, digitos, inicio, actor_nombre: str) -> dict:
    """Aplica el formato y renumera los tickets existentes, en orden, desde «inicio». Una sola vez por empresa."""
    if config(tenant):
        raise ErrorNumeracion("La numeración ya se eligió y no se puede cambiar.")
    prefijo, digitos, inicio = validar(prefijo, digitos, inicio)
    # Bloquea el contador: mientras se renumera no se puede crear ningún ticket con un número a medias.
    fila = db.execute(select(ContadorTicket).where(ContadorTicket.tenant_id == tenant.id).with_for_update()).scalar_one_or_none()
    if fila is None:
        fila = ContadorTicket(tenant_id=tenant.id, ultimo=0)
        db.add(fila)
        db.flush()
    r = resumen(db, tenant)
    if inicio < r["minimo_inicio"]:
        raise ErrorNumeracion(f"El comienzo tiene que ser {r['minimo_inicio']} o más: el número más alto usado hasta ahora es "
                              f"{r['maximo']} y un número antiguo no puede pasar a otro ticket.")
    desplazamiento = inicio - (r["minimo"] or inicio)
    if r["total"] and r["maximo"] + desplazamiento > MAX_NUMERO:
        raise ErrorNumeracion("Con ese comienzo los números pasarían de 99.999.999; elige uno menor.")
    if r["total"]:
        # Todos los nuevos son mayores que cualquier número antiguo: la restricción única no choca durante el UPDATE.
        db.execute(text("UPDATE tickets SET numero_anterior = numero, numero = numero + :d WHERE tenant_id = :t"),
                   {"d": desplazamiento, "t": tenant.id})
        db.execute(text("UPDATE tickets SET codigo = :p || lpad(numero::text, greatest(:g, length(numero::text)), '0') "
                        "WHERE tenant_id = :t"), {"p": prefijo or "#", "g": digitos, "t": tenant.id})
    fila.ultimo = (r["maximo"] + desplazamiento) if r["total"] else inicio - 1
    hecho = {"prefijo": prefijo, "digitos": digitos, "inicio": inicio, "tickets": r["total"], "desplazamiento": desplazamiento,
             "aplicada_en": datetime.now(timezone.utc).isoformat(timespec="seconds"), "por": actor_nombre}
    tenant.ajustes = {**(tenant.ajustes or {}), "numeracion": hecho}
    db.flush()
    db.expire_all()  # los Ticket ya cargados tenían el número viejo (tras el flush, para no perder lo de arriba)
    return hecho
