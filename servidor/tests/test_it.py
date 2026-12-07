"""Gestión IT: pedidos con administración (sin importes), asistencia que espera material, recepción con números de serie,
equipos en el parte firmado, configuración por pasos, cambio de equipo con borrado, permisos y aislamiento."""

import io
import re

import pyotp
import pytest
from PIL import Image
from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import (
    Asistencia, CambioEquipo, Contacto, Empresa, Equipo, EquipoEvento, Pedido, PlantillaConfig, Tenant, Ticket, Usuario,
)
from app.seguridad.cifrado import descifrar
from app.servicios import asistencias as asvc
from app.servicios import it
from app.servicios import tickets as svc

from tests.test_pantallas import _ok, demo, entrar  # noqa: F401  (fixture demo)


def _entrar(web, u, fabrica, host="uno.test"):
    c = web(host)
    csrf = re.search(r'name="csrf" value="([^"]+)"', c.get("/login").text).group(1)
    r = c.post("/login", data={"email": u.email, "clave": fabrica.clave, "csrf": csrf})
    assert r.status_code == 303, r.text[:300]
    if r.headers["location"] == "/login/doble-factor":
        r = c.post("/login/doble-factor", data={"codigo": pyotp.TOTP(descifrar(u.totp_secreto, "totp")).now(), "csrf": csrf})
        assert r.status_code == 303
    c.csrf = csrf
    return c


def _api(web, u, fabrica):
    c = web()
    datos = {"email": u.email, "clave": fabrica.clave}
    if u.totp_secreto:
        datos["codigo"] = pyotp.TOTP(descifrar(u.totp_secreto, "totp")).now()
    r = c.post("/api/v1/sesion", json=datos)
    assert r.status_code == 200, r.text
    return c, {"Authorization": "Bearer " + r.json()["token"]}


def _escenario(fabrica):
    """Empresa de soporte con cliente, ticket asignado a un técnico y asistencia aceptada del técnico."""
    t = fabrica.empresa()
    admin = fabrica.usuario(t, "admin")
    coord = fabrica.usuario(t, "coordinador")
    tec = fabrica.usuario(t, "tecnico", nombre="Técnica")
    adm = fabrica.usuario(t, "administracion", nombre="Administración")
    with nueva_sesion(t.id) as db:
        ten = db.get(Tenant, t.id)
        e = Empresa(tenant_id=t.id, nombre="Cliente Uno")
        db.add(e)
        db.flush()
        c = Contacto(tenant_id=t.id, nombre="Lucía", email="lucia@cliente.es", empresa_id=e.id, nivel="autorizado")
        db.add(c)
        db.flush()
        tk = svc.crear_ticket(db, ten, asunto="Portátil nuevo", cuerpo="Hace falta un portátil", origen="manual", contacto=c,
                              asignado=db.get(Usuario, tec.id), avisar_cliente=False)
        a = asvc.crear(db, ten, tk, db.get(Usuario, coord.id), externa=None, ejecutor=db.get(Usuario, tec.id), modalidad="presencial",
                       fecha=None, duracion=60, direccion="Calle 1", persona="Lucía", telefono="", instrucciones="")
        db.commit()
        datos = {"t": t, "admin": admin, "coord": coord, "tec": tec, "adm": adm, "empresa_id": e.id, "contacto_id": c.id,
                 "ticket": tk.numero, "asistencia": a.numero}
    return datos


