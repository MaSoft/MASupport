"""0.26.1: Administración gestiona el control horario como el administrador (petición del usuario, 21/10/2026): ve los
fichajes de todos, exporta para la gestoría, resuelve correcciones y crea el enlace de la Inspección. Coordinación sigue
gestionándolo. Nadie aprueba su propia corrección."""

import re
from datetime import datetime, timedelta

from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import CorreccionFichaje, Notificacion, Usuario
from tests.test_pantallas import _ok, demo, entrar  # noqa: F401


def _pedir(c, motivo: str, usuario_id=None):
    datos = {"csrf": c.csrf, "accion": "anadir", "tipo": "salida", "fecha": (datetime.now() - timedelta(days=2)).date().isoformat(),
             "hora": "17:05", "motivo": motivo}
    if usuario_id:
        datos["usuario_id"] = str(usuario_id)
    return c.post("/control-horario/correcciones", data=datos, follow_redirects=True)


def test_administracion_gestiona_el_control_horario(web, demo):  # noqa: F811
    ana = entrar(web, "ana@demo.es")
    assert "Corrección enviada" in _pedir(ana, "Salí a las cinco y olvidé fichar").text
    with nueva_sesion(demo) as db:
        rosa = db.execute(select(Usuario).where(Usuario.email == "administracion@demo.es")).scalar_one()
        ana_id = db.execute(select(Usuario.id).where(Usuario.email == "ana@demo.es")).scalar_one()
        cid = db.execute(select(CorreccionFichaje.id).where(CorreccionFichaje.motivo == "Salí a las cinco y olvidé fichar")).scalar_one()
        # El aviso de la corrección le llega también a Administración.
        assert db.execute(select(Notificacion).where(Notificacion.usuario_id == rosa.id,
                                                     Notificacion.titulo.like("%pide corregir su fichaje%"))).first()
        rosa_id = rosa.id

    adm = entrar(web, "administracion@demo.es")
    r = _ok(adm, "/control-horario")
    assert 'href="/control-horario" class="activo"' in r.text and 'href="/control-horario/equipo"' in r.text
    r = _ok(adm, "/control-horario/equipo")
    assert "Ana" in r.text and "Salí a las cinco y olvidé fichar" in r.text and "Acceso para la Inspección" in r.text
    _ok(adm, f"/control-horario/equipo?usuario={ana_id}")
    x = adm.get("/control-horario/exportar.xlsx")
    assert x.status_code == 200 and x.content[:2] == b"PK"
    pdf = adm.get(f"/control-horario/mes.pdf?usuario={ana_id}")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert adm.post(f"/control-horario/correcciones/{cid}/aprobar", data={"csrf": adm.csrf}).status_code == 303
    with nueva_sesion(demo) as db:
        c = db.get(CorreccionFichaje, cid)
        assert c.estado == "aprobada" and c.revisado_por_id == rosa_id
    # Enlace de solo lectura para la Inspección.
    r = adm.post("/control-horario/inspeccion", data={"csrf": adm.csrf}, headers={"hx-request": "true"})
    assert re.search(r'/registro-jornada/[^"]+', r.text)

    # Su propia corrección no la aprueba ella: la resuelve otra persona (coordinación o el administrador).
    assert "Corrección enviada" in _pedir(adm, "Olvidé fichar la salida del martes").text
    with nueva_sesion(demo) as db:
        propia = db.execute(select(CorreccionFichaje.id).where(CorreccionFichaje.motivo == "Olvidé fichar la salida del martes")).scalar_one()
    adm.post(f"/control-horario/correcciones/{propia}/aprobar", data={"csrf": adm.csrf})
    with nueva_sesion(demo) as db:
        assert db.get(CorreccionFichaje, propia).estado == "pendiente"
    coord = entrar(web, "coordinacion@demo.es")
    assert coord.post(f"/control-horario/correcciones/{propia}/aprobar", data={"csrf": coord.csrf}).status_code == 303
    with nueva_sesion(demo) as db:
        assert db.get(CorreccionFichaje, propia).estado == "aprobada"

    # Administración también puede proponer una corrección a otra persona (la acepta la persona).
    assert "Corrección enviada" in _pedir(adm, "Falta la salida del jueves", usuario_id=ana_id).text
    # Los técnicos siguen sin ver el control horario de los demás.
    assert ana.get("/control-horario/equipo").status_code == 403
    assert ana.get("/control-horario/exportar.xlsx").status_code == 403
    assert ana.post("/control-horario/inspeccion", data={"csrf": ana.csrf}).status_code == 403
