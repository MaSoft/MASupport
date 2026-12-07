"""0.18.1: Estadísticas con Ayer, Hoy y Esta semana delante de Este mes, y detalle al pulsar un técnico o una empresa."""

import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import Empresa, Ticket, Usuario
from tests.test_cierre import _base
from tests.test_it import _entrar
from tests.test_pantallas import _ok


def _con_valoracion(fabrica):
    t, tec, coord, n = _base(fabrica)
    with nueva_sesion(t.id) as db:
        tk = db.execute(select(Ticket).where(Ticket.numero == n)).scalar_one()
        tk.estado, tk.resuelto_en = "resuelto", datetime.now(timezone.utc) - timedelta(minutes=5)
        tk.satisfaccion, tk.satisfaccion_comentario = 4, "Rápidos y claros"
        db.commit()
        eid = db.execute(select(Empresa)).scalar_one().id
    return t, tec, coord, n, eid


def test_atajos_y_enlaces_del_panel(web, fabrica):
    t, tec, coord, n, eid = _con_valoracion(fabrica)
    c = _entrar(web, coord, fabrica)
    panel = _ok(c, "/estadisticas").text
    nombres = re.findall(r'<a class="boton p[^"]*" href="/estadisticas\?desde=[^"]+">([^<]+)</a>', panel)
    assert nombres[:4] == ["Ayer", "Hoy", "Esta semana", "Este mes"]
    # 0.27.0: lo de cada técnico está en Equipo (debajo de Estadísticas); el panel enlaza allí.
    assert f"/estadisticas/empresa/{eid}?desde=" in panel and "/estadisticas/equipo?desde=" in panel
    assert f"/estadisticas/tecnico/{tec.id}?desde=" in _ok(c, "/estadisticas/equipo").text
    hoy = _ok(c, "/estadisticas").text  # Hoy: desde = hasta
    assert "Del " in hoy


def test_detalle_del_tecnico(web, fabrica):
    t, tec, coord, n, eid = _con_valoracion(fabrica)
    c = _entrar(web, coord, fabrica)
    p = _ok(c, f"/estadisticas/tecnico/{tec.id}").text
    assert "Técnica Uno" in p and "Rápidos y claros" in p and "★★★★" in p
    assert "1 h 15 min" in p  # su tiempo registrado
    assert "VPN caída" in p and "Cli" in p
    assert _ok(c, f"/estadisticas/tecnico/{tec.id}?desde=2020-01-01&hasta=2020-01-31").status_code == 200  # periodo vacío
    otro = fabrica.usuario(t, "cliente", email="x@cli.es")
    assert c.get(f"/estadisticas/tecnico/{otro.id}").status_code == 404
    assert c.get("/estadisticas/tecnico/no-es-un-id").status_code == 404
    # 0.27.0: el técnico ve las suyas (no las de otra persona); las de todos, solo administración y coordinación.
    propio = _entrar(web, tec, fabrica)
    assert "Las tuyas" in _ok(propio, f"/estadisticas/tecnico/{tec.id}").text
    assert propio.get(f"/estadisticas/tecnico/{coord.id}").status_code == 403


def test_detalle_de_la_empresa(web, fabrica):
    t, tec, coord, n, eid = _con_valoracion(fabrica)
    c = _entrar(web, coord, fabrica)
    p = _ok(c, f"/estadisticas/empresa/{eid}").text
    assert "Técnicos que la han atendido" in p and f"/estadisticas/tecnico/{tec.id}" in p
    assert "Quién ha pedido" in p and "Ana" in p
    assert "Rápidos y claros" in p and "VPN caída" in p
    assert "€" not in p and "Importe" not in p
    with nueva_sesion() as db:
        otra = fabrica.empresa(nombre="Soporte Dos", host="dos.test")
    with nueva_sesion(otra.id) as db:
        e2 = Empresa(tenant_id=otra.id, nombre="Ajena")
        db.add(e2)
        db.commit()
        ajena = e2.id
    assert c.get(f"/estadisticas/empresa/{ajena}").status_code == 404  # de otra empresa de soporte
    _ = Usuario