def _png() -> bytes:
    im = Image.new("RGB", (200, 80), "white")
    for x in range(10, 190):
        im.putpixel((x, 40), (0, 0, 0))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def test_pedido_completo_con_administracion_y_asistencia_que_espera(web, fabrica):
    d = _escenario(fabrica)
    tec = _entrar(web, d["tec"], fabrica)
    # El técnico lo solicita desde su ticket; con importes no hay nada que rellenar.
    r = tec.get(f"/pedidos/nuevo?ticket={d['ticket']}")
    assert r.status_code == 200 and "€" not in r.text
    r = tec.post("/pedidos/nuevo", data={"csrf": tec.csrf, "ticket": d["ticket"], "motivo": "equipo_nuevo", "contacto_id": d["contacto_id"],
                                         "cantidad": ["2", "1"], "descripcion": ["Portátil 14\", 16 GB", "Ratón"], "tipo_equipo": ["portatil", ""],
                                         "descripcion_general": "Para dos incorporaciones"})
    assert r.status_code == 303, r.text[:300]
    with nueva_sesion(d["t"].id) as db:
        p = db.execute(select(Pedido)).scalar_one()
        assert p.estado == "solicitado"
        numero = p.numero
        a = db.execute(select(Asistencia).where(Asistencia.numero == d["asistencia"])).scalar_one()
        it.vincular_pedido(db, a, p)
        db.commit()
    # El técnico no puede registrar el presupuesto ni la compra.
    assert tec.post(f"/pedidos/{numero}/presupuesto", data={"csrf": tec.csrf, "numero_presupuesto": "X"}).status_code == 403
    # La asistencia no se puede empezar (web y móvil).
    r = tec.post(f"/asistencias/{d['asistencia']}/llegada", data={"csrf": tec.csrf})
    with nueva_sesion(d["t"].id) as db:
        assert db.execute(select(Asistencia).where(Asistencia.numero == d["asistencia"])).scalar_one().estado == "aceptada"
    assert "Esperando presupuesto" in tec.get(f"/asistencias/{d['asistencia']}").text
    c, cab = _api(web, d["tec"], fabrica)
    assert c.get(f"/api/v1/asistencias/{d['asistencia']}", headers=cab).json()["espera"] == "Esperando presupuesto"
    r = c.post(f"/api/v1/asistencias/{d['asistencia']}/llegada", json={}, headers=cab)
    assert r.status_code == 409 and "Falta material" in r.json()["detail"]
    # Administración: presupuesto, aceptación y pedido al proveedor. No ve tickets ni asistencias ni la agenda.
    adm = _entrar(web, d["adm"], fabrica)
    assert adm.get("/inicio").headers["location"] == "/pedidos"
    for url in ("/tickets", f"/tickets/{d['ticket']}", "/agenda", "/asistencias", f"/asistencias/{d['asistencia']}", "/inventario"):
        assert adm.get(url).status_code in (403, 404), url
    r = _ok(adm, f"/pedidos/{numero}")
    assert "Portátil 14" in r.text and "Hace falta un portátil" not in r.text
    assert adm.post(f"/pedidos/{numero}/presupuesto", data={"csrf": adm.csrf, "numero_presupuesto": "P-1"}).status_code == 303
    assert adm.post(f"/pedidos/{numero}/aceptar", data={"csrf": adm.csrf, "aceptado_por": "Lucía", "fecha": "2026-10-16"}).status_code == 303
    assert c.get(f"/api/v1/asistencias/{d['asistencia']}", headers=cab).json()["espera"] == "Esperando material"
    assert adm.post(f"/pedidos/{numero}/pedir", data={"csrf": adm.csrf, "proveedor": "Proveedor S.L.", "numero_pedido": "PC-1",
                                                      "entrega_prevista": "2026-10-20"}).status_code == 303
    # La API móvil no es para administración.
    assert web().post("/api/v1/sesion", json={"email": d["adm"].email, "clave": fabrica.clave}).status_code == 401
    # Recepción parcial con número de serie → equipo «Por preparar» en el inventario del cliente.
    with nueva_sesion(d["t"].id) as db:
        lineas = it.lineas_de(db, db.execute(select(Pedido)).scalar_one())
        portatil, raton = lineas
    r = tec.post(f"/pedidos/{numero}/recibir", data={"csrf": tec.csrf, f"series_{portatil.id}": "SN-001", f"unidades_{portatil.id}": "0",
                                                     f"unidades_{raton.id}": "1"})
    assert r.status_code == 303
    with nueva_sesion(d["t"].id) as db:
        p = db.execute(select(Pedido)).scalar_one()
        assert p.estado == "parcial"
        e = db.execute(select(Equipo).where(Equipo.numero_serie == "SN-001")).scalar_one()
        assert e.estado == "por_preparar" and e.empresa_id == d["empresa_id"] and e.contacto_id == d["contacto_id"]
    # Un número de serie repetido no entra dos veces.
    r = c.post(f"/api/v1/pedidos/{numero}/recibir", json={"lineas": [{"id": str(portatil.id), "series": ["sn-001"]}]}, headers=cab)
    assert r.status_code == 409
    # Desde el móvil, con la misma clave de idempotencia dos veces: se recibe una sola vez.
    cab_id = cab | {"Idempotency-Key": "recibir-1"}
    for _ in range(2):
        r = c.post(f"/api/v1/pedidos/{numero}/recibir", json={"lineas": [{"id": str(portatil.id), "series": ["SN-002"]}]}, headers=cab_id)
        assert r.status_code == 200, r.text
    assert r.json()["estado"] == "recibido"
    with nueva_sesion(d["t"].id) as db:
        assert len(db.execute(select(Equipo)).scalars().all()) == 2
    # Ya se puede empezar.
    assert c.post(f"/api/v1/asistencias/{d['asistencia']}/llegada", json={}, headers=cab).status_code == 200


