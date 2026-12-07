"""Documentación al personal: envío, lectura y aceptación con fecha y hora, nóminas (una persona y nunca a una
subcontrata), archivo cifrado, visibilidad por grupos y aviso a administración de lo no leído."""

from datetime import timedelta

from sqlalchemy import select

from app.bd import nueva_sesion
from app.config import ajustes
from app.modelos import Documento, DocumentoDestinatario, EmpresaExterna, Notificacion, Tenant, Usuario
from app.servicios import documentacion as doc
from tests.test_it import _entrar
from tests.test_pantallas import _ok


def _escenario(fabrica, **ajustes_empresa):
    t = fabrica.empresa(ajustes=ajustes_empresa)
    admin = fabrica.usuario(t, "admin")
    adm = fabrica.usuario(t, "administracion", nombre="Rosa Administración")
    tec = fabrica.usuario(t, "tecnico", nombre="Ana Técnica")
    tec2 = fabrica.usuario(t, "tecnico", nombre="Javier Técnico")
    with nueva_sesion(t.id) as db:
        e = EmpresaExterna(tenant_id=t.id, nombre="TecnoCanarias")
        db.add(e)
        db.commit()
        eid = e.id
    ext = fabrica.usuario(t, "externo_tecnico", nombre="Sergio Externo", externa_id=eid)
    return t, admin, adm, tec, tec2, ext


def _doc(tid):
    with nueva_sesion(tid) as db:
        return db.execute(select(Documento).order_by(Documento.creado.desc())).scalars().first()


def test_envio_lectura_y_aceptacion_con_registro(web, fabrica):
    t, _admin, adm, tec, tec2, _ext = _escenario(fabrica)
    a = _entrar(web, adm, fabrica)
    assert "Nuevo envío" in _ok(a, "/documentacion").text
    r = a.post("/documentacion/nuevo", data={"csrf": a.csrf, "tipo": "vacaciones", "titulo": "Turnos de vacaciones de verano",
                                             "texto": "Elegid quincena antes del día 30.", "pide_aceptacion": "1", "grupo": "tecnicos"},
               files={"archivo": ("calendario.pdf", b"%PDF-1.4 calendario de prueba", "application/pdf")}, follow_redirects=True)
    assert "Enviado a 2 personas" in r.text
    d = _doc(t.id)
    # El archivo va cifrado en el almacén
    assert b"calendario de prueba" not in (ajustes().almacen_ruta / d.archivo_ruta).read_bytes()
    c = _entrar(web, tec, fabrica)
    pagina = _ok(c, "/inicio").text
    assert 'href="/documentacion"' in pagina and 'contador rojo">1<' in pagina
    assert "Sin leer" in _ok(c, "/documentacion").text
    ficha = _ok(c, f"/documentacion/{d.id}").text
    assert "He leído" in ficha and "Acepto / Recibí conforme" in ficha
    assert c.get(f"/documentacion/{d.id}/archivo").content == b"%PDF-1.4 calendario de prueba"
    c.post(f"/documentacion/{d.id}/leido", data={"csrf": c.csrf})
    r = c.post(f"/documentacion/{d.id}/responder", data={"csrf": c.csrf, "respuesta": "no_conforme", "comentario": " "}, follow_redirects=True)
    assert "Explica por qué" in r.text
    c.post(f"/documentacion/{d.id}/responder", data={"csrf": c.csrf, "respuesta": "acepto"})
    r = c.post(f"/documentacion/{d.id}/responder", data={"csrf": c.csrf, "respuesta": "no_conforme", "comentario": "cambio"}, follow_redirects=True)
    assert "Ya respondiste" in r.text
    with nueva_sesion(t.id) as db:
        dd = db.execute(select(DocumentoDestinatario).where(DocumentoDestinatario.usuario_id == tec.id)).scalar_one()
        assert dd.abierto_en and dd.leido_en and dd.respuesta == "acepto" and dd.respuesta_en and dd.leido_ip
    # Administración ve el registro y lo exporta
    ficha = _ok(a, f"/documentacion/{d.id}").text
    assert "Ana Técnica" in ficha and "Javier Técnico" in ficha and "Sin leer" in ficha
    csv = a.get(f"/documentacion/{d.id}/registro.csv").text
    assert "Ana Técnica" in csv and "Acepto" in csv
    # Otro técnico que no es destinatario no lo ve; tras retirarlo, el destinatario tampoco abre el archivo
    otro = fabrica.usuario(t, "tecnico")
    assert _entrar(web, otro, fabrica).get(f"/documentacion/{d.id}").status_code == 404
    a.post(f"/documentacion/{d.id}/retirar", data={"csrf": a.csrf})
    assert c.get(f"/documentacion/{d.id}/archivo").status_code == 404
    assert "Retirado" in _ok(c, f"/documentacion/{d.id}").text
    assert c.get("/documentacion/nuevo").status_code == 404  # un técnico no envía
    _ = tec2


