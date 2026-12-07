"""0.25.0 (sugerencias aceptadas por el usuario, 20/10/2026): ciclo de vida de los equipos de IT interno.

Etiquetas con QR que abren la ficha, actas de entrega y devolución firmadas (web y móvil), licencias con puestos y aviso
de caducidad, avisos de garantía y renovación, y el técnico de IT interno con el inventario de sus sedes en consulta.
"""

import base64
import io
import uuid
from datetime import date, timedelta

from sqlalchemy import select

from app.bd import nueva_sesion
from app.config import ajustes
from app.modelos import ActaEntrega, Equipo, EquipoEvento, Licencia, Notificacion
from app.servicios import ciclo_vida, tiempo
from tests.test_0230 import HOST, _equipo, _org, _sedes_de
from tests.test_it import _entrar


def _firma() -> str:
    from PIL import Image, ImageDraw
    im = Image.new("RGBA", (300, 120), (255, 255, 255, 0))
    ImageDraw.Draw(im).line([(10, 100), (80, 20), (150, 90), (290, 10)], fill=(15, 23, 42, 255), width=4)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def test_etiquetas_con_qr_de_la_ficha(web, fabrica, monkeypatch):
    t, i = _org(fabrica)
    a = _entrar(web, fabrica.usuario(t, "admin", con_2fa=False), fabrica, host=HOST)
    eq, _ = _equipo(t, i["rec"], "Portátil recepción")
    _equipo(t, i["coc"], "Tablet cocina")
    leidos = []
    import qrcode
    original = qrcode.make
    monkeypatch.setattr(qrcode, "make", lambda datos, **k: (leidos.append(datos), original(datos, **k))[1])
    r = a.get(f"/equipos/{eq}/etiqueta.pdf")
    assert r.status_code == 200 and r.content.startswith(b"%PDF") and leidos == [f"http://{HOST}/equipos/{eq}"]
    leidos.clear()
    r = a.get(f"/inventario/etiquetas.pdf?nodo=s:{i['sur']}")
    assert r.status_code == 200 and len(leidos) == 1 and "Etiquetas" in a.get("/inventario").text
    assert a.get("/inventario/etiquetas.pdf?q=no-existe").status_code == 404


def test_acta_de_entrega_y_devolucion(web, fabrica):
    t, i = _org(fabrica)
    tec = fabrica.usuario(t, "tecnico", con_2fa=False)
    eq, _ = _equipo(t, i["rec"], "Portátil para Luis")
    k = _entrar(web, tec, fabrica, host=HOST)
    assert "Se entrega a" in k.get(f"/equipos/{eq}/acta").text
    # Sin firma ni motivo: no.
    r = k.post(f"/equipos/{eq}/acta", data={"csrf": k.csrf, "tipo": "entrega", "contacto_id": str(i["luis"])}, follow_redirects=True)
    assert "Falta la firma" in r.text
    r = k.post(f"/equipos/{eq}/acta", data={"csrf": k.csrf, "tipo": "entrega", "contacto_id": str(i["luis"]), "accesorios": "Cargador",
                                            "firma": _firma()}, follow_redirects=True)
    assert "Acta de entrega nº 1 guardada" in r.text
    with nueva_sesion(t.id) as db:
        acta = db.execute(select(ActaEntrega)).scalar_one()
        e = db.get(Equipo, eq)
        assert (e.contacto_id, e.empresa_id, e.sede_id) == (i["luis"], i["coc"], i["sur"])
        assert acta.firmante_nombre == "Luis Sur" and len(acta.pdf_sha256) == 64
        assert (ajustes().almacen_ruta / acta.pdf_ruta).read_bytes().startswith(b"%PDF")
        textos = [x.texto for x in db.execute(select(EquipoEvento).where(EquipoEvento.equipo_id == eq)).scalars()]
    assert "Acta de entrega nº 1 firmada por Luis Sur" in textos
    assert k.get(f"/actas/{acta.id}.pdf").content.startswith(b"%PDF")
    assert "Entrega nº 1 · Luis Sur" in k.get(f"/equipos/{eq}").text
    # Devolución sin firma (con motivo): queda sin persona y el motivo en el acta.
    k.post(f"/equipos/{eq}/acta", data={"csrf": k.csrf, "tipo": "devolucion", "contacto_id": str(i["luis"]), "motivo_sin_firma": "Baja médica"})
    with nueva_sesion(t.id) as db:
        assert db.get(Equipo, eq).contacto_id is None
        dev = db.execute(select(ActaEntrega).where(ActaEntrega.numero == 2)).scalar_one()
        assert "Sin firma: Baja médica" in dev.observaciones and dev.firma_ruta is None


