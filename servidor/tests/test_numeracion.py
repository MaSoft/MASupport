"""0.16.0: el administrador elige una vez el formato y el comienzo de los tickets; los existentes se renumeran y los
números antiguos siguen llevando a su ticket (enlaces y correos), sin poder caer nunca en el ticket de otro cliente."""

from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import Auditoria, Contacto, CorreoSaliente, Tenant, Ticket, Usuario
from app.servicios import correo_entrante
from app.servicios import tickets as svc
from tests.test_cierre import _base
from tests.test_it import _entrar
from tests.test_pantallas import _ok


def _tickets(tid):
    with nueva_sesion(tid) as db:
        return [(x.numero, x.codigo, x.numero_anterior) for x in db.execute(select(Ticket).order_by(Ticket.numero)).scalars()]


def _segundo_ticket(tid):
    with nueva_sesion(tid) as db:
        ten = db.get(Tenant, tid)
        c = db.execute(select(Contacto)).scalars().first()
        t2 = svc.crear_ticket(db, ten, asunto="Impresora", cuerpo="No imprime", origen="portal", contacto=c, avisar_cliente=False)
        db.commit()
        return t2.numero


def test_numeracion_una_vez_y_numeros_antiguos(web, fabrica):
    t, tec, coord, n1 = _base(fabrica)
    n2 = _segundo_ticket(t.id)
    assert _tickets(t.id) == [(n1, f"#{n1}", None), (n2, f"#{n2}", None)]
    adm = fabrica.usuario(t, "admin", nombre="Admin Numeración")
    a = _entrar(web, adm, fabrica)
    pagina = _ok(a, "/admin/ajustes").text
    assert 'id="numeracion"' in pagina and 'action="/admin/numeracion"' in pagina

    # Solo el administrador
    g = _entrar(web, coord, fabrica)
    assert g.post("/admin/numeracion", data={"csrf": g.csrf, "prefijo": "X-", "digitos": "4", "inicio": "500", "entiendo": "1"}).status_code in (403, 404)

    # Errores: no cambia nada ni queda fijada
    def aplicar(**datos):
        return a.post("/admin/numeracion", data={"csrf": a.csrf, "entiendo": "1", **datos}, follow_redirects=True).text
    assert "solo se puede elegir una vez" in a.post("/admin/numeracion", data={"csrf": a.csrf, "prefijo": "INC-", "digitos": "6", "inicio": "1000"},
                                                     follow_redirects=True).text
    assert "empieza por una letra" in aplicar(prefijo="1AB", digitos="6", inicio="1000")
    assert "no puede acabar en un número" in aplicar(prefijo="T2", digitos="6", inicio="1000")
    assert "de 1 a 8" in aplicar(prefijo="INC-", digitos="9", inicio="1000")
    assert f"tiene que ser {n2 + 1} o más" in aplicar(prefijo="INC-", digitos="6", inicio=str(n2))
    assert _tickets(t.id)[0][2] is None

    # Aplicar: se renumeran en orden desde el comienzo, con el código nuevo y el número anterior guardado
    r = aplicar(prefijo="INC-", digitos="6", inicio="1000")
    assert "2 tickets renumerados" in r and "INC-001000" in r
    assert _tickets(t.id) == [(1000, "INC-001000", n1), (1000 + n2 - n1, f"INC-{1000 + n2 - n1:06d}", n2)]
    pagina = _ok(a, "/admin/ajustes").text
    assert "Fijada" in pagina and 'action="/admin/numeracion"' not in pagina and "Admin Numeración" in pagina
    with nueva_sesion(t.id) as db:
        assert db.execute(select(Auditoria).where(Auditoria.accion == "numeracion_tickets")).scalar_one().detalle["tickets"] == 2
    # Una sola vez
    assert "ya se eligió" in aplicar(prefijo="OTRO-", digitos="4", inicio="5000")
    assert _tickets(t.id)[0][1] == "INC-001000"

    # Un ticket nuevo sigue el formato
    n3 = _segundo_ticket(t.id)
    assert n3 == 1000 + n2 - n1 + 1 and _tickets(t.id)[-1][1] == f"INC-{n3:06d}"

    # Enlaces antiguos llevan a su ticket; la ficha y las listas muestran el código
    c = _entrar(web, tec, fabrica)
    r = c.get(f"/tickets/{n1}", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].endswith("/tickets/1000")
    assert "INC-001000" in _ok(c, "/tickets/1000").text
    assert "INC-001000" in _ok(c, "/tickets?vista=todos&q=INC-001000").text
    assert "INC-001000" in _ok(c, f"/tickets?vista=todos&q=%23{n1}").text  # por el número antiguo también

    # Correo: el asunto nuevo y el antiguo llevan al ticket correcto
    with nueva_sesion(t.id) as db:
        uno = db.execute(select(Ticket).where(Ticket.numero == 1000)).scalar_one()
        assert correo_entrante._ticket_al_que_responde(db, t.id, "RE: [INC-001000] VPN caída", []).id == uno.id
        assert correo_entrante._ticket_al_que_responde(db, t.id, "Re: [inc-001000] VPN caída", []).id == uno.id
        assert correo_entrante._ticket_al_que_responde(db, t.id, f"RE: [#{n1}] VPN caída", []).id == uno.id
        assert correo_entrante._ticket_al_que_responde(db, t.id, "RE: [#999999] nada", []) is None
        # Lo que se envía a partir de ahora lleva el código nuevo en el asunto
        svc.responder(db, db.get(Tenant, t.id), uno, "Ya está", usuario=db.get(Usuario, tec.id))
        db.commit()
        assert any(x.asunto.startswith("[INC-001000]") for x in db.execute(select(CorreoSaliente)).scalars())


def test_sin_numeracion_elegida_todo_sigue_igual(web, fabrica):
    t, tec, coord, n1 = _base(fabrica)
    assert _tickets(t.id) == [(n1, f"#{n1}", None)]
    c = _entrar(web, tec, fabrica)
    assert f"#{n1}" in _ok(c, f"/tickets/{n1}").text
    with nueva_sesion(t.id) as db:
        assert correo_entrante._ticket_al_que_responde(db, t.id, f"RE: [#{n1}] VPN", []).numero == n1
