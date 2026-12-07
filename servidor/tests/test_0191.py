"""0.19.1: supresión de un contacto cuyos datos están en la captura de un conflicto (el administrador decide anonimizar o
conservar para reclamaciones, RGPD art. 17.3.e) y nadie fuera del administrador ve las situaciones de conflicto."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import Auditoria, AvisoConflicto, Contacto, Empresa, Mensaje, Notificacion, Tenant, Ticket
from app.servicios import rgpd
from tests.test_cierre import _base
from tests.test_it import _entrar
from tests.test_pantallas import _ok

MOTIVO = "Ana amenaza con denunciar"


def _conflicto(web, fabrica):
    t, tec, coord, n = _base(fabrica)
    admin = fabrica.usuario(t, "admin", nombre="Admin Uno")
    e = _entrar(web, tec, fabrica)
    e.post(f"/tickets/{n}/escalar", data={"csrf": e.csrf, "tipo": "conflicto", "motivo": MOTIVO})
    with nueva_sesion(t.id) as db:
        tk = db.execute(select(Ticket).where(Ticket.numero == n)).scalar_one()
        ana = db.execute(select(Contacto).where(Contacto.email == "ana@cli.es")).scalar_one()
        db.add(Mensaje(tenant_id=t.id, ticket_id=tk.id, autor_contacto_id=ana.id, autor_nombre="Ana", tipo="publico",
                       cuerpo="MENSAJE-DE-ANA: os voy a denunciar"))
        db.add(Mensaje(tenant_id=t.id, ticket_id=tk.id, autor_usuario_id=tec.id, autor_nombre="Técnica Uno", tipo="interno",
                       cuerpo="He llamado a Ana al ana@cli.es y sigue enfadada"))
        db.commit()
        aid, ana_id = db.execute(select(AvisoConflicto.id)).scalar_one(), ana.id
    return t, tec, coord, admin, n, aid, ana_id


def _borrar_ticket(tid, n):
    with nueva_sesion(tid) as db:
        ten = db.get(Tenant, tid)
        tk = db.execute(select(Ticket).where(Ticket.numero == n)).scalar_one()
        tk.estado, tk.cerrado_en = "cerrado", datetime.now(timezone.utc) - timedelta(days=800)
        ten.ajustes = {**(ten.ajustes or {}), "retencion_tickets_anios": 1}
        db.commit()
        assert rgpd.tareas_retencion(db, db.get(Tenant, tid))["tickets"] == 1
        db.commit()


def test_suprimir_contacto_con_captura_avisa_y_se_anonimiza(web, fabrica):
    t, tec, coord, admin, n, aid, ana_id = _conflicto(web, fabrica)
    _borrar_ticket(t.id, n)
    a = _entrar(web, admin, fabrica)
    r = a.post(f"/contactos/{ana_id}/suprimir", data={"csrf": a.csrf}, follow_redirects=True)
    assert "captura de situaciones de conflicto" in r.text
    with nueva_sesion(t.id) as db:
        aviso = db.get(AvisoConflicto, aid)
        assert [(x["contacto_id"], x["decision"]) for x in aviso.rgpd] == [(str(ana_id), "")]
        assert db.execute(select(Notificacion).where(Notificacion.usuario_id == admin.id,
                                                     Notificacion.titulo.like("Supresión de datos%"))).first()
    assert "Supresión de datos: decide" in _ok(a, "/coordinacion").text
    ficha = _ok(a, f"/coordinacion/conflictos/{aid}").text
    assert "ha pedido la supresión" in ficha and "Anonimizar sus datos" in ficha and "Conservar para reclamaciones" in ficha
    # Solo el administrador decide
    c = _entrar(web, coord, fabrica)
    assert c.post(f"/coordinacion/conflictos/{aid}/rgpd", data={"csrf": c.csrf, "contacto": str(ana_id), "decision": "anonimizar"}).status_code == 403
    # Conservar (art. 17.3.e) y, más tarde, anonimizar
    a.post(f"/coordinacion/conflictos/{aid}/rgpd", data={"csrf": a.csrf, "contacto": str(ana_id), "decision": "conservar"})
    with nueva_sesion(t.id) as db:
        aviso = db.get(AvisoConflicto, aid)
        assert aviso.rgpd[0]["decision"] == "conservar" and any("MENSAJE-DE-ANA" in m["cuerpo"] for m in aviso.captura["mensajes"])
    assert "Anonimizarlos ahora" in _ok(a, f"/coordinacion/conflictos/{aid}").text
    a.post(f"/coordinacion/conflictos/{aid}/rgpd", data={"csrf": a.csrf, "contacto": str(ana_id), "decision": "anonimizar"})
    with nueva_sesion(t.id) as db:
        aviso = db.get(AvisoConflicto, aid)
        texto = str(aviso.captura) + aviso.motivo + str(aviso.rgpd)
        assert "MENSAJE-DE-ANA" not in texto and "ana@cli.es" not in texto and "Ana" not in texto
        assert "He llamado a [suprimido] al [suprimido] y sigue enfadada" in str(aviso.captura)  # lo del equipo se mantiene
        assert aviso.rgpd[0]["decision"] == "anonimizar" and aviso.motivo == "[suprimido] amenaza con denunciar"
        acciones = set(db.execute(select(Auditoria.accion)).scalars())
        assert {"aviso_conflicto_rgpd_conservar", "aviso_conflicto_rgpd_anonimizar"} <= acciones
    # Ya no se puede volver atrás
    r = a.post(f"/coordinacion/conflictos/{aid}/rgpd", data={"csrf": a.csrf, "contacto": str(ana_id), "decision": "conservar"},
               follow_redirects=True)
    assert "ya se anonimizaron" in r.text
    assert "ha pedido la supresión" not in _ok(a, f"/coordinacion/conflictos/{aid}").text


def test_captura_con_contacto_ya_suprimido_avisa(web, fabrica):
    t, tec, coord, admin, n, aid, ana_id = _conflicto(web, fabrica)
    a = _entrar(web, admin, fabrica)
    a.post(f"/contactos/{ana_id}/suprimir", data={"csrf": a.csrf})
    with nueva_sesion(t.id) as db:
        assert not db.get(AvisoConflicto, aid).rgpd  # el ticket existe: aún no hay captura
    _borrar_ticket(t.id, n)
    with nueva_sesion(t.id) as db:
        aviso = db.get(AvisoConflicto, aid)
        assert aviso.captura and [x["decision"] for x in aviso.rgpd] == [""]
        assert db.execute(select(Notificacion).where(Notificacion.titulo.like("Supresión de datos%"))).first()


def test_nadie_mas_ve_los_conflictos(web, fabrica):
    t, tec, coord, admin, n, aid, ana_id = _conflicto(web, fabrica)
    with nueva_sesion(t.id) as db:
        e = db.execute(select(Empresa)).scalar_one()
    contacto = _entrar(web, fabrica.usuario(t, "cliente", email="ana@cli.es", contacto_id=ana_id), fabrica)
    it = _entrar(web, fabrica.usuario(t, "it_interino", empresa_id=e.id), fabrica)
    externo = _entrar(web, fabrica.usuario(t, "externo_tecnico"), fabrica)
    assert MOTIVO not in _ok(contacto, f"/portal/tickets/{n}").text
    ficha_it = _ok(it, f"/it-cliente/tickets/{n}").text
    assert MOTIVO not in ficha_it and "conflicto" not in ficha_it.lower()
    for cliente in (contacto, it, externo):
        assert cliente.get(f"/coordinacion/conflictos/{aid}").status_code in (403, 404)
        assert cliente.post(f"/coordinacion/conflictos/{aid}/rgpd", data={"csrf": cliente.csrf, "contacto": str(ana_id),
                                                                           "decision": "anonimizar"}).status_code in (403, 404)
        assert MOTIVO not in cliente.get("/coordinacion").text
        assert MOTIVO not in cliente.get(f"/tickets/{n}").text