def test_equipos_en_el_parte_firmado(web, fabrica):
    d = _escenario(fabrica)
    with nueva_sesion(d["t"].id) as db:
        e = db.get(Empresa, d["empresa_id"])
        u = db.get(Usuario, d["admin"].id)
        nuevo = it.crear_equipo(db, e, {"tipo": "portatil", "marca": "HP", "modelo": "ProBook", "numero_serie": "NUEVO-1"}, None, u, estado="preparando")
        viejo = it.crear_equipo(db, e, {"tipo": "portatil", "marca": "HP", "modelo": "Viejo", "numero_serie": "VIEJO-1"}, None, u)
        db.commit()
        id_nuevo, id_viejo = nuevo.id, viejo.id
    c, cab = _api(web, d["tec"], fabrica)
    n = d["asistencia"]
    assert c.post(f"/api/v1/asistencias/{n}/equipos", json={"serie": "nuevo-1", "papel": "instalado"}, headers=cab).status_code == 200
    r = c.post(f"/api/v1/asistencias/{n}/equipos", json={"equipo": str(id_viejo), "papel": "retirado"}, headers=cab)
    assert r.status_code == 200 and len(r.json()["equipos"]) == 2
    assert c.post(f"/api/v1/asistencias/{n}/equipos", json={"serie": "NO-EXISTE"}, headers=cab).status_code == 404
    assert c.post(f"/api/v1/asistencias/{n}/llegada", json={}, headers=cab).status_code == 200
    r = c.post(f"/api/v1/asistencias/{n}/parte", headers=cab, data={"trabajo": "Cambio de portátil", "firmante": "Lucía"},
               files={"firma": ("firma.png", _png(), "image/png")})
    assert r.status_code == 200, r.text
    assert "Entregado: Portátil HP ProBook · S/N NUEVO-1" in r.json()["equipos_parte"]
    with nueva_sesion(d["t"].id) as db:
        assert db.get(Equipo, id_nuevo).estado == "en_uso"
        assert db.get(Equipo, id_viejo).estado == "retirado"
        a = db.execute(select(Asistencia).where(Asistencia.numero == n)).scalar_one()
        t = db.get(Ticket, a.ticket_id)
        import hashlib

        from app.config import ajustes
        firma = hashlib.sha256((ajustes().almacen_ruta / a.firma_ruta).read_bytes()).hexdigest()
        assert asvc.huella_parte(a, t, firma) == a.huella
        # Cambiar el modelo del equipo después no altera el parte (se guardó el texto del momento de la firma).
        db.get(Equipo, id_nuevo).modelo = "Otro"
        db.flush()
        assert asvc.huella_parte(a, t, firma) == a.huella
        db.rollback()
    # Firmado el parte, los equipos ya no se cambian.
    assert c.post(f"/api/v1/asistencias/{n}/equipos", json={"equipo": str(id_viejo), "quitar": True}, headers=cab).status_code == 409
    adm = _entrar(web, d["admin"], fabrica)
    assert adm.get(f"/asistencias/{n}/parte.pdf").content[:4] == b"%PDF"


