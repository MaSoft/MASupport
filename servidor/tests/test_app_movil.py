"""Descarga de la app móvil desde el perfil: botón (con sesión), QR con enlace firmado de 30 minutos y pasos."""

import pytest

from app.servicios import apk
from tests.test_it import _entrar
from tests.test_pantallas import _ok


@pytest.fixture
def apk_falsa(tmp_path, monkeypatch):
    archivo = tmp_path / "MASupport.apk"
    archivo.write_bytes(b"PK\x03\x04 apk de prueba")
    (tmp_path / "version.txt").write_text("0.3.1", encoding="utf-8")
    monkeypatch.setattr(apk, "CARPETA", tmp_path)
    monkeypatch.setattr(apk, "ARCHIVO", archivo)
    apk._huella.clear()
    return archivo


def test_sin_apk_en_el_servidor(web, fabrica, tmp_path, monkeypatch):
    monkeypatch.setattr(apk, "ARCHIVO", tmp_path / "no.apk")
    t = fabrica.empresa()
    tec = fabrica.usuario(t, "tecnico")
    c = _entrar(web, tec, fabrica)
    assert "aún no está disponible" in _ok(c, "/perfil").text
    assert c.get("/perfil/app.apk").status_code == 404


def test_descargar_e_instalar(web, fabrica, apk_falsa):
    t = fabrica.empresa()
    tec = fabrica.usuario(t, "tecnico")
    adm = fabrica.usuario(t, "administracion")
    otra = fabrica.empresa("Soporte Dos", "dos.test")
    c = _entrar(web, tec, fabrica)
    r = _ok(c, "/perfil")
    assert "Instalar la app en el móvil" in r.text and "0.3.1" in r.text and "Instalar aplicaciones desconocidas" in r.text
    assert "data:image/png;base64" in r.text  # QR
    r = c.get("/perfil/app.apk")
    assert r.status_code == 200 and r.content == apk_falsa.read_bytes()
    assert r.headers["content-type"] == apk.MIME and "MASupport-0.3.1.apk" in r.headers["content-disposition"]
    # QR: enlace firmado, sin sesión, solo en su empresa de soporte
    codigo = apk.enlace(tec.id, t.id)
    assert web().get(f"/app/descargar/{codigo}").status_code == 200
    assert web("dos.test").get(f"/app/descargar/{codigo}").status_code == 404
    assert web().get("/app/descargar/inventado").status_code == 404
    assert otra
    # Administración (pedidos) no usa la app
    a = _entrar(web, adm, fabrica)
    assert "Instalar la app" not in _ok(a, "/perfil").text and a.get("/perfil/app.apk").status_code == 404
