"""0.15.2: vistas de Tickets junto a «Nuevo ticket» (Mis tickets, + sin asignar, abiertos + sin asignar, sin filtros) y
la última elegida se recuerda aunque se cierre la sesión."""

import re

from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import Ticket, Usuario
from tests.test_pantallas import _ok, demo, entrar  # noqa: F401


def _numeros(html: str) -> set[int]:
    return {int(n) for n in re.findall(r'href="/tickets/(\d+)"', html)}


def test_vistas_y_preferencia(web, demo):  # noqa: F811
    with nueva_sesion(demo) as db:
        ana = db.execute(select(Usuario).where(Usuario.email == "ana@demo.es")).scalar_one()
        mio_cerrado = db.execute(select(Ticket).where(Ticket.asignado_id == ana.id)).scalars().first()
        mio_cerrado.estado = "cerrado"
        libre = db.execute(select(Ticket).where(Ticket.asignado_id.is_(None), Ticket.estado.in_(("nuevo", "abierto")))).scalars().first()
        if libre is None:
            libre = db.execute(select(Ticket).where(Ticket.asignado_id.is_not(None), Ticket.asignado_id != ana.id,
                                                    Ticket.estado.in_(("nuevo", "abierto")))).scalars().first()
            libre.asignado_id = None
        de_otro = db.execute(select(Ticket).where(Ticket.asignado_id.is_not(None), Ticket.asignado_id != ana.id,
                                                  Ticket.estado.in_(("nuevo", "abierto")))).scalars().first()
        cerrado_n, libre_n, otro_n = mio_cerrado.numero, libre.numero, de_otro.numero if de_otro else None
        db.commit()

    coord = entrar(web, "coordinacion@demo.es")
    pagina = _ok(coord, "/tickets").text
    assert "Mis tickets + sin asignar" in pagina and "Abiertos + sin asignar" in pagina and "Sin filtros" in pagina
    assert libre_n in _numeros(pagina)  # de partida (coordinación): abiertos + sin asignar

    ana_c = entrar(web, "ana@demo.es")
    # Mis tickets: todos los asignados, también los cerrados; no los sin asignar.
    vista = _ok(ana_c, "/tickets?vista=mios").text
    assert cerrado_n in _numeros(vista) and libre_n not in _numeros(vista)
    # + sin asignar: los míos y los nuevos sin dueño (si su empresa deja ver la cola; si no, solo los suyos).
    _ok(ana_c, "/tickets?vista=mios_sin")
    with nueva_sesion(demo) as db:
        assert db.get(Usuario, ana.id).preferencias.get("vista_tickets") == "mios_sin"
    # Cerrar sesión y volver: sigue la última vista elegida.
    otra = entrar(web, "ana@demo.es")
    assert 'value="mios_sin" selected' in _ok(otra, "/tickets").text

    # Coordinación con «Mis tickets + sin asignar» ve los sin asignar pero no los de otros técnicos.
    vista = _ok(coord, "/tickets?vista=mios_sin").text
    assert libre_n in _numeros(vista) and (otro_n is None or otro_n not in _numeros(vista))
    assert otro_n is None or otro_n in _numeros(_ok(coord, "/tickets?vista=todos").text)
