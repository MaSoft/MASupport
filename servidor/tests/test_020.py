"""0.20.0: tipo de empresa «IT interno» (departamentos, sedes opcionales y empleados) junto a «Soporte multicliente»."""

import re
import sys
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import select

from app import vocabulario
from app.bd import fijar_tenant, nueva_sesion
from app.modelos import ConfigSso, Contacto, Empresa, Equipo, Informe, Sede, Tenant, Ticket, Usuario
from app.seguridad.cifrado import cifrar
from app.servicios import tickets as svc
from tests.test_it import _entrar

PLANTILLAS = Path(__file__).resolve().parent.parent / "app" / "plantillas"


def _it(fabrica, sedes=True, host="it.test"):
    t = fabrica.empresa(nombre="Hoteles IT", host=host, tipo="it_interno", ajustes={"sedes_activas": sedes})
    return t, fabrica.usuario(t, "admin", con_2fa=False)


def test_vocabulario_completo_en_los_dos_tipos():
    """Toda palabra que pide una plantilla («V.xxx» o «NIVELES_V.xxx») existe en los dos tipos (si no, saldría vacía)."""
    usadas = set()
    for p in PLANTILLAS.rglob("*.html"):
        usadas |= set(re.findall(r"\bV\.(\w+)", p.read_text(encoding="utf-8")))
    assert usadas, "ninguna plantilla usa el vocabulario"
    for tipo, voc in vocabulario.VOCABULARIO.items():
        faltan = usadas - set(voc)
        assert not faltan, f"{tipo}: faltan {sorted(faltan)}"
    assert set(vocabulario._SOPORTE) == set(vocabulario._IT_INTERNO)
    assert set(vocabulario.NIVELES["soporte"]) == set(vocabulario.NIVELES["it_interno"])


def test_soporte_sigue_igual_e_it_interno_cambia_textos(web, fabrica):
    s = fabrica.empresa()
    a = _entrar(web, fabrica.usuario(s, "admin", con_2fa=False), fabrica)
    p = a.get("/empresas").text
    assert "Empresas cliente" in p and "NIF" in p and "Departamento" not in p
    t, admin = _it(fabrica, sedes=False)
    b = _entrar(web, admin, fabrica, host="it.test")
    p = b.get("/empresas").text
    assert "Departamentos" in p and "Empresas cliente" not in p and "NIF" not in p and "Bolsa" not in p
    assert ">Empleados<" in b.get("/contactos").text
    menu = b.get("/inicio").text
    assert "Organización" in menu and "Departamentos" in menu
    # Sin sedes activadas no hay sedes.
    assert "Añadir sede" not in p and b.post("/sedes", data={"csrf": b.csrf, "nombre": "X"}).status_code == 404


def test_sedes_departamentos_filtro_y_estadisticas(web, fabrica):
    t, admin = _it(fabrica)
    a = _entrar(web, admin, fabrica, host="it.test")
    assert "Añadir sede" in a.get("/empresas").text
    a.post("/sedes", data={"csrf": a.csrf, "nombre": "Hotel Norte", "direccion": "Calle 1"})
    a.post("/sedes", data={"csrf": a.csrf, "nombre": "hotel norte"})  # repetida: no se crea
    a.post("/sedes", data={"csrf": a.csrf, "nombre": "Hotel Sur"})
    with nueva_sesion(t.id) as db:
        sedes = {x.nombre: x.id for x in db.execute(select(Sede)).scalars()}
    assert set(sedes) == {"Hotel Norte", "Hotel Sur"}
    a.post("/empresas/nueva", data={"csrf": a.csrf, "nombre": "Recepción Norte", "sede_id": str(sedes["Hotel Norte"]),
                                    "nif": "B123", "dominios_correo": "norte.es", "bolsa_horas": "10", "activo": "1"})
    a.post("/empresas/nueva", data={"csrf": a.csrf, "nombre": "Cocina Sur", "sede_id": str(sedes["Hotel Sur"]), "activo": "1"})
    with nueva_sesion(t.id) as db:
        fijar_tenant(db, t.id)
        deps = {e.nombre: e for e in db.execute(select(Empresa)).scalars()}
        norte = deps["Recepción Norte"]
        assert norte.sede_id == sedes["Hotel Norte"] and norte.nif == "" and norte.dominios_correo == "" and norte.bolsa_minutos == 0
        tenant = db.get(Tenant, t.id)
        for dep, asunto in ((norte, "Impresora de recepción"), (deps["Cocina Sur"], "Horno sin red")):
            c = Contacto(tenant_id=t.id, nombre="Empleado " + dep.nombre, email=f"{dep.nombre[:3].lower()}@hotel.es", empresa_id=dep.id)
            db.add(c)
            db.flush()
            svc.crear_ticket(db, tenant, asunto=asunto, cuerpo="x", origen="telefono", contacto=c, avisar_cliente=False)
        db.commit()
    lista = a.get(f"/tickets?vista=todos&sede={sedes['Hotel Norte']}").text
    assert "Impresora de recepción" in lista and "Horno sin red" not in lista and ">Sede<" in lista
    stats = a.get("/estadisticas").text
    assert "Por sede" in stats and "Hotel Norte" in stats and "Por departamento" in stats and "Facturable" not in stats


