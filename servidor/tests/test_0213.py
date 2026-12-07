"""0.21.3 (20/10/2026): recuadro del técnico en el parte, jornada en curso en el PDF del mes y clave de las copias."""

import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.bd import nueva_sesion
from app.modelos import Empresa, EmpresaExterna, Tenant, Usuario
from app.servicios import asistencias as asvc
from app.servicios import fichajes, informes_pdf
from app.servicios import tickets as svc
from tests.test_flujos import _png_firma

RAIZ = Path(__file__).resolve().parents[2]


def _cajas(monkeypatch) -> list:
    vistas = []
    original = informes_pdf.firmas

    def espia(cajas, est):
        vistas.append(cajas)
        return original(cajas, est)
    monkeypatch.setattr(informes_pdf, "firmas", espia)
    return vistas


def _parte(fabrica, registra_responsable: bool, monkeypatch):
    t = fabrica.empresa()
    coord = fabrica.usuario(t, "coordinador")
    with nueva_sesion(t.id) as db:
        ten = db.get(Tenant, t.id)
        ext = EmpresaExterna(tenant_id=t.id, nombre="Ext")
        e = Empresa(tenant_id=t.id, nombre="Cli")
        db.add_all([ext, e])
        db.flush()
        tec = Usuario(tenant_id=t.id, email="ext@e.es", nombre="Pedro Externo", rol="externo_tecnico", externa_id=ext.id)
        jefe = Usuario(tenant_id=t.id, email="jefe@e.es", nombre="Rosa Responsable", rol="externo_responsable", externa_id=ext.id)
        db.add_all([tec, jefe])
        tk = svc.crear_ticket(db, ten, asunto="Visita", cuerpo="Revisar", origen="manual", empresa=e)
        db.flush()
        a = asvc.crear(db, ten, tk, db.get(Usuario, coord.id), externa=ext, ejecutor=tec, modalidad="presencial",
                       fecha=datetime.now(timezone.utc), duracion=60, direccion="C/ Mayor 1", persona="Pepe", telefono="", instrucciones="")
        a.estado, a.llegada_en, a.salida_en, a.minutos = "en_curso", datetime.now(timezone.utc) - timedelta(minutes=40), datetime.now(timezone.utc), 40
        a.trabajo_realizado = "Cambio de fuente"
        vistas = _cajas(monkeypatch)
        asvc.pdf_parte(db, ten, a, tk)
        assert vistas[-1][1][4] == "", "sin parte registrado el recuadro del técnico queda en blanco"
        a.parte_por_id = (jefe if registra_responsable else tec).id
        asvc.firmar(db, ten, a, tk, asvc.leer_firma(_png_firma()), "Pepe Cliente")
        assert asvc.pdf_parte(db, ten, a, tk)[:4] == b"%PDF"
        return vistas[-1]


def test_parte_registrado_por_el_tecnico(fabrica, monkeypatch):
    cliente, tecnico = _parte(fabrica, False, monkeypatch)
    assert cliente[1] and cliente[2] == "Pepe Cliente"
    assert tecnico[1] is None and tecnico[2].startswith("Pedro Externo (Ext)")
    assert tecnico[4] == "Parte registrado por el técnico con su usuario de MASupport"


def test_parte_registrado_por_el_responsable_de_la_externa(fabrica, monkeypatch):
    _cliente, tecnico = _parte(fabrica, True, monkeypatch)
    assert tecnico[4] == "Parte registrado por Rosa Responsable con su usuario de MASupport"


def test_jornada_de_hoy_en_curso_en_el_pdf(fabrica, monkeypatch):
    t = fabrica.empresa()
    u = fabrica.usuario(t, "tecnico")
    filas = []
    original = informes_pdf.tabla

    def espia(cab, fs, *a, **k):
        filas.extend(fs)
        return original(cab, fs, *a, **k)
    monkeypatch.setattr(informes_pdf, "tabla", espia)
    with nueva_sesion(t.id) as db:
        ten = db.get(Tenant, t.id)
        p = db.get(Usuario, u.id)
        fichajes._insertar(db, ten, p, "entrada", datetime.now(timezone.utc) - timedelta(hours=2), "web")
        db.flush()
        hoy = fichajes.date_local(ten)
        assert fichajes.pdf_mes(db, ten, p, hoy.year, hoy.month)[:4] == b"%PDF"
    assert any("Jornada en curso" in f[-1] for f in filas)


def test_clave_de_las_copias():
    script = RAIZ / "herramientas" / "clave_copias.py"
    r = subprocess.run([sys.executable, str(script), "--comprobar"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    sys.path.insert(0, str(script.parent))
    try:
        import clave_copias
        privada, publica = clave_copias.nuevo_par()
    finally:
        sys.path.remove(str(script.parent))
    assert re.fullmatch(r"age1[02-9ac-hj-np-z]{58}", publica)
    assert re.fullmatch(r"AGE-SECRET-KEY-1[02-9AC-HJ-NP-Z]{58}", privada)
    # El mismo patrón que valida el servidor.
    sh = (RAIZ / "despliegue" / "poner_clave_copias.sh").read_text(encoding="utf-8")
    assert "^age1[02-9ac-hj-np-z]{58}$" in sh
