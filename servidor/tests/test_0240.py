"""0.24.0 (decisión del usuario del 20/10/2026): en IT interno, control de usuarios, correos y contraseñas.

- Cuentas de cada empleado (o compartidas de un departamento o sede), con su ámbito de sedes; importación de Microsoft 365.
- Bóveda cifrada en el navegador: el servidor solo guarda lo cifrado; abrir una entrada queda en la auditoría; la abre el
  administrador y quien él diga.
"""

import base64
import os
from datetime import datetime, timezone

from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import Auditoria, Boveda, Credencial, Cuenta, Usuario
from app.servicios import cuentas as svc
from tests.test_0230 import HOST, _equipo, _org, _sedes_de
from tests.test_it import _entrar


def _b64(n=32):
    return base64.b64encode(os.urandom(n)).decode()


def _json(c, url, datos):
    return c.post(url, json=datos, headers={"X-CSRF": c.csrf})


def test_cuentas_por_empleado_y_ambito(web, fabrica):
    t, i = _org(fabrica)
    admin = fabrica.usuario(t, "admin", con_2fa=False)
    a = _entrar(web, admin, fabrica, host=HOST)
    assert a.post("/cuentas", data={"csrf": a.csrf, "tipo": "correo"}, follow_redirects=True).text.count("Escribe el usuario o el correo") == 1
    a.post("/cuentas", data={"csrf": a.csrf, "tipo": "microsoft365", "servicio": "Microsoft 365", "usuario": "ana@hoteles.es",
                             "contacto_id": str(i["ana"]), "mfa": "no", "licencias": "Business Standard"})
    a.post("/cuentas", data={"csrf": a.csrf, "tipo": "wifi", "servicio": "Wifi de cocina", "usuario": "COCINA-5G", "sede_id": str(i["sur"])})
    with nueva_sesion(t.id) as db:
        ana = db.execute(select(Cuenta).where(Cuenta.usuario == "ana@hoteles.es")).scalar_one()
        wifi = db.execute(select(Cuenta).where(Cuenta.usuario == "COCINA-5G")).scalar_one()
    assert (ana.empresa_id, ana.sede_id) == (i["rec"], i["norte"]) and wifi.sede_id == i["sur"] and wifi.contacto_id is None
    lista = a.get("/cuentas").text
    assert "ana@hoteles.es" in lista and "COCINA-5G" in lista and "Sin doble factor · 1" in lista
    # La ficha del empleado enseña sus cuentas y sus equipos.
    _equipo(t, i["rec"], "Portátil de Ana", contacto_id=i["ana"])
    ficha = a.get(f"/contactos/{i['ana']}").text
    assert "Sus cuentas" in ficha and "ana@hoteles.es" in ficha and "Portátil de Ana" in ficha and "Sin 2FA" in ficha
    # Técnico de Norte: ve la de Ana, no la wifi del Sur, y no puede crear.
    tec = fabrica.usuario(t, "tecnico", con_2fa=False)
    _sedes_de(t, tec, i["norte"])
    k = _entrar(web, tec, fabrica, host=HOST)
    vista = k.get("/cuentas").text
    assert "ana@hoteles.es" in vista and "COCINA-5G" not in vista and "Nueva cuenta" not in vista
    assert k.post("/cuentas", data={"csrf": k.csrf, "usuario": "x"}).status_code == 403
    assert k.post(f"/cuentas/{wifi.id}/quitar", data={"csrf": k.csrf}).status_code == 403
    # En soporte multicliente no existe.
    s = fabrica.empresa()
    b = _entrar(web, fabrica.usuario(s, "admin", con_2fa=False), fabrica)
    assert b.get("/cuentas").status_code == 404 and b.get("/boveda").status_code == 403


def test_importar_microsoft_365(fabrica):
    t, i = _org(fabrica)
    datos = {"usuarios": [
        {"id": "e1", "userPrincipalName": "ana@hoteles.es", "mail": "ana@hoteles.es", "accountEnabled": True,
         "assignedLicenses": [{"skuId": "sku-a"}, {"skuId": "sku-desconocida-123"}]},
        {"id": "e2", "userPrincipalName": "nuevo@hoteles.es", "mail": "", "accountEnabled": False, "assignedLicenses": []},
        {"id": "e3", "userPrincipalName": "x_otra.com#ext#@hoteles.onmicrosoft.com", "accountEnabled": True}],
        "skus": [{"skuId": "sku-a", "skuPartNumber": "O365_BUSINESS_PREMIUM"}],
        "accesos": [{"id": "e1", "signInActivity": {"lastSuccessfulSignInDateTime": "2026-10-19T08:00:00Z"}}],
        "mfa": [{"id": "e1", "isMfaRegistered": False}]}
    with nueva_sesion(t.id) as db:
        r = svc.importar_entra(db, db.get(type(t), t.id), datos)
        db.commit()
    assert (r["total"], r["nuevas"], r["omitidas"], r["sin_empleado"], r["avisos"]) == (2, 2, 1, 1, [])
    with nueva_sesion(t.id) as db:
        ana = db.execute(select(Cuenta).where(Cuenta.ref_externa == "entra:e1")).scalar_one()
        nuevo = db.execute(select(Cuenta).where(Cuenta.ref_externa == "entra:e2")).scalar_one()
    assert ana.contacto_id == i["ana"] and ana.sede_id == i["norte"] and ana.mfa == "no"
    assert ana.licencias == "O365_BUSINESS_PREMIUM, Licencia sku-desc" and ana.ultimo_acceso == datetime(2026, 10, 19, 8, tzinfo=timezone.utc)
    assert nuevo.estado == "bloqueada" and nuevo.contacto_id is None
    # Sin permisos opcionales: se importa igual y se avisa; repetir no duplica.
    datos |= {"skus": None, "accesos": None, "mfa": None}
    with nueva_sesion(t.id) as db:
        r = svc.importar_entra(db, db.get(type(t), t.id), datos)
        db.commit()
        assert db.execute(select(Cuenta)).scalars().all().__len__() == 2
    assert r["actualizadas"] == 2 and len(r["avisos"]) == 3 and "AuditLog.Read.All" in r["avisos"][1]