def test_nominas_solo_una_persona_y_nunca_a_subcontratas(web, fabrica):
    t, _admin, adm, tec, tec2, ext = _escenario(fabrica)
    a = _entrar(web, adm, fabrica)
    base = {"csrf": a.csrf, "tipo": "nomina", "titulo": "Nómina de octubre", "texto": "Adjunta"}
    r = a.post("/documentacion/nuevo", data={**base, "para": [str(tec.id), str(tec2.id)]}, follow_redirects=True)
    assert "envíala a una sola persona" in r.text
    r = a.post("/documentacion/nuevo", data={**base, "para": str(ext.id)}, follow_redirects=True)
    assert "no para subcontratas" in r.text
    r = a.post("/documentacion/nuevo", data={**base, "para": str(tec.id)}, follow_redirects=True)
    assert "Enviado a 1 persona" in r.text
    # Un aviso sí puede ir a la subcontrata
    r = a.post("/documentacion/nuevo", data={"csrf": a.csrf, "tipo": "aviso", "titulo": "Cierre por obras", "texto": "x", "grupo": "subcontratas"},
               follow_redirects=True)
    assert "Enviado a 1 persona" in r.text
    assert "Cierre por obras" in _ok(_entrar(web, ext, fabrica), "/documentacion").text


def test_grupos_ocultos_y_seccion_desactivada(web, fabrica):
    t, admin, adm, tec, _tec2, ext = _escenario(fabrica, documentacion_grupos=["coordinacion", "administracion"])
    c = _entrar(web, tec, fabrica)
    assert 'href="/documentacion"' not in _ok(c, "/inicio").text and c.get("/documentacion").status_code == 404
    a = _entrar(web, adm, fabrica)
    a.post("/documentacion/nuevo", data={"csrf": a.csrf, "tipo": "aviso", "titulo": "X", "texto": "x", "para": [str(tec.id), str(ext.id)]})
    assert _doc(t.id) is None  # personas de grupos ocultos: no se pueden elegir
    g = _entrar(web, admin, fabrica)
    g.post("/admin/ajustes", data={"csrf": g.csrf, "documentacion_aviso_dias": "7", "dias": ["0"], "inicio": "08:00", "fin": "17:00"})
    with nueva_sesion() as db:
        assert db.get(Tenant, t.id).ajustes["documentacion_activa"] is False
    assert a.get("/documentacion").status_code == 404


def test_aviso_de_no_leido_a_administracion(fabrica):
    t, admin, adm, tec, tec2, _ext = _escenario(fabrica)
    with nueva_sesion(t.id) as db:
        ten = db.get(Tenant, t.id)
        d = doc.enviar(db, ten, db.get(Usuario, admin.id), tipo="informacion", titulo="Nuevo protocolo", texto="Leed", pide_aceptacion=False,
                       destinatarios_ids={tec.id, tec2.id}, archivo=None)
        db.flush()
        doc.marcar_leido(doc.destinatario(db, d, tec.id), "1.2.3.4")
        assert doc.avisar_sin_leer(db, ten) == 0  # aún no han pasado 7 días
        d.creado = d.creado - timedelta(days=8)
        assert doc.avisar_sin_leer(db, ten) == 1
        assert doc.avisar_sin_leer(db, ten) == 0  # solo una vez
        db.commit()
        avisos = db.execute(select(Notificacion).where(Notificacion.titulo == "No leído: Nuevo protocolo")).scalars().all()
        assert {n.usuario_id for n in avisos} == {admin.id, adm.id} and "Javier Técnico" in avisos[0].texto and "Ana" not in avisos[0].texto
