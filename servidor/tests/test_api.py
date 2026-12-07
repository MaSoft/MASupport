"""API del móvil: vinculación por QR (un uso), inicio de sesión con doble factor, permisos e idempotencia."""

import io
import re
from datetime import datetime, timedelta, timezone

import pyotp
from PIL import Image
from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import (
    Asistencia, CodigoVinculacion, EmpresaExterna, Mensaje, RegistroTiempo, SuperAdmin, Tenant, Ticket, TokenDispositivo, Usuario,
)
from app.seguridad.cifrado import cifrar, descifrar
from app.seguridad.claves import hash_contrasena, huella, nueva_semilla_totp
from app.servicios import asistencias as asvc
from app.servicios import tickets as svc


def _token(web, t, u, fabrica):
    c = web()
    r = c.post("/api/v1/sesion", json={"email": u.email, "clave": fabrica.clave, "dispositivo": "Prueba",
                                        **({"codigo": pyotp.TOTP(descifrar(u.totp_secreto, "totp")).now()} if u.totp_secreto else {})})
    assert r.status_code == 200, r.text
    return c, {"Authorization": f"Bearer {r.json()['token']}"}


def test_vincular_qr_un_solo_uso(web, fabrica):
    t = fabrica.empresa()
    u = fabrica.usuario(t, "tecnico")
    with nueva_sesion(t.id) as db:
        db.add(CodigoVinculacion(tenant_id=t.id, usuario_id=u.id, hash=huella("codigo-qr-1"), caduca=datetime.now(timezone.utc) + timedelta(minutes=10)))
        db.commit()
    c = web()
    r = c.post("/api/v1/vincular", json={"codigo": "codigo-qr-1", "dispositivo": "Xiaomi"})
    assert r.status_code == 200 and r.json()["token"].startswith("mas_")
    assert c.post("/api/v1/vincular", json={"codigo": "codigo-qr-1"}).status_code == 400
    cab = {"Authorization": f"Bearer {r.json()['token']}"}
    assert c.get("/api/v1/yo", headers=cab).json()["rol"] == "tecnico"
    with nueva_sesion(t.id) as db:
        tk = db.execute(select(TokenDispositivo)).scalar_one()
        assert tk.hash != r.json()["token"]  # solo se guarda el hash