def test_acta_firmada_en_el_movil(web, fabrica):
    t, i = _org(fabrica)
    tec = fabrica.usuario(t, "tecnico", con_2fa=False)
    eq, _ = _equipo(t, i["rec"], "Móvil de Ana")
    c = web(HOST)
    r = c.post("/api/v1/sesion", json={"email": tec.email, "clave": fabrica.clave})
    c.headers["Authorization"] = "Bearer " + r.json()["token"]
    ficha = c.get(f"/api/v1/equipos/{eq}").json()
    assert ficha["actas"] is True
    datos = c.get(f"/api/v1/equipos/{eq}/acta").json()
    assert {x["nombre"] for x in datos["empleados"]} == {"Ana Norte", "Luis Sur"}
    clave = str(uuid.uuid4())
    cuerpo = {"tipo": "entrega", "contacto_id": str(i["ana"]), "firma": _firma(), "accesorios": "Funda"}
    r = c.post(f"/api/v1/equipos/{eq}/acta", json=cuerpo, headers={"Idempotency-Key": clave})
    assert r.json()["numero"] == 1
    assert c.post(f"/api/v1/equipos/{eq}/acta", json=cuerpo, headers={"Idempotency-Key": clave}).json()["numero"] == 1  # repetida: la misma
    with nueva_sesion(t.id) as db:
        assert len(db.execute(select(ActaEntrega)).scalars().all()) == 1 and db.get(Equipo, eq).contacto_id == i["ana"]


def test_licencias_puestos_y_avisos(web, fabrica):
    t, i = _org(fabrica)
    admin = fabrica.usuario(t, "admin", con_2fa=False)
    coord_sur = fabrica.usuario(t, "coordinador", con_2fa=False)
    _sedes_de(t, coord_sur, i["sur"])
    a = _entrar(web, admin, fabrica, host=HOST)
    with nueva_sesion(t.id) as db:
        hoy = tiempo.hoy_local(db.get(type(t), t.id))
    a.post("/licencias", data={"csrf": a.csrf, "producto": "Antivirus", "puestos": "1", "caduca": (hoy + timedelta(days=10)).isoformat(),
                               "aviso_dias": "15", "sede_id": str(i["norte"])})
    with nueva_sesion(t.id) as db:
        lic = db.execute(select(Licencia)).scalar_one()
    eq, _ = _equipo(t, i["rec"], "PC con antivirus")
    a.post(f"/licencias/{lic.id}/asignar", data={"csrf": a.csrf, "destino": f"e:{eq}"})
    r = a.post(f"/licencias/{lic.id}/asignar", data={"csrf": a.csrf, "destino": f"c:{i['ana']}"}, follow_redirects=True)
    assert "No quedan puestos libres" in r.text
    pagina = a.get("/licencias").text
    assert "1 / 1" in pagina and "PC con antivirus" in pagina and "Caduca el" in pagina
    assert "Antivirus" in a.get(f"/equipos/{eq}").text
    # Avisos diarios: licencia (a 10 días con aviso a 15), garantía a 20 días y renovación a 5; una sola vez.
    otro, _ = _equipo(t, i["coc"], "Impresora cocina")
    with nueva_sesion(t.id) as db:
        e = db.get(Equipo, otro)
        e.garantia_hasta, e.renovacion_prevista = hoy + timedelta(days=20), hoy + timedelta(days=5)
        db.commit()
        ten = db.get(type(t), t.id)
        r1 = ciclo_vida.avisos_diarios(db, ten, hoy)
        r2 = ciclo_vida.avisos_diarios(db, ten, hoy)
        db.commit()
        titulos = [n.titulo for n in db.execute(select(Notificacion).where(Notificacion.usuario_id == coord_sur.id)).scalars()]
    assert r1 == {"garantias": 1, "renovaciones": 1, "licencias": 1} and r2 == {"garantias": 0, "renovaciones": 0, "licencias": 0}
    # La coordinadora del sur: garantía y renovación de la impresora de cocina, no la licencia del norte.
    assert len(titulos) == 2 and all("Impresora" in x for x in titulos)
    # Filtro del inventario por ciclo de vida
    assert "Impresora cocina" in a.get("/inventario?aviso=garantia").text and "PC con antivirus" not in a.get("/inventario?aviso=garantia").text
    a.post(f"/equipos/{otro}/ciclo", data={"csrf": a.csrf, "renovacion_prevista": ""})
    with nueva_sesion(t.id) as db:
        assert db.get(Equipo, otro).renovacion_prevista is None and db.get(Equipo, otro).aviso_renovacion_en is None


def test_tecnico_de_it_interno_ve_el_inventario_de_sus_sedes(web, fabrica):
    t, i = _org(fabrica)
    tec = fabrica.usuario(t, "tecnico", con_2fa=False)
    _sedes_de(t, tec, i["norte"])
    eq_n, _ = _equipo(t, i["rec"], "Equipo del norte")
    eq_s, _ = _equipo(t, i["coc"], "Equipo del sur")
    k = _entrar(web, tec, fabrica, host=HOST)
    inv = k.get("/inventario").text
    assert "Equipo del norte" in inv and "Equipo del sur" not in inv and "Nuevo equipo" not in inv and "Etiquetas" not in inv
    assert k.get(f"/equipos/{eq_n}").status_code == 200 and k.get(f"/equipos/{eq_s}").status_code == 404
    assert k.post(f"/equipos/{eq_n}", data={"csrf": k.csrf, "modelo": "x"}).status_code == 403
    assert k.get(f"/equipos/{eq_n}/etiqueta.pdf").status_code == 403
    # En soporte multicliente, el técnico sigue sin inventario.
    s = fabrica.empresa()
    assert _entrar(web, fabrica.usuario(s, "tecnico", con_2fa=False), fabrica).get("/inventario").status_code == 403
    _ = date
