"""Proyectos: solo administración y coordinación, tickets del mismo cliente, horas fuera de la bolsa, avisos al 80/100 %
e informe (correo de texto y PDF)."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import CorreoSaliente, Empresa, Notificacion, Proyecto, RegistroTiempo, Tenant, Ticket, Usuario
from app.servicios import proyectos as psvc
from app.servicios import tiempo
from tests.test_pantallas import HOST, _ok, demo, entrar  # noqa: F401


def test_proyecto_completo(web, demo):  # noqa: F811
    with nueva_sesion(demo) as db:
        e = db.execute(select(Empresa).join(Ticket, Ticket.empresa_id == Empresa.id).order_by(Empresa.nombre)).scalars().first()
        eid = e.id
        suyos = db.execute(select(Ticket.numero).where(Ticket.empresa_id == eid).order_by(Ticket.numero)).scalars().all()
        ajeno = db.execute(select(Ticket.numero).where(Ticket.empresa_id != eid)).scalars().first()
    # El técnico solo ve los proyectos a los que está asignado (ninguno todavía) y no puede crearlos.
    ana = entrar(web, "ana@demo.es")
    assert ana.get("/proyectos").status_code == 200 and "Nuevo proyecto" not in ana.get("/proyectos").text
    assert ana.get("/proyectos/nuevo").status_code == 403
    coord = entrar(web, "coordinacion@demo.es")
    _ok(coord, "/proyectos")
    _ok(coord, "/proyectos/nuevo")
    r = coord.post("/proyectos/nuevo", data={"csrf": coord.csrf, "nombre": "Migración del servidor", "empresa_id": str(eid),
                                             "estado": "en_curso", "horas": "1:00", "referencia": "PRES-2026-14"})
    assert r.status_code == 303 and r.headers["location"] == "/proyectos/1"
    r = coord.post("/proyectos/1/vincular", data={"csrf": coord.csrf, "tickets": [str(suyos[0]), f"{ajeno}, 99999"]}, follow_redirects=True)
    assert f"Vinculados: #{suyos[0]}" in r.text and "otro cliente" in r.text and "#99999 no existe" in r.text
    r = _ok(coord, "/proyectos/1")
    assert "Migración del servidor" in r.text and f'href="/tickets/{suyos[0]}"' in r.text
    assert ana.get("/proyectos/1").status_code == 404 and "Migración del servidor" not in ana.get("/proyectos").text
    # Tiempo del ticket: cuenta para el proyecto y no para la bolsa del cliente.
    with nueva_sesion(demo) as db:
        ten = db.get(Tenant, demo)
        t = db.execute(select(Ticket).where(Ticket.numero == suyos[0])).scalar_one()
        p = db.execute(select(Proyecto).where(Proyecto.numero == 1)).scalar_one()
        e = db.get(Empresa, eid)
        e.bolsa_minutos = 600
        db.flush()
        antes = tiempo.consumo_bolsa(db, ten, e)["usados"]
        p.minutos_presupuestados = psvc.consumo(db, p)["total"] + 60
        presupuesto = p.minutos_presupuestados
        u = db.execute(select(Usuario).where(Usuario.email == "ana@demo.es")).scalar_one()
        db.add(RegistroTiempo(tenant_id=demo, ticket_id=t.id, usuario_id=u.id, inicio=datetime.now(timezone.utc) - timedelta(hours=2),
                              fin=datetime.now(timezone.utc) - timedelta(hours=1), minutos=55, origen="manual", estado="confirmado"))
        db.flush()
        assert tiempo.consumo_bolsa(db, ten, e)["usados"] == antes
        c = psvc.consumo(db, p)
        assert c["total"] == presupuesto - 5
        # Aviso al 80 % una vez; al pasar el 100 %, otro.
        assert psvc.revisar_consumo(db, ten) == 1 and psvc.revisar_consumo(db, ten) == 0
        db.add(RegistroTiempo(tenant_id=demo, ticket_id=t.id, usuario_id=u.id, inicio=datetime.now(timezone.utc) - timedelta(minutes=30),
                              fin=datetime.now(timezone.utc), minutos=30, origen="manual"))
        db.flush()
        assert psvc.revisar_consumo(db, ten) == 1
        assert db.execute(select(Notificacion).where(Notificacion.titulo.like("Proyecto 1 al%"))).scalars().first()
        contacto = db.execute(select(Ticket.contacto_id).where(Ticket.empresa_id == eid, Ticket.contacto_id.is_not(None))).scalars().first()
        db.commit()
    # Vista previa del informe en PDF; enviarlo pasa por Informes (con aprobación): ya no hay envío directo.
    r = coord.get("/proyectos/1/informe.pdf")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert coord.post("/proyectos/1/enviar", data={"csrf": coord.csrf, "contacto_id": str(contacto)}).status_code in (404, 405)
    r = coord.post("/proyectos/1/informe", data={"csrf": coord.csrf})
    assert r.status_code == 303 and r.headers["location"].startswith("/informes/")
    with nueva_sesion(demo) as db:
        assert db.execute(select(CorreoSaliente).where(CorreoSaliente.asunto.like("%Proyecto 1%"))).first() is None
    # Desde la ficha del ticket se quita (y vuelve a la bolsa).
    r = _ok(coord, f"/tickets/{suyos[0]}")
    assert "Ver el proyecto 1" in r.text
    assert coord.post(f"/tickets/{suyos[0]}/proyecto", data={"csrf": coord.csrf, "proyecto_id": ""}).status_code == 303
    with nueva_sesion(demo) as db:
        assert db.execute(select(Ticket.proyecto_id).where(Ticket.numero == suyos[0])).scalar_one() is None
