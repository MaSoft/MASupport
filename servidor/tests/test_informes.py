"""0.15.0: informes en PDF para clientes (mensual, de proyecto y de incidencia) que no salen sin la aprobación de
coordinación o de un administrador; lo aprobado es exactamente lo que se envía (PDF congelado con su huella)."""

from datetime import date

from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import Contacto, CorreoSaliente, Empresa, Informe, Notificacion, Tenant, Ticket, Usuario
from app.servicios import correo_saliente, informes_pdf
from app.servicios import informes as svc
from tests.test_pantallas import _ok, demo, entrar  # noqa: F401


def _textos(flowables) -> str:
    """Todo el texto de una lista de elementos de reportlab (párrafos y tablas), para buscar en él."""
    trozos = []
    for f in flowables:
        if hasattr(f, "text"):
            trozos.append(f.text)
        if hasattr(f, "_cellvalues"):
            for fila in f._cellvalues:
                trozos.append(_textos([c for c in fila if not isinstance(c, str)]) + " ".join(c for c in fila if isinstance(c, str)))
        if hasattr(f, "_content"):
            trozos.append(_textos(f._content))
    return " ".join(trozos)


def _informe(tid, numero):
    with nueva_sesion(tid) as db:
        i = db.execute(select(Informe).where(Informe.numero == numero)).scalar_one()
        db.expunge(i)
        return i