def test_configuracion_por_pasos_y_sin_contrasenas(web, fabrica):
    d = _escenario(fabrica)
    adm = _entrar(web, d["admin"], fabrica)
    r = adm.post("/inventario/plantillas", data={"csrf": adm.csrf, "nombre": "Portátil", "tipo_equipo": "portatil",
                                                 "pasos": "Actualizar\nCifrar el disco\nContraseña: Hola1234"})
    assert r.status_code == 303
    with nueva_sesion(d["t"].id) as db:
        assert db.execute(select(PlantillaConfig)).scalar_one_or_none() is None
    adm.post("/inventario/plantillas", data={"csrf": adm.csrf, "nombre": "Portátil", "tipo_equipo": "portatil", "pasos": "Actualizar\nCifrar el disco"})
    r = adm.post("/inventario/nuevo", data={"csrf": adm.csrf, "empresa_id": d["empresa_id"], "tipo": "portatil", "marca": "Dell",
                                            "numero_serie": "D-1", "notas": "PIN = 4455"})
    with nueva_sesion(d["t"].id) as db:
        assert db.execute(select(Equipo)).scalar_one_or_none() is None
    adm.post("/inventario/nuevo", data={"csrf": adm.csrf, "empresa_id": d["empresa_id"], "tipo": "portatil", "marca": "Dell", "numero_serie": "D-1",
                                        "notas": "Clave de recuperación en Entra ID"})
    r = adm.post("/inventario/nuevo", data={"csrf": adm.csrf, "empresa_id": d["empresa_id"], "tipo": "portatil", "numero_serie": "d-1"})
    with nueva_sesion(d["t"].id) as db:
        assert len(db.execute(select(Equipo)).scalars().all()) == 1
        e = db.execute(select(Equipo)).scalar_one()
        pl = db.execute(select(PlantillaConfig)).scalar_one()
        eid = e.id
    # El técnico no ve el equipo hasta que está en su asistencia; entonces lo configura desde el móvil.
    c, cab = _api(web, d["tec"], fabrica)
    assert c.get(f"/api/v1/equipos/{eid}", headers=cab).status_code == 404
    assert c.post(f"/api/v1/asistencias/{d['asistencia']}/equipos", json={"equipo": str(eid)}, headers=cab).status_code == 200
    ficha = c.get(f"/api/v1/equipos/{eid}", headers=cab).json()
    assert ficha["plantillas"][0]["id"] == str(pl.id)
    conf = c.post(f"/api/v1/equipos/{eid}/configurar", json={"plantilla": str(pl.id)}, headers=cab).json()
    for i in range(2):
        r = c.post(f"/api/v1/configuraciones/{conf['id']}/paso", json={"indice": i, "hecho": True}, headers=cab | {"Idempotency-Key": f"p{i}"})
        assert r.status_code == 200
    assert r.json()["estado"] == "terminada"
    assert c.post(f"/api/v1/configuraciones/{conf['id']}/paso", json={"indice": 0, "hecho": True, "nota": "password: Abcd.1234"}, headers=cab).status_code == 400
    with nueva_sesion(d["t"].id) as db:
        textos = [ev.texto for ev in db.execute(select(EquipoEvento).where(EquipoEvento.equipo_id == eid)).scalars()]
        assert any("terminada" in x for x in textos)
        assert db.get(Equipo, eid).estado == "en_uso"  # ya estaba en uso: configurar no lo cambia


def test_cambio_de_equipo_con_borrado(web, fabrica):
    d = _escenario(fabrica)
    with nueva_sesion(d["t"].id) as db:
        e = db.get(Empresa, d["empresa_id"])
        u = db.get(Usuario, d["admin"].id)
        c = db.get(Contacto, d["contacto_id"])
        viejo = it.crear_equipo(db, e, {"tipo": "portatil", "modelo": "Viejo", "numero_serie": "V-1"}, c, u)
        nuevo = it.crear_equipo(db, e, {"tipo": "portatil", "modelo": "Nuevo", "numero_serie": "N-1"}, None, u, estado="por_preparar")
        db.commit()
        ids = (viejo.id, nuevo.id)
    adm = _entrar(web, d["admin"], fabrica)
    r = adm.post("/cambios/nuevo", data={"csrf": adm.csrf, "sale": ids[0], "entra": ids[1]})
    assert r.status_code == 303
    cid = r.headers["location"].rsplit("/", 1)[1]
    assert "Falta entregar" in adm.post(f"/cambios/{cid}/terminar", data={"csrf": adm.csrf, "destino": "reciclaje"}, follow_redirects=True).text
    adm.post(f"/cambios/{cid}/datos", data={"csrf": adm.csrf, "nota": "Documentos"})
    adm.post(f"/cambios/{cid}/entregado", data={"csrf": adm.csrf})
    assert adm.get(f"/cambios/{cid}/borrado.pdf").status_code == 404
    adm.post(f"/cambios/{cid}/borrado", data={"csrf": adm.csrf, "metodo": "criptografico", "nota": "Herramienta del fabricante"})
    assert adm.get(f"/cambios/{cid}/borrado.pdf").content[:4] == b"%PDF"
    assert adm.post(f"/cambios/{cid}/terminar", data={"csrf": adm.csrf, "destino": "reciclaje"}).status_code == 303
    with nueva_sesion(d["t"].id) as db:
        cambio = db.get(CambioEquipo, ids[0].__class__(cid))
        assert cambio.estado == "terminado"
        assert db.get(Equipo, ids[0]).estado == "retirado"
        nuevo = db.get(Equipo, ids[1])
        assert nuevo.estado == "en_uso" and nuevo.contacto_id == d["contacto_id"]