def test_sesion_pide_doble_factor_y_token_de_otra_empresa_no_vale(web, fabrica):
    a = fabrica.empresa("A", "a.test")
    fabrica.empresa("B", "b.test")
    u = fabrica.usuario(a, "coordinador", email="co@a.es")
    c = web("a.test")
    r = c.post("/api/v1/sesion", json={"email": "co@a.es", "clave": fabrica.clave})
    assert r.status_code == 401 and r.json()["necesita_codigo"]
    r = c.post("/api/v1/sesion", json={"email": "co@a.es", "clave": fabrica.clave, "codigo": pyotp.TOTP(descifrar(u.totp_secreto, "totp")).now()})
    token = r.json()["token"]
    assert web("b.test").get("/api/v1/yo", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert web("a.test").get("/api/v1/yo", headers={"Authorization": "Bearer mas_xx_falso"}).status_code == 401


def test_cliente_no_usa_la_api(web, fabrica):
    t = fabrica.empresa()
    fabrica.usuario(t, "cliente", email="cli@x.es")
    r = web().post("/api/v1/sesion", json={"email": "cli@x.es", "clave": fabrica.clave})
    assert r.status_code == 401


def test_cronometro_e_idempotencia(web, fabrica):
    t = fabrica.empresa()
    u = fabrica.usuario(t, "tecnico")
    with nueva_sesion(t.id) as db:
        tk = svc.crear_ticket(db, db.get(Tenant, t.id), asunto="A", cuerpo="", origen="manual", asignado=db.get(Usuario, u.id))
        db.commit()
        numero = tk.numero
    c, cab = _token(web, t, u, fabrica)
    hace = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
    assert c.post("/api/v1/cronometro/iniciar", json={"ticket": numero, "momento": hace}, headers=cab | {"Idempotency-Key": "op-1"}).status_code == 200
    r1 = c.post("/api/v1/cronometro/parar", json={}, headers=cab | {"Idempotency-Key": "op-2"})
    r2 = c.post("/api/v1/cronometro/parar", json={}, headers=cab | {"Idempotency-Key": "op-2"})
    assert r1.json() == r2.json() and r1.json()["minutos"] in (30, 31)
    with nueva_sesion(t.id) as db:
        assert len(db.execute(select(RegistroTiempo)).scalars().all()) == 1
    # Mensaje repetido por reintento sin cobertura: se aplica una vez
    for _ in range(2):
        c.post(f"/api/v1/tickets/{numero}/mensajes", json={"texto": "Nota desde el móvil", "interno": True}, headers=cab | {"Idempotency-Key": "op-3"})
    with nueva_sesion(t.id) as db:
        assert len(db.execute(select(Mensaje).where(Mensaje.cuerpo == "Nota desde el móvil")).scalars().all()) == 1


def test_externo_parte_desde_el_movil(web, fabrica):
    t = fabrica.empresa()
    coord = fabrica.usuario(t, "coordinador")
    with nueva_sesion(t.id) as db:
        ten = db.get(Tenant, t.id)
        ext = EmpresaExterna(tenant_id=t.id, nombre="Ext")
        db.add(ext)
        db.flush()
        u = Usuario(tenant_id=t.id, email="ex@e.es", nombre="Externo", rol="externo_tecnico", externa_id=ext.id, password_hash=hash_contrasena(fabrica.clave))
        otro = Usuario(tenant_id=t.id, email="otro@e.es", nombre="Otro", rol="externo_tecnico", externa_id=None, password_hash=hash_contrasena(fabrica.clave))
        db.add_all([u, otro])
        tk = svc.crear_ticket(db, ten, asunto="Visita", cuerpo="Problema", origen="manual")
        db.flush()
        a = asvc.crear(db, ten, tk, db.get(Usuario, coord.id), externa=ext, ejecutor=u, modalidad="presencial", fecha=None, duracion=60,
                       direccion="", persona="", telefono="", instrucciones="")
        db.commit()
        numero, email = a.numero, u.email
    c = web()
    cab = {"Authorization": "Bearer " + c.post("/api/v1/sesion", json={"email": email, "clave": fabrica.clave}).json()["token"]}
    assert c.get("/api/v1/tickets", headers=cab).status_code == 403
    assert c.get("/api/v1/asistencias", headers=cab).json()["asistencias"][0]["numero"] == numero
    assert c.post(f"/api/v1/asistencias/{numero}/aceptar", headers=cab).status_code == 200
    assert c.post(f"/api/v1/asistencias/{numero}/llegada", json={"momento": (datetime.now(timezone.utc) - timedelta(minutes=45)).isoformat()}, headers=cab).status_code == 200
    im = Image.new("RGB", (200, 80), "white")
    for x in range(10, 190):
        im.putpixel((x, 40), (0, 0, 0))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    r = c.post(f"/api/v1/asistencias/{numero}/parte", headers=cab, data={"trabajo": "Hecho", "firmante": "Cliente"},
               files={"firma": ("firma.png", buf.getvalue(), "image/png")})
    assert r.status_code == 200, r.text
    assert r.json()["estado"] == "terminada" and 44 <= r.json()["minutos"] <= 46
    c2 = web()
    cab2 = {"Authorization": "Bearer " + c2.post("/api/v1/sesion", json={"email": "otro@e.es", "clave": fabrica.clave}).json()["token"]}
    assert c2.get(f"/api/v1/asistencias/{numero}", headers=cab2).status_code == 404


def test_plataforma_solo_en_su_dominio_y_con_doble_factor(web, fabrica):
    fabrica.empresa()
    semilla = nueva_semilla_totp()
    with nueva_sesion() as db:
        db.add(SuperAdmin(email="sa@masoft.es", nombre="Masoft", password_hash=hash_contrasena(fabrica.clave), totp_secreto=cifrar(semilla, "totp"), totp_activo=True))
        db.commit()
    assert web("uno.test").get("/plataforma/login").status_code == 404
    c = web("plataforma.test")
    csrf = re.search(r'name="csrf" value="([^"]+)"', c.get("/plataforma/login").text).group(1)
    assert c.post("/plataforma/login", data={"email": "sa@masoft.es", "clave": fabrica.clave, "codigo": "000000", "csrf": csrf}).status_code == 401
    r = c.post("/plataforma/login", data={"email": "sa@masoft.es", "clave": fabrica.clave, "codigo": pyotp.TOTP(semilla).now(), "csrf": csrf})
    assert r.status_code == 303
    r = c.get("/plataforma")
    assert r.status_code == 200 and "Soporte Uno" in r.text
    r = c.post("/plataforma/empresas", data={"csrf": csrf, "nombre": "Nueva SL", "acceso": "nueva", "admin_nombre": "Admin Nueva",
                                             "admin_email": "admin@nueva.es"})
    assert r.status_code == 200 and "https://nueva.plataforma.test/invitacion/" in r.text  # 0.22.1: sale el enlace
    with nueva_sesion() as db:
        t = db.execute(select(Tenant).where(Tenant.nombre == "Nueva SL")).scalar_one()
    with nueva_sesion(t.id) as db:
        assert db.execute(select(Usuario)).scalar_one().rol == "admin"
    _ = (Asistencia, Ticket)


def test_raiz_de_la_plataforma_lleva_al_acceso(web):
    r = web("plataforma.test").get("/")
    assert r.status_code == 303 and r.headers["location"] == "/plataforma/login"
    assert web("nadie.test").get("/").status_code == 404


def test_plataforma_da_el_enlace_de_invitacion_sin_correo(web, fabrica):
    semilla = nueva_semilla_totp()
    with nueva_sesion() as db:
        db.add(SuperAdmin(email="sa2@masoft.es", nombre="Masoft", password_hash=hash_contrasena(fabrica.clave), totp_secreto=cifrar(semilla, "totp"), totp_activo=True))
        db.commit()
    c = web("plataforma.test")
    csrf = re.search(r'name="csrf" value="([^"]+)"', c.get("/plataforma/login").text).group(1)
    c.post("/plataforma/login", data={"email": "sa2@masoft.es", "clave": fabrica.clave, "codigo": pyotp.TOTP(semilla).now(), "csrf": csrf})
    c.post("/plataforma/empresas", data={"csrf": csrf, "nombre": "Pruebas SL", "acceso": "pruebas", "admin_nombre": "Admin Pruebas",
                                         "admin_email": "admin@pruebas.es"})
    with nueva_sesion() as db:
        t = db.execute(select(Tenant).where(Tenant.nombre == "Pruebas SL")).scalar_one()
    assert "Enlace de invitación" in c.get("/plataforma").text
    r = c.post(f"/plataforma/empresas/{t.id}", data={"csrf": csrf, "accion": "invitacion"})
    assert r.status_code == 200
    enlace = re.search(r'value="(http://pruebas\.plataforma\.test/invitacion/[^"]+)"', r.text).group(1)
    ruta = enlace.split("pruebas.plataforma.test", 1)[1]
    p = web("pruebas.plataforma.test").get(ruta)
    assert p.status_code == 200 and "Activa tu acceso" in p.text
    # La empresa entra por su dirección automática (0.22.0); en el dominio base solo está la plataforma.
    assert web("plataforma.test").get("/plataforma/login").status_code == 200