def test_informe_mensual_de_una_sede(web, fabrica):
    t, admin = _it(fabrica)
    with nueva_sesion(t.id) as db:
        fijar_tenant(db, t.id)
        sede = Sede(tenant_id=t.id, nombre="Hotel Norte")
        db.add(sede)
        db.flush()
        tenant = db.get(Tenant, t.id)
        for nombre in ("Recepción", "Cocina"):
            dep = Empresa(tenant_id=t.id, nombre=nombre, sede_id=sede.id)
            db.add(dep)
            db.flush()
            c = Contacto(tenant_id=t.id, nombre="Jefe " + nombre, email=f"{nombre.lower()}@hotel.es", empresa_id=dep.id, recibe_informes=True)
            db.add(c)
            db.flush()
            svc.crear_ticket(db, tenant, asunto=f"Avería {nombre}", cuerpo="x", origen="telefono", contacto=c, avisar_cliente=False)
        db.commit()
        sid = sede.id
    a = _entrar(web, admin, fabrica, host="it.test")
    hoy = date.today()
    formulario = a.get("/informes").text
    assert f'value="sede:{sid}"' in formulario
    r = a.post("/informes/nuevo", data={"csrf": a.csrf, "tipo": "mensual", "mes": f"{hoy:%Y-%m}", "empresa_id": f"sede:{sid}"})
    assert r.status_code == 303 and "/informes/" in r.headers["location"]
    with nueva_sesion(t.id) as db:
        fijar_tenant(db, t.id)
        inf = db.execute(select(Informe)).scalar_one()
        assert inf.empresa_id is None and inf.sede_id == sid
        assert set(inf.destinatarios) == {"recepción@hotel.es", "cocina@hotel.es"}
        numero = inf.numero
    assert "Sede Hotel Norte" in a.get(f"/informes/{numero}").text
    pdf = a.get(f"/informes/{numero}/pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"


def test_it_interno_sin_rol_it_interino(web, fabrica):
    t, admin = _it(fabrica, sedes=False)
    a = _entrar(web, admin, fabrica, host="it.test")
    with nueva_sesion(t.id) as db:
        fijar_tenant(db, t.id)
        db.add(Empresa(tenant_id=t.id, nombre="Recepción"))
        db.commit()
    assert 'value="it_interino"' not in a.get("/admin/usuarios").text
    a.post("/admin/usuarios/nuevo", data={"csrf": a.csrf, "nombre": "X", "email": "x@hotel.es", "rol": "it_interino"})
    with nueva_sesion(t.id) as db:
        fijar_tenant(db, t.id)
        assert db.execute(select(Usuario).where(Usuario.email == "x@hotel.es")).scalar_one_or_none() is None


def test_plataforma_tipo_al_crear_y_cambio_solo_sin_datos(web, fabrica):
    import pyotp

    from app.modelos import SuperAdmin
    from app.seguridad.claves import hash_contrasena, nueva_semilla_totp
    semilla = nueva_semilla_totp()
    with nueva_sesion() as db:
        db.add(SuperAdmin(email="sa20@masoft.es", nombre="Masoft", password_hash=hash_contrasena(fabrica.clave),
                          totp_secreto=cifrar(semilla, "totp"), totp_activo=True))
        db.commit()
    c = web("plataforma.test")
    csrf = re.search(r'name="csrf" value="([^"]+)"', c.get("/plataforma/login").text).group(1)
    c.post("/plataforma/login", data={"email": "sa20@masoft.es", "clave": fabrica.clave, "codigo": pyotp.TOTP(semilla).now(), "csrf": csrf})
    assert "IT interno" in c.get("/plataforma").text
    c.post("/plataforma/empresas", data={"csrf": csrf, "nombre": "Cadena SL", "acceso": "cadena", "tipo": "it_interno",
                                         "admin_nombre": "Admin", "admin_email": "admin@cadena.es"})
    with nueva_sesion() as db:
        t = db.execute(select(Tenant).where(Tenant.nombre == "Cadena SL")).scalar_one()
    assert t.tipo == "it_interno"
    c.post(f"/plataforma/empresas/{t.id}", data={"csrf": csrf, "accion": "tipo", "tipo": "soporte"})  # sin datos: se cambia
    with nueva_sesion() as db:
        assert db.get(Tenant, t.id).tipo == "soporte"
        fijar_tenant(db, t.id)
        db.add(Empresa(tenant_id=t.id, nombre="Cliente"))
        db.commit()
    c.post(f"/plataforma/empresas/{t.id}", data={"csrf": csrf, "accion": "tipo", "tipo": "it_interno"})  # con datos: no
    with nueva_sesion() as db:
        assert db.get(Tenant, t.id).tipo == "soporte"


def test_importar_empleados_y_equipos_de_microsoft(fabrica):
    from app.servicios import organizacion
    t, admin = _it(fabrica)
    with nueva_sesion(t.id) as db:
        fijar_tenant(db, t.id)
        db.add(Sede(tenant_id=t.id, nombre="Hotel Norte"))
        db.add(Contacto(tenant_id=t.id, nombre="", email="ana@hotel.es"))  # ya estaba, sin nombre
        db.commit()
    usuarios = [
        {"id": "1", "displayName": "Ana Pérez", "mail": "ana@hotel.es", "department": "Recepción", "officeLocation": "Hotel Norte", "accountEnabled": True},
        {"id": "2", "displayName": "Luis Gil", "userPrincipalName": "luis@hotel.es", "department": "Cocina", "jobTitle": "Chef", "accountEnabled": True},
        {"id": "3", "displayName": "De baja", "mail": "baja@hotel.es", "department": "Cocina", "accountEnabled": False},
        {"id": "4", "displayName": "Invitado", "userPrincipalName": "x_otra.es#EXT#@hotel.onmicrosoft.com", "accountEnabled": True},
    ]
    with nueva_sesion(t.id) as db:
        fijar_tenant(db, t.id)
        tenant = db.get(Tenant, t.id)
        c = organizacion.importar_empleados(db, tenant, None, lista=usuarios)
        assert (c["nuevos"], c["actualizados"], c["omitidos"], c["departamentos"]) == (1, 1, 2, 2)
        c2 = organizacion.importar_empleados(db, tenant, None, lista=usuarios)  # repetir no duplica
        assert (c2["nuevos"], c2["departamentos"]) == (0, 0)
        ana = db.execute(select(Contacto).where(Contacto.email == "ana@hotel.es")).scalar_one()
        recepcion = db.get(Empresa, ana.empresa_id)
        assert ana.nombre == "Ana Pérez" and recepcion.nombre == "Recepción" and recepcion.sede_id is not None
        assert db.execute(select(Contacto).where(Contacto.email == "baja@hotel.es")).scalar_one_or_none() is None
        equipos = [{"id": "d1", "deviceName": "PC-REC", "serialNumber": "S1", "userPrincipalName": "ana@hotel.es", "operatingSystem": "Windows"},
                   {"id": "d2", "deviceName": "MOVIL", "serialNumber": "S2", "userPrincipalName": "nadie@hotel.es", "operatingSystem": "Android"}]
        u = db.get(Usuario, admin.id)
        e = organizacion.importar_equipos(db, tenant, u, lista=equipos)
        assert (e["nuevos"], e["actualizados"]) == (2, 0)
        assert organizacion.importar_equipos(db, tenant, u, lista=equipos)["nuevos"] == 0
        pc = db.execute(select(Equipo).where(Equipo.intune_id == "d1")).scalar_one()
        movil = db.execute(select(Equipo).where(Equipo.intune_id == "d2")).scalar_one()
        assert pc.empresa_id == recepcion.id and pc.contacto_id == ana.id
        assert db.get(Empresa, movil.empresa_id).nombre == organizacion.SIN_DEPARTAMENTO
        db.commit()


def test_empleado_entra_con_microsoft_en_it_interno_y_cliente_no_en_soporte(web, fabrica, monkeypatch):
    """IT interno: un empleado con portal entra con su cuenta del inquilino de la empresa sin vincularla. En multicliente,
    un cliente sigue teniendo que vincularla (su inquilino no es el de la empresa de soporte)."""
    from app.rutas import acceso
    from app.servicios import entra

    def preparar(t, email):
        with nueva_sesion(t.id) as db:
            fijar_tenant(db, t.id)
            db.add(ConfigSso(tenant_id=t.id, entra_tenant_id="inq-empresa", client_id="app", secreto_cifrado=cifrar("s", "entra"), activo=True))
            c = Contacto(tenant_id=t.id, nombre="Empleado", email=email)
            db.add(c)
            db.flush()
            db.add(Usuario(tenant_id=t.id, nombre="Empleado", email=email, rol="cliente", contacto_id=c.id, password_hash="x"))
            db.commit()

    monkeypatch.setattr(entra, "canjear_codigo", lambda *a, **k: {"id_token": "tok"})
    monkeypatch.setattr(entra, "validar_id_token", lambda tok, cid, nonce: {"tid": "inq-empresa", "oid": "o1", "preferred_username": "emp@hotel.es"})

    def vuelta(host, t):
        c = web(host)
        c.cookies.set(acceso.nombre_cookie(acceso.COOKIE_ENTRA), acceso._firmador().dumps(
            {"e": "est", "n": "non", "v": "ver", "m": "entrar", "u": None, "t": str(t.id)}))
        return c.get("/login/microsoft/vuelta?code=abc&state=est")

    it_t, _ = _it(fabrica, sedes=False)
    preparar(it_t, "emp@hotel.es")
    r = vuelta("it.test", it_t)
    assert r.status_code == 303 and "/login" not in r.headers["location"]
    sop = fabrica.empresa(nombre="Soporte", host="sop.test")
    preparar(sop, "emp@hotel.es")
    r = vuelta("sop.test", sop)
    assert r.headers["location"].startswith("/login")


def test_nombres_fijos_solo_cambian_al_pintar_it_interno():
    from app.permisos import NOMBRES_ROL
    from app.servicios.tickets import NOMBRES_ESTADO
    assert NOMBRES_ESTADO["pendiente"] == "Esperando al cliente" and NOMBRES_ROL.get("cliente") == "Cliente"
    marca = vocabulario.TIPO_PINTANDO.set("it_interno")
    try:
        assert NOMBRES_ESTADO["pendiente"] == "Esperando al empleado" and dict(NOMBRES_ROL.items())["cliente"] == "Empleado"
    finally:
        vocabulario.TIPO_PINTANDO.reset(marca)
    assert NOMBRES_ESTADO.get("pendiente") == "Esperando al cliente"


def test_reiniciar_demo_en_it_interno(web, fabrica, monkeypatch, capsys):
    from scripts import reiniciar_demo as rd
    t = fabrica.empresa(nombre="Cadena IT", host="demo-it.test", tipo="it_interno")
    fabrica.usuario(t, "admin", email="admin@masoft.es")
    monkeypatch.setattr(sys, "argv", ["reiniciar_demo", "demo-it.test"])
    monkeypatch.setattr("builtins.input", lambda _texto="": "Cadena IT")
    rd.main()
    salida = capsys.readouterr().out
    assert "IT interno" in salida and "Empleado con portal" in salida
    with nueva_sesion(t.id) as db:
        fijar_tenant(db, t.id)
        tenant = db.get(Tenant, t.id)
        assert vocabulario.sedes_activas(tenant)
        assert {x.nombre for x in db.execute(select(Sede)).scalars()} == set(rd.SEDES_IT)
        deps = db.execute(select(Empresa)).scalars().all()
        assert "Recepción · Hotel Puerto Azul" in {e.nombre for e in deps} and all(e.bolsa_minutos == 0 and not e.nif for e in deps)
        assert not db.execute(select(Usuario).where(Usuario.rol == "it_interino")).first()
        assert db.execute(select(Usuario).where(Usuario.email == "prueba12@masoft.es")).scalar_one().rol == "cliente"
        assert db.execute(select(Informe).where(Informe.sede_id.is_not(None))).first()
        assert db.execute(select(Ticket)).first()
    # Pantallas con la demo completa (dos técnicos con kilómetros: Kilometraje daba 500 desde la 0.14.0).
    from app.limites import limitador
    limitador.reset()
    clave = re.search(r"prueba1@masoft\.es\s+(\S{16})", salida).group(1)
    c = web("demo-it.test")
    csrf = re.search(r'name="csrf" value="([^"]+)"', c.get("/login").text).group(1)
    assert c.post("/login", data={"email": "prueba1@masoft.es", "clave": clave, "csrf": csrf}).status_code == 303
    assert c.get("/asistencias/kilometros").status_code == 200
    assert "Sedes" in c.get("/empresas").text and "Añadir sede" in c.get("/empresas").text
    lista = c.get("/tickets?vista=todos").text
    assert "Esperando al empleado" in lista and "Esperando al cliente" not in lista
    # Barrido como administrador, técnico y empleado: todo lo que se alcanza desde el menú sin errores ni «cliente» a la
    # vista (salvo los artículos de la base inicial de conocimiento, que son contenido técnico: «cliente de VPN»…).
    assert _barrer(c, "/inicio") > 150
    for numero, inicio in ((2, "/inicio"), (3, "/inicio"), (4, "/inicio"), (6, "/inicio"), (12, "/portal")):
        limitador.reset()
        clave = re.search(rf"prueba{numero}@masoft\.es\s+(\S{{16}})", salida).group(1)
        otro = web("demo-it.test")
        csrf = re.search(r'name="csrf" value="([^"]+)"', otro.get("/login").text).group(1)
        assert otro.post("/login", data={"email": f"prueba{numero}@masoft.es", "clave": clave, "csrf": csrf}).status_code == 303
        assert _barrer(otro, inicio) > 5, numero


def _barrer(c, inicio: str) -> int:
    import html as _html
    vistas, pendientes, con_cliente = set(), [inicio], {}
    for _nivel in range(4):
        siguientes = []
        for ruta in pendientes:
            if ruta in vistas or len(vistas) > 400:
                continue
            vistas.add(ruta)
            r = c.get(ruta)
            assert r.status_code < 500, (ruta, r.status_code)
            if r.status_code in (302, 303) and r.headers.get("location", "").startswith("/"):
                siguientes.append(r.headers["location"])
            if r.status_code != 200 or "text/html" not in r.headers.get("content-type", ""):
                continue
            visible = re.sub(r"<[^>]+>", " ", re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", r.text, flags=re.S))
            palabras = re.findall(r"[^.\n]{0,40}\bclientes?\b[^.\n]{0,40}", _html.unescape(visible), flags=re.I)
            if palabras and not re.fullmatch(r"/(conocimiento|portal/ayuda)/[0-9a-f-]{36}(\?editar=1)?", ruta):
                con_cliente[ruta] = palabras[:3]
            for href in re.findall(r'href="(/[^"#]*)"', r.text):
                href = _html.unescape(href)
                if not href.startswith(("/estaticos", "/salir", "/logout", "/marca.css")) and "descargar" not in href and "exportar" not in href:
                    siguientes.append(href)
        pendientes = siguientes
    assert not con_cliente, con_cliente
    return len(vistas)
