"""0.27.1 (31/10/2026): en Subcontratas los números llevan a sus listas, como en Empresas (petición del usuario):
Técnicos -> ficha con sus personas, Tickets abiertos -> /tickets filtrado por la subcontrata, Asistencias activas ->
/asistencias filtrado por la subcontrata."""
import re

from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import Asistencia, EmpresaExterna, Ticket
from app.servicios.tickets import ABIERTOS
from tests.test_pantallas import demo, entrar, _ok  # noqa: F401  (fixture demo)


def _datos(tid):
    with nueva_sesion(tid) as db:
        externas = db.execute(select(EmpresaExterna)).scalars().all()
        por_externa = {}
        for x in externas:
            tickets = set(db.execute(select(Asistencia.ticket_id).where(
                Asistencia.externa_id == x.id, Asistencia.estado.not_in(("anulada", "rechazada")))).scalars())
            abiertos = set(db.execute(select(Ticket.id).where(Ticket.id.in_(tickets), Ticket.estado.in_(ABIERTOS))).scalars()) if tickets else set()
            activas = db.execute(select(Asistencia.numero).where(
                Asistencia.externa_id == x.id, Asistencia.estado.not_in(("validada", "anulada", "rechazada")))).scalars().all()
            por_externa[x.id] = (x.nombre, tickets, abiertos, set(activas))
        return por_externa


def test_subcontratas_enlaces_y_filtros(web, demo):  # noqa: F811
    c = entrar(web, "admin@demo.es")
    datos = _datos(demo)
    assert datos, "la demo debe tener subcontratas"
    lista = _ok(c, "/externas").text
    con_tickets = 0
    for xid, (nombre, tickets, abiertos, activas) in datos.items():
        # Los tres números son enlaces
        assert f'href="/externas/{xid}#personas"' in lista
        assert f'href="/asistencias?externa={xid}"' in lista
        m = re.search(rf'href="/tickets\?vista=todos&(?:amp;)?externa={xid}&(?:amp;)?[^"]*"[^>]*>(\d+)</a>', lista)
        assert m, f"sin enlace de tickets para {nombre}"
        assert int(m.group(1)) == len(abiertos), (nombre, m.group(1), len(abiertos))
        # La lista de tickets filtrada solo trae los suyos (todos los estados)
        r = _ok(c, f"/tickets?vista=todos&externa={xid}").text
        assert f"asignados a {nombre}" in r
        assert f'name="externa" value="{xid}" checked' in r
        total = int(re.search(r'<div class="sub">(\d+) tickets?', r).group(1))
        assert total == len(tickets), (nombre, total, len(tickets))
        con_tickets += bool(tickets)
        # Asistencias filtradas
        ra = _ok(c, f"/asistencias?externa={xid}").text
        assert f"de {nombre}" in ra
        n = int(re.search(r'<div class="sub">(\d+) asistencias?', ra).group(1))
        assert n == len(activas), (nombre, n, len(activas))
    assert con_tickets, "la demo debe tener alguna subcontrata con tickets para que la prueba diga algo"
    # La ficha tiene el ancla de las personas
    xid = next(iter(datos))
    assert 'id="personas"' in _ok(c, f"/externas/{xid}").text
    # Un id que no es de esta empresa (o basura) no filtra ni rompe
    assert "asignados a" not in _ok(c, "/tickets?vista=todos&externa=00000000-0000-0000-0000-000000000000").text
    _ok(c, "/tickets?vista=todos&externa=basura")
    _ok(c, "/asistencias?externa=basura")
