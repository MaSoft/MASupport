"""0.15.1: MASupport no muestra ni guarda cantidades económicas (precios, tarifas ni importes); solo tiempos."""

import io

from openpyxl import load_workbook
from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import Asistencia, Empresa, EmpresaExterna
from tests.test_pantallas import _ok, demo, entrar  # noqa: F401


def test_sin_cantidades_economicas(web, demo):  # noqa: F811
    with nueva_sesion(demo) as db:
        empresa = db.execute(select(Empresa.id)).scalars().first()
        externa = db.execute(select(EmpresaExterna.id)).scalars().first()
        asistencia = db.execute(select(Asistencia.numero)).scalars().first()
    admin = entrar(web, "admin@demo.es")
    for url in ["/empresas/nueva", f"/empresas/{empresa}", "/externas", f"/externas/{externa}", "/estadisticas",
                f"/asistencias/{asistencia}"]:
        texto = _ok(admin, url).text
        assert "€" not in texto and "Precio" not in texto and "Importe" not in texto and "tarifa" not in texto.lower(), url
    for que in ("tiempo", "asistencias"):
        r = admin.get(f"/estadisticas/exportar?que={que}")
        assert r.status_code == 200
        cab = [c.value for c in next(load_workbook(io.BytesIO(r.content)).active.iter_rows(max_row=1))]
        assert not any("€" in str(c) or "Importe" in str(c) or "Precio" in str(c) or "Coste" in str(c) for c in cab), cab