def test_boveda_solo_cifrado_auditoria_y_permisos(web, fabrica):
    t, i = _org(fabrica)
    admin = fabrica.usuario(t, "admin", con_2fa=False)
    tec = fabrica.usuario(t, "tecnico", con_2fa=False)
    a = _entrar(web, admin, fabrica, host=HOST)
    k = _entrar(web, tec, fabrica, host=HOST)
    assert k.get("/boveda").status_code == 403 and "Bóveda" not in k.get("/inicio").text.split("Conocimiento")[1][:300]
    assert a.get("/boveda/datos").json() == {"creada": False}
    # Menos vueltas de PBKDF2 de las exigidas o datos que no son base64: no.
    assert _json(a, "/boveda/crear", {"sal": _b64(16), "iteraciones": 1000, "clave_envuelta": _b64(60)}).status_code == 400
    assert _json(a, "/boveda/crear", {"sal": "no es base64!", "iteraciones": 600000, "clave_envuelta": _b64(60)}).status_code == 400
    assert _json(a, "/boveda/crear", {"sal": _b64(16), "iteraciones": 600000, "clave_envuelta": _b64(60)}).json() == {"ok": True}
    assert _json(a, "/boveda/crear", {"sal": _b64(16), "iteraciones": 600000, "clave_envuelta": _b64(60)}).status_code == 409
    cifrado = _b64(80)
    norte = _json(a, "/boveda/entradas", {"titulo": "Router recepción", "cifrado": cifrado, "sede_id": str(i["norte"])}).json()["id"]
    sur = _json(a, "/boveda/entradas", {"titulo": "Wifi cocina", "cifrado": _b64(80), "sede_id": str(i["sur"])}).json()["id"]
    with nueva_sesion(t.id) as db:
        assert db.get(Credencial, __import__("uuid").UUID(norte)).cifrado == cifrado  # tal cual: el servidor no lo toca
    # La lista no lleva el contenido; abrir sí, y queda auditado.
    lista = a.get("/boveda/datos").json()
    assert "cifrado" not in lista["entradas"][0] and {x["titulo"] for x in lista["entradas"]} == {"Router recepción", "Wifi cocina"}
    assert _json(a, f"/boveda/entradas/{norte}/abrir", {}).json() == {"cifrado": cifrado}
    with nueva_sesion(t.id) as db:
        assert db.execute(select(Auditoria).where(Auditoria.accion == "boveda_entrada_abierta", Auditoria.objeto_id == norte)).first()
    # El administrador le da acceso al técnico de Norte: ve la del norte y no la del sur; no crea ni cambia la frase.
    a.post(f"/admin/usuarios/{tec.id}", data={"csrf": a.csrf, "accion": "boveda"})
    _sedes_de(t, tec, i["norte"])
    k = _entrar(web, tec, fabrica, host=HOST)
    assert k.get("/boveda").status_code == 200 and 'href="/boveda"' in k.get("/inicio").text
    assert [x["titulo"] for x in k.get("/boveda/datos").json()["entradas"]] == ["Router recepción"]
    assert _json(k, f"/boveda/entradas/{sur}/abrir", {}).status_code == 404
    assert _json(k, "/boveda/frase", {"sal": _b64(16), "iteraciones": 600000, "clave_envuelta": _b64(60)}).status_code == 403
    assert _json(k, "/boveda/entradas", {"titulo": "De otra sede", "cifrado": _b64(80), "sede_id": str(i["sur"])}).status_code == 200
    with nueva_sesion(t.id) as db:  # una sede que no es suya no se le pone: queda sin sede
        assert db.execute(select(Credencial).where(Credencial.titulo == "De otra sede")).scalar_one().sede_id is None
    # Sin CSRF, nada.
    assert k.post("/boveda/entradas", json={"titulo": "x", "cifrado": _b64(80)}).status_code == 403
    # Vaciar: solo el administrador y escribiendo VACIAR.
    assert "Escribe VACIAR" in a.post("/boveda/vaciar", data={"csrf": a.csrf, "confirmar": "si"}, follow_redirects=True).text
    a.post("/boveda/vaciar", data={"csrf": a.csrf, "confirmar": "vaciar"})
    with nueva_sesion(t.id) as db:
        assert not db.execute(select(Credencial)).first() and not db.execute(select(Boveda)).first()
        assert db.get(Usuario, tec.id).acceso_boveda


def test_cambiar_frase_conserva_las_entradas(web, fabrica):
    t, _ = _org(fabrica)
    a = _entrar(web, fabrica.usuario(t, "admin", con_2fa=False), fabrica, host=HOST)
    _json(a, "/boveda/crear", {"sal": _b64(16), "iteraciones": 600000, "clave_envuelta": _b64(60)})
    _json(a, "/boveda/entradas", {"titulo": "Uno", "cifrado": _b64(80)})
    nueva = _b64(60)
    assert _json(a, "/boveda/frase", {"sal": _b64(16), "iteraciones": 700000, "clave_envuelta": nueva}).json() == {"ok": True}
    d = a.get("/boveda/datos").json()
    assert d["clave_envuelta"] == nueva and d["iteraciones"] == 700000 and len(d["entradas"]) == 1
