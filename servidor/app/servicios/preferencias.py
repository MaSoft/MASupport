"""Preferencias de pantalla de cada persona (Usuario.preferencias, migración 0020): siguen igual al cerrar sesión, en
otra ventana o en otro equipo.

- vista_tickets / vista_agenda: la última vista elegida (las guardan sus propias rutas).
- filtros_tickets_plegados: la columna de filtros de Tickets, plegada.
- ficha_plegada: la columna derecha de la ficha del ticket, plegada.
- ficha_orden / ficha_ocultos: orden y apartados ocultos de esa columna."""

from __future__ import annotations

from app.vocabulario import SegunTipo

# Apartados de la columna derecha de la ficha del ticket, en su orden de partida.
APARTADOS_FICHA = SegunTipo({
    "marcas": "Destacar y escalar", "propiedades": "Propiedades", "cliente": "Cliente", "copias": "En copia", "tiempo": "Tiempo",
    "asistente": "Asistente", "conocimiento": "Base de conocimiento", "cierre": "Cómo se cerró", "asistencias": "Asistencias",
    "equipos": "Equipos", "pedidos": "Pedidos", "plazos": "Plazos",
}, {"cliente": "Solicitante"})
INTERRUPTORES = ("filtros_tickets_plegados", "ficha_plegada")


def lista_valida(texto: str) -> list[str]:
    """Ids de apartados conocidos, sin repetir, en el orden recibido."""
    vistos: list[str] = []
    for x in str(texto or "").split(","):
        x = x.strip()
        if x in APARTADOS_FICHA and x not in vistos:
            vistos.append(x)
    return vistos


def lateral_ficha(prefs: dict | None) -> dict:
    """Orden completo (los que falten van al final, en su orden de partida), ocultos, si está plegada y la clase CSS de
    cada apartado («o3», «o3 oculto»): el orden se aplica con clases porque la CSP no admite estilos en línea."""
    prefs = prefs or {}
    orden = lista_valida(",".join(prefs.get("ficha_orden") or []))
    orden += [k for k in APARTADOS_FICHA if k not in orden]
    ocultos = set(lista_valida(",".join(prefs.get("ficha_ocultos") or [])))
    clases = {k: f"o{i + 1}" + (" oculto" if k in ocultos else "") for i, k in enumerate(orden)}
    return {"orden": orden, "ocultos": ocultos, "plegada": bool(prefs.get("ficha_plegada")), "clases": clases,
            "nombres": APARTADOS_FICHA, "personalizada": bool(prefs.get("ficha_orden") or prefs.get("ficha_ocultos"))}


def guardar(prefs: dict | None, clave: str, form) -> dict:
    """Devuelve las preferencias con el cambio pedido; lanza ValueError si la clave no es válida."""
    nuevas = dict(prefs or {})
    if clave in INTERRUPTORES:
        nuevas[clave] = str(form.get("valor", "")) == "1"
    elif clave == "ficha_apartados":
        if str(form.get("restablecer", "")) == "1":
            nuevas.pop("ficha_orden", None)
            nuevas.pop("ficha_ocultos", None)
        else:
            nuevas["ficha_orden"] = lista_valida(str(form.get("orden", "")))
            nuevas["ficha_ocultos"] = lista_valida(str(form.get("ocultos", "")))
    else:
        raise ValueError("Preferencia no válida")
    return nuevas