def test_informes_con_aprobacion(web, demo, monkeypatch):  # noqa: F811
    with nueva_sesion(demo) as db:
        ten = db.get(Tenant, demo)
        e = db.execute(select(Empresa).join(Ticket, Ticket.empresa_id == Empresa.id).order_by(Empresa.nombre)).scalars().first()
        eid, enombre = e.id, e.nombre
        responsable = db.execute(select(Contacto).where(Contacto.empresa_id == eid, Contacto.email != "")).scalars().first()
        responsable.recibe_informes = True
        correo_resp = responsable.email.lower()
        tecnicos = [u.nombre for u in db.execute(select(Usuario).where(Usuario.rol == "tecnico")).scalars()]
        ticket = db.execute(select(Ticket).where(Ticket.empresa_id == eid).order_by(Ticket.numero)).scalars().first().numero
        db.commit()
        from app.servicios.tiempo import hoy_local
        hoy = hoy_local(ten)
    mes = f"{hoy:%Y-%m}"

    # Administración prepara el mensual: de partida va al responsable.
    adm = entrar(web, "administracion@demo.es")
    assert "Informes" in _ok(adm, "/informes").text
    r = adm.post("/informes/nuevo", data={"csrf": adm.csrf, "tipo": "mensual", "empresa_id": str(eid), "mes": mes})
    assert r.status_code == 303 and r.headers["location"] == "/informes/1"
    inf = _informe(demo, 1)
    assert inf.estado == "borrador" and inf.destinatarios == [correo_resp] and inf.desde == date(hoy.year, hoy.month, 1)
    assert enombre in _ok(adm, "/informes/1").text
    r = adm.get("/informes/1/pdf")
    assert r.status_code == 200 and r.content.startswith(b"%PDF") and len(r.content) > 3000
    # Sin nombres de técnicos en el contenido.
    with nueva_sesion(demo) as db:
        texto = _textos(svc._historia_mensual(db, db.get(Tenant, demo), db.get(Informe, inf.id), informes_pdf.estilos(db.get(Tenant, demo))))
    assert "Detalle de las solicitudes" in texto and not any(n in texto for n in tecnicos)

    # Destinatarios: correos no válidos fuera; uno externo válido se admite. Pedir aprobación congela el PDF.
    r = adm.post("/informes/1/guardar", data={"csrf": adm.csrf, "para": [correo_resp], "otros": "no-es-un-correo", "nota": "x"})
    assert _informe(demo, 1).nota == ""
    adm.post("/informes/1/guardar", data={"csrf": adm.csrf, "para": [correo_resp], "otros": "gerencia@cliente.es",
                                          "nota": "Mes tranquilo.", "accion": "solicitar"})
    inf = _informe(demo, 1)
    assert inf.estado == "pendiente" and inf.destinatarios == [correo_resp, "gerencia@cliente.es"] and len(inf.pdf_sha256) == 64
    with nueva_sesion(demo) as db:
        assert db.execute(select(CorreoSaliente).where(CorreoSaliente.adjunto_ruta != "")).first() is None
        avisados = {u.email for u in db.execute(select(Usuario).join(Notificacion, Notificacion.usuario_id == Usuario.id)
                                                .where(Notificacion.titulo == "Informe nº 1 para aprobar")).scalars()}
    assert avisados == {"admin@demo.es", "coordinacion@demo.es"}
    # Administración no aprueba; ya no se puede cambiar.
    assert adm.post("/informes/1/aprobar", data={"csrf": adm.csrf}).status_code == 403
    adm.post("/informes/1/guardar", data={"csrf": adm.csrf, "para": [], "nota": "cambio"})
    assert _informe(demo, 1).nota == "Mes tranquilo."

    # Coordinación aprueba: un correo por destinatario con el PDF congelado adjunto.
    coord = entrar(web, "coordinacion@demo.es")
    assert "Aprobar y enviar" in _ok(coord, "/informes/1").text
    r = coord.post("/informes/1/aprobar", data={"csrf": coord.csrf})
    assert r.status_code == 303
    inf = _informe(demo, 1)
    assert inf.estado == "enviado" and inf.enviado_en
    with nueva_sesion(demo) as db:
        correos = db.execute(select(CorreoSaliente).where(CorreoSaliente.adjunto_ruta == inf.pdf_ruta)).scalars().all()
        assert sorted(c.para for c in correos) == sorted([correo_resp, "gerencia@cliente.es"])
        assert all("Mes tranquilo." in c.cuerpo and c.adjunto_nombre.endswith(f"-{inf.numero}.pdf") for c in correos)
        # Envío real: el PDF va adjunto.
        enviados = []
        monkeypatch.setattr(correo_saliente, "_buzon_envio", lambda *_: None)
        monkeypatch.setattr(correo_saliente, "_smtp", lambda *a: enviados.append(a[-1]))
        a = correo_saliente.ajustes()
        monkeypatch.setattr(a, "smtp_host", "smtp.prueba"), monkeypatch.setattr(a, "smtp_remitente", "soporte@prueba.es")
        correo_saliente.enviar_uno(db, db.get(Tenant, demo), correos[0])
    adjuntos = list(enviados[0].iter_attachments())
    assert len(adjuntos) == 1 and adjuntos[0].get_content_type() == "application/pdf" and adjuntos[0].get_content().startswith(b"%PDF")
    assert coord.post("/informes/1/borrar", data={"csrf": coord.csrf}).status_code == 303 and _informe(demo, 1).estado == "enviado"

    # Informe de una incidencia preparado por coordinación: lo aprueba otra persona (el administrador), que lo devuelve.
    r = coord.post(f"/tickets/{ticket}/informe", data={"csrf": coord.csrf})
    assert r.status_code == 303 and r.headers["location"] == "/informes/2"
    assert _ok(coord, "/informes/2/pdf").content.startswith(b"%PDF")
    coord.post("/informes/2/solicitar", data={"csrf": coord.csrf})
    coord.post("/informes/2/aprobar", data={"csrf": coord.csrf})
    assert _informe(demo, 2).estado == "pendiente"  # nadie aprueba lo suyo si hay otra persona que pueda
    adm_total = entrar(web, "admin@demo.es")
    adm_total.post("/informes/2/devolver", data={"csrf": adm_total.csrf, "motivo": "Falta la explicación de la causa"})
    inf2 = _informe(demo, 2)
    assert inf2.estado == "borrador" and inf2.motivo_rechazo == "Falta la explicación de la causa" and inf2.pdf_ruta is None
    with nueva_sesion(demo) as db:
        assert db.execute(select(Notificacion).where(Notificacion.titulo == "Informe nº 2 devuelto")).first()

    # «Todos los que tuvieron actividad»: no repite la empresa que ya tiene el suyo de ese mes.
    adm.post("/informes/nuevo", data={"csrf": adm.csrf, "tipo": "mensual", "empresa_id": "todas", "mes": mes})
    with nueva_sesion(demo) as db:
        mensuales = db.execute(select(Informe.empresa_id).where(Informe.tipo == "mensual")).scalars().all()
    assert len(mensuales) == len(set(mensuales)) and len(mensuales) >= 2

    # El técnico no ve los informes.
    assert entrar(web, "ana@demo.es").get("/informes").status_code in (403, 404)
