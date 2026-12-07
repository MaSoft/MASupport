"""Resolver: encuesta de valoración o resumen del trabajo (con la IA si está activa), registrado para coordinación."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import Contacto, CorreoSaliente, Empresa, Mensaje, RegistroTiempo, Tenant, Ticket, Usuario
from app.servicios import tickets as svc
from tests.test_it import _api, _entrar
from tests.test_pantallas import _ok


def _base(fabrica, encuesta=True):
    t = fabrica.empresa(ajustes={"encuesta_satisfaccion": encuesta})
    tec = fabrica.usuario(t, "tecnico", nombre="Técnica Uno")
    coord = fabrica.usuario(t, "coordinador")
    with nueva_sesion(t.id) as db:
        ten = db.get(Tenant, t.id)
        e = Empresa(tenant_id=t.id, nombre="Cli")
        db.add(e)
        db.flush()
        c = Contacto(tenant_id=t.id, nombre="Ana", email="ana@cli.es", empresa_id=e.id)
        db.add(c)
        db.flush()
        tk = svc.crear_ticket(db, ten, asunto="VPN caída", cuerpo="No conecta", origen="portal", contacto=c,
                              asignado=db.get(Usuario, tec.id), avisar_cliente=False)
        svc.poner_en_copia(db, ten, tk, "jefe@cli.es", puesto_por="Ana", avisar=False)
        ini = datetime.now(timezone.utc) - timedelta(hours=3)
        db.add(RegistroTiempo(tenant_id=t.id, ticket_id=tk.id, usuario_id=tec.id, inicio=ini, fin=ini + timedelta(minutes=75), minutos=75,
                              nota="Reconfiguración del router"))
        db.commit()
        return t, tec, coord, tk.numero


def _correos(tid):
    with nueva_sesion(tid) as db:
        return {c.para: c.cuerpo for c in db.execute(select(CorreoSaliente)).scalars()}


def test_resolver_con_encuesta(web, fabrica):
    t, tec, coord, n = _base(fabrica)
    c = _entrar(web, tec, fabrica)
    # Marcar «Resuelto» en Propiedades lleva a la pantalla de resolver (todavía no se resuelve)
    r = c.post(f"/tickets/{n}/propiedades", data={"csrf": c.csrf, "estado": "resuelto", "prioridad": "media", "tipo": "incidencia"})
    assert r.headers["location"] == f"/tickets/{n}/resolver"
    r = _ok(c, f"/tickets/{n}/resolver")
    assert "Enviar la encuesta de valoración" in r.text and "1 h 15 min" in r.text
    c.post(f"/tickets/{n}/resolver", data={"csrf": c.csrf, "modo": "encuesta"})
    correos = _correos(t.id)
    assert "/encuesta/" in correos["ana@cli.es"] and "/encuesta/" not in correos["jefe@cli.es"]  # la valoración, solo de Ana
    with nueva_sesion(t.id) as db:
        tk = db.execute(select(Ticket)).scalar_one()
        assert tk.estado == "resuelto" and tk.cierre["modo"] == "encuesta" and tk.cierre["minutos"] == 75 and tk.cierre["avisados"] == 2
    g = _entrar(web, coord, fabrica)
    assert "Cómo se cerró" in _ok(g, f"/tickets/{n}").text


def test_resolver_con_resumen_e_ia(web, fabrica, monkeypatch):
    t, tec, coord, n = _base(fabrica, encuesta=False)
    c = _entrar(web, tec, fabrica)
    r = _ok(c, f"/tickets/{n}/resolver")
    assert "Solo avisar de que está resuelto" in r.text and "Preparar con IA" not in r.text  # sin IA configurada
    # Sin texto no se puede enviar el resumen
    r = c.post(f"/tickets/{n}/resolver", data={"csrf": c.csrf, "modo": "resumen", "texto": " "}, follow_redirects=True)
    assert "Escribe el resumen" in r.text
    # Con la IA (simulada) prepara el texto
    from app.servicios import ia
    monkeypatch.setattr(ia, "falta", lambda tenant: "")
    monkeypatch.setattr(ia, "resumen_cierre", lambda db, tenant, ticket, usuario: "Cambiamos la configuración del router y la VPN ya conecta.")
    r = c.post(f"/tickets/{n}/resolver/ia", data={"csrf": c.csrf})
    assert "Cambiamos la configuración del router" in r.text and 'name="ia" value="1"' in r.text
    c.post(f"/tickets/{n}/resolver", data={"csrf": c.csrf, "modo": "resumen", "texto": "Cambiamos la configuración del router y la VPN ya conecta.",
                                           "detalle": "1", "ia": "1"})
    correos = _correos(t.id)
    assert "Cambiamos la configuración" in correos["ana@cli.es"] and "Tiempo dedicado: 1 h 15 min" in correos["ana@cli.es"]
    assert "Reconfiguración del router" in correos["ana@cli.es"] and "/encuesta/" not in correos["ana@cli.es"]
    with nueva_sesion(t.id) as db:
        tk = db.execute(select(Ticket)).scalar_one()
        assert tk.cierre["modo"] == "resumen" and tk.cierre["ia"] is True
        # El resumen queda en la conversación (lo ve el cliente en su portal)
        assert db.execute(select(Mensaje).where(Mensaje.ticket_id == tk.id, Mensaje.tipo == "publico",
                                                Mensaje.cuerpo.like("Cambiamos la configuración%"))).first()


def test_resolver_desde_el_movil(web, fabrica):
    t, tec, coord, n = _base(fabrica)
    a, cab = _api(web, tec, fabrica)
    r = a.post(f"/api/v1/tickets/{n}/estado", json={"estado": "resuelto", "cierre_modo": "resumen"}, headers=cab)
    assert r.status_code == 400  # resumen sin texto
    r = a.post(f"/api/v1/tickets/{n}/estado", json={"estado": "resuelto"}, headers=cab)
    assert r.status_code == 200
    with nueva_sesion(t.id) as db:
        tk = db.execute(select(Ticket)).scalar_one()
        assert tk.cierre["modo"] == "encuesta" and tk.cierre["desde"] == "movil"
