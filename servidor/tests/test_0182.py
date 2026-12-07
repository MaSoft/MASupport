"""0.18.2: tiempos de cada técnico al reasignar, avisos permanentes de conflicto para el administrador y valoraciones
del equipo (Coordinación y Estadísticas)."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, text

from app.bd import nueva_sesion
from app.modelos import AvisoConflicto, Cronometro, Mensaje, Notificacion, RegistroTiempo, Tenant, Ticket, Usuario
from app.servicios import rgpd
from tests.test_cierre import _base
from tests.test_it import _entrar
from tests.test_pantallas import _ok


def _crono_en_marcha(tid, uid, numero, minutos=20):
    with nueva_sesion(tid) as db:
        tk = db.execute(select(Ticket).where(Ticket.numero == numero)).scalar_one()
        db.add(Cronometro(tenant_id=tid, usuario_id=uid, ticket_id=tk.id, inicio=datetime.now(timezone.utc) - timedelta(minutes=minutos),
                          estado="en_marcha", acumulado_seg=0))
        db.commit()
        return tk.id


@pytest.mark.parametrize("via", ["ficha", "propiedades", "coordinacion"])
def test_reasignar_guarda_el_tiempo_del_anterior(web, fabrica, via):
    t, tec, coord, n = _base(fabrica)
    otro = fabrica.usuario(t, "tecnico", nombre="Técnico Dos")
    tkid = _crono_en_marcha(t.id, tec.id, n)
    c = _entrar(web, coord, fabrica)
    if via == "ficha":
        r = c.post(f"/tickets/{n}/asignar", data={"csrf": c.csrf, "usuario": str(otro.id)})
    elif via == "propiedades":
        r = c.post(f"/tickets/{n}/propiedades", data={"csrf": c.csrf, "estado": "abierto", "prioridad": "media", "tipo": "incidencia",
                                                       "asignado_id": str(otro.id), "etiquetas": ""})
    else:
        r = c.post("/coordinacion/asignar", data={"csrf": c.csrf, "ticket": str(n), "usuario": str(otro.id)})
    assert r.status_code == 303
    with nueva_sesion(t.id) as db:
        assert db.execute(select(Ticket.asignado_id).where(Ticket.id == tkid)).scalar() == otro.id
        assert db.execute(select(Cronometro).where(Cronometro.ticket_id == tkid)).first() is None  # ya no le cuenta
        regs = db.execute(select(RegistroTiempo).where(RegistroTiempo.ticket_id == tkid,
                                                       RegistroTiempo.nota == "Cronómetro parado al reasignar el ticket")).scalars().all()
        assert [r.usuario_id for r in regs] == [tec.id] and 19 <= regs[0].minutos <= 21  # a SU nombre, no al nuevo
        assert db.execute(select(RegistroTiempo).where(RegistroTiempo.usuario_id == otro.id)).first() is None
        aviso = db.execute(select(Notificacion).where(Notificacion.usuario_id == tec.id, Notificacion.titulo.like("Te han quitado%"))).scalar_one()
        assert "cronómetro se ha parado" in aviso.texto
        assert db.execute(select(Mensaje).where(Mensaje.ticket_id == tkid, Mensaje.cuerpo.like("Cronómetro de Técnica Uno parado%"))).first()
    # El anterior sigue viendo y puede confirmar su tiempo en «Mi tiempo»
    assert "Reconfiguración del router" in _ok(_entrar(web, tec, fabrica), "/tiempo?vista=semana").text


def test_aviso_de_conflicto_permanente_para_el_administrador(web, fabrica):
    t, tec, coord, n = _base(fabrica)
    admin = fabrica.usuario(t, "admin", nombre="Admin Uno")
    e = _entrar(web, tec, fabrica)
    e.post(f"/tickets/{n}/escalar", data={"csrf": e.csrf, "tipo": "conflicto", "motivo": "El cliente amenaza con denunciar"})
    with nueva_sesion(t.id) as db:
        aviso = db.execute(select(AvisoConflicto)).scalar_one()
        assert aviso.por_nombre == "Técnica Uno" and aviso.ticket_codigo == f"#{n}" and "denunciar" in aviso.motivo
        assert db.execute(select(Notificacion).where(Notificacion.usuario_id == admin.id, Notificacion.titulo.like("Situación de conflicto%"))).first()
        aid = aviso.id
        tk = db.execute(select(Ticket).where(Ticket.numero == n)).scalar_one()
        db.add(Mensaje(tenant_id=t.id, ticket_id=tk.id, autor_usuario_id=coord.id, autor_nombre="Coord", tipo="interno",
                       cuerpo="NOTA-INTERNA: hablo yo con el cliente"))
        db.commit()
    # Coordinación lo atiende: el aviso sigue
    c = _entrar(web, coord, fabrica)
    c.post(f"/tickets/{n}/escalado/atendido", data={"csrf": c.csrf, "respuesta": "Llamado y calmado"})
    assert "Situaciones de conflicto" not in _ok(c, "/coordinacion").text  # solo el administrador
    assert c.get(f"/coordinacion/conflictos/{aid}").status_code == 403
    a = _entrar(web, admin, fabrica)
    coordinacion = _ok(a, "/coordinacion").text
    assert "Situaciones de conflicto" in coordinacion and f"/coordinacion/conflictos/{aid}" in coordinacion and "Atendido por" in coordinacion
    ficha = _ok(a, f"/coordinacion/conflictos/{aid}").text
    assert "NOTA-INTERNA" in ficha and "Coordinación" in ficha and "Llamado y calmado" in ficha
    a.post(f"/coordinacion/conflictos/{aid}/revisado", data={"csrf": a.csrf})
    # Se borra el ticket (retención): queda la captura, solo en el aviso
    with nueva_sesion(t.id) as db:
        ten = db.get(Tenant, t.id)
        tk = db.execute(select(Ticket).where(Ticket.numero == n)).scalar_one()
        tk.estado, tk.cerrado_en = "cerrado", datetime.now(timezone.utc) - timedelta(days=800)
        ten.ajustes = {**(ten.ajustes or {}), "retencion_tickets_anios": 1}
        db.commit()
        assert rgpd.tareas_retencion(db, db.get(Tenant, t.id))["tickets"] == 1
        db.commit()
    with nueva_sesion(t.id) as db:
        aviso = db.get(AvisoConflicto, aid)
        assert aviso.ticket_id is None and aviso.captura and aviso.capturado_en and aviso.revisado_en
        assert any("NOTA-INTERNA" in m["cuerpo"] for m in aviso.captura["mensajes"])
        assert aviso.captura["escalados"][0]["respuesta"] == "Llamado y calmado"
    captura = _ok(a, f"/coordinacion/conflictos/{aid}").text
    assert "captura" in captura and "NOTA-INTERNA" in captura and "Reconfiguración del router" in captura
    assert "Ticket borrado" in _ok(a, "/coordinacion").text
    # La aplicación no puede borrar los avisos (permiso retirado en la base de datos)
    with nueva_sesion(t.id) as db:
        with pytest.raises(Exception):
            db.execute(text("DELETE FROM avisos_conflicto"))
            db.commit()


def test_valoraciones_del_equipo(web, fabrica):
    t, tec, coord, n = _base(fabrica)
    with nueva_sesion(t.id) as db:
        tk = db.execute(select(Ticket).where(Ticket.numero == n)).scalar_one()
        tk.estado, tk.resuelto_en, tk.satisfaccion, tk.satisfaccion_comentario = "resuelto", datetime.now(timezone.utc), 2, "Tardaron mucho"
        db.commit()
    c = _entrar(web, coord, fabrica)
    coordinacion = _ok(c, "/coordinacion").text
    assert "Valoraciones del equipo" in coordinacion and "Tardaron mucho" in coordinacion and "Técnica Uno" in coordinacion
    panel = _ok(c, "/estadisticas").text
    assert "/estadisticas/valoraciones?desde=" in panel
    lista = _ok(c, "/estadisticas/valoraciones").text
    assert "Tardaron mucho" in lista and "Técnica Uno" in lista
    assert "Tardaron mucho" in _ok(c, f"/estadisticas/valoraciones?tecnico={tec.id}").text
    assert "Tardaron mucho" not in _ok(c, f"/estadisticas/valoraciones?tecnico={coord.id}").text
    sup = fabrica.usuario(t, "supervisor")
    assert "Valoraciones del equipo" in _ok(_entrar(web, sup, fabrica), "/coordinacion").text
    _ = Usuario