def test_aislamiento_y_portal(web, fabrica):
    d = _escenario(fabrica)
    otra = fabrica.empresa("Soporte Dos", "dos.test")
    with nueva_sesion(d["t"].id) as db:
        e = db.get(Empresa, d["empresa_id"])
        u = db.get(Usuario, d["admin"].id)
        c = db.get(Contacto, d["contacto_id"])
        eq = it.crear_equipo(db, e, {"tipo": "movil", "modelo": "Galaxy", "numero_serie": "M-1"}, c, u)
        e2 = Empresa(tenant_id=d["t"].id, nombre="Otro cliente")
        db.add(e2)
        db.flush()
        it.crear_equipo(db, e2, {"tipo": "movil", "modelo": "Ajeno", "numero_serie": "M-2"}, None, u)
        it.crear_pedido(db, db.get(Tenant, d["t"].id), u, e, contacto=c, ticket=None, motivo="material", descripcion="", lineas=[(1, "Funda", "")])
        it.crear_pedido(db, db.get(Tenant, d["t"].id), u, e2, contacto=None, ticket=None, motivo="material", descripcion="", lineas=[(1, "Cable ajeno", "")])
        cli = Usuario(tenant_id=d["t"].id, email="lucia@cliente.es", nombre="Lucía", rol="cliente", contacto_id=c.id,
                      password_hash=u.password_hash)
        db.add(cli)
        db.commit()
        eid = eq.id
    # Seguridad por filas: desde la otra empresa de soporte no existe nada.
    with nueva_sesion(otra.id) as db:
        assert db.execute(select(Equipo)).scalars().all() == []
        assert db.execute(select(Pedido)).scalars().all() == []
    # El cliente ve sus equipos y pedidos, no los de otro cliente; no entra en la ficha interna.
    with nueva_sesion(d["t"].id) as db:
        cli = db.execute(select(Usuario).where(Usuario.rol == "cliente")).scalar_one()
    pc = _entrar(web, cli, fabrica)
    r = _ok(pc, "/portal/equipos")
    assert "Galaxy" in r.text and "Ajeno" not in r.text
    r = _ok(pc, "/portal/pedidos")
    assert "Funda" in r.text and "Cable ajeno" not in r.text and "En estudio" in r.text
    assert pc.get(f"/equipos/{eid}").status_code == 404
    assert pc.get("/pedidos").status_code in (403, 404)


def test_pantallas_gestion_it(web, demo):  # noqa: F811
    c = entrar(web, "admin@demo.es")
    with nueva_sesion(demo) as db:
        e = db.execute(select(Equipo).order_by(Equipo.creado)).scalars().first()
        p = db.execute(select(Pedido).order_by(Pedido.numero)).scalars().first()
        cambio = db.execute(select(CambioEquipo)).scalars().first()
        emp = db.execute(select(Empresa)).scalars().first()
        espera = db.execute(select(Asistencia).order_by(Asistencia.numero)).scalars().first()
    for url in ["/inventario", f"/inventario?empresa={emp.id}", "/inventario?estado=retirado&q=hp", "/inventario/nuevo", f"/inventario/nuevo?empresa={emp.id}",
                "/inventario/plantillas", f"/equipos/{e.id}", "/pedidos", "/pedidos?estado=todos", "/pedidos/nuevo", f"/pedidos/nuevo?empresa={emp.id}",
                f"/pedidos/{p.numero}", f"/cambios/{cambio.id}", f"/empresas/{emp.id}"]:
        _ok(c, url)
    for n in range(1, 6):
        _ok(c, f"/pedidos/{n}")
    assert "Esperando material" in _ok(c, f"/asistencias/{espera.numero}").text
    adm = entrar(web, "administracion@demo.es")
    for url in ["/pedidos", "/pedidos?estado=solicitado", "/perfil"]:
        _ok(adm, url)
    for n in range(1, 6):
        _ok(adm, f"/pedidos/{n}")
    ana = entrar(web, "ana@demo.es")
    for url in ["/pedidos", "/pedidos/1"]:
        _ok(ana, url)
    assert ana.get("/inventario").status_code == 403
    with nueva_sesion(demo) as db:
        cli = db.execute(select(Usuario).where(Usuario.rol == "cliente")).scalar_one()
    pc = entrar(web, cli.email)
    for url in ["/portal/pedidos", "/portal/equipos"]:
        _ok(pc, url)


@pytest.mark.parametrize("texto,valido", [("contraseña: Hola1234", False), ("PIN = 1234", False), ("BitLocker: 123456-654321", False),
                                          ("Clave de recuperación en Entra ID", True), ("Clave: en el gestor del cliente", True)])
def test_filtro_de_secretos(texto, valido):
    if valido:
        assert it.sin_secretos(texto) == texto
    else:
        with pytest.raises(it.ErrorIT):
            it.sin_secretos(texto)
