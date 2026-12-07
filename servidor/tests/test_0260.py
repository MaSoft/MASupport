"""0.26.0: demo de IT interno en condiciones (organización completa, cuentas de todos los tipos, accesos de cada equipo en la
bóveda) y las contraseñas de cada equipo a la vista desde su ficha y desde la del empleado."""

import base64
import json
import re
import sys

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from sqlalchemy import func, select

from app.bd import fijar_tenant, nueva_sesion
from app.modelos import Boveda, Contacto, Credencial, Cuenta, Empresa, Equipo, Licencia, Sede, Usuario
from scripts import reiniciar_demo as rd
from tests.test_it import _entrar


def _abrir(cifrado: str, clave: bytes) -> bytes:
    crudo = base64.b64decode(cifrado)
    return AESGCM(clave).decrypt(crudo[:12], crudo[12:], None)


def test_demo_it_completa_y_accesos_de_cada_equipo(web, fabrica, monkeypatch, capsys):
    t = fabrica.empresa(nombre="Hoteles Pruebas", host="hoteles.test", tipo="it_interno")
    admin = fabrica.usuario(t, "admin", email="admin@masoft.es")
    monkeypatch.setattr(sys, "argv", ["reiniciar_demo", "hoteles.test"])
    monkeypatch.setattr("builtins.input", lambda _texto="": "Hoteles Pruebas")
    rd.main()
    salida = capsys.readouterr().out
    frase = re.search(r"frase «([^»]+)»", salida).group(1)

    with nueva_sesion(t.id) as db:
        fijar_tenant(db, t.id)
        n = lambda modelo, *c: db.execute(select(func.count()).select_from(modelo).where(modelo.tenant_id == t.id, *c)).scalar()  # noqa: E731
        assert n(Sede) == 3 and n(Empresa) >= 15
        empleados = n(Contacto, Contacto.activo.is_(True))
        assert empleados >= 40
        # Cuentas de todos los tipos y Microsoft 365 solo para parte de la plantilla (no «Microsoft para todo»).
        tipos = {x for (x,) in db.execute(select(Cuenta.tipo).where(Cuenta.tenant_id == t.id))}
        assert {"dominio", "microsoft365", "correo", "aplicacion", "vpn", "wifi"} <= tipos
        con_m365 = n(Cuenta, Cuenta.tipo == "microsoft365", Cuenta.contacto_id.is_not(None))
        assert con_m365 < empleados
        # Cada ordenador tiene su administrador local en la bóveda, y la infraestructura su panel.
        pcs = db.execute(select(Equipo).where(Equipo.tenant_id == t.id, Equipo.tipo.in_(("portatil", "sobremesa")),
                                              Equipo.estado != "retirado").order_by(Equipo.etiqueta)).scalars().all()
        con_acceso = {x for (x,) in db.execute(select(Credencial.equipo_id).where(Credencial.tenant_id == t.id))}
        assert len(pcs) >= 30 and all(e.id in con_acceso for e in pcs)
        fw = db.execute(select(Equipo).where(Equipo.tenant_id == t.id, Equipo.modelo == "FortiGate 60F")).scalars().all()
        assert len(fw) == 3 and all(e.id in con_acceso for e in fw)
        assert n(Credencial, Credencial.cuenta_id.is_not(None)) == n(Cuenta)
        assert n(Licencia) >= 8
        # La bóveda se abre con la frase que enseña la carga (cifrado igual que el navegador).
        b = db.execute(select(Boveda).where(Boveda.tenant_id == t.id)).scalar_one()
        kek = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=base64.b64decode(b.sal), iterations=b.iteraciones).derive(frase.encode())
        clave = _abrir(b.clave_envuelta, kek)
        pc = pcs[0]
        cred = db.execute(select(Credencial).where(Credencial.equipo_id == pc.id).order_by(Credencial.titulo)).scalars().first()
        datos = json.loads(_abrir(cred.cifrado, clave))
        assert datos["u"] == ".\\adminlocal" and len(datos["p"]) >= 12
        dueno = db.get(Contacto, pc.contacto_id)
        pc_id, cred_id, cred_titulo, dueno_id = pc.id, cred.id, cred.titulo, dueno.id
        tecnica = db.execute(select(Usuario).where(Usuario.tenant_id == t.id, Usuario.nombre == "Ana Rodríguez")).scalar_one()
        tecnica.acceso_boveda = False
        db.commit()

    c = _entrar(web, admin, fabrica, host="hoteles.test")
    r = c.get(f"/equipos/{pc_id}")
    assert r.status_code == 200 and 'id="accesos"' in r.text and cred_titulo in r.text
    assert f"/boveda?entrada={cred_id}" in r.text
    r = c.get(f"/contactos/{dueno_id}")
    assert f"/boveda?equipo={pc_id}" in r.text
    assert 'data-entrada="' + str(cred_id) + '"' in c.get(f"/boveda?entrada={cred_id}").text
