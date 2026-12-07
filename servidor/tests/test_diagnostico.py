"""Datos del equipo desde el portal: inventario, nombre escrito, diagnóstico descargable (código de un solo uso) y datos
del navegador como nota interna del ticket."""

import json
import re

from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import Contacto, DiagnosticoEquipo, Equipo, Mensaje, Ticket, TicketEquipo, Usuario
from tests.test_pantallas import HOST, _ok, demo, entrar  # noqa: F401


def test_diagnostico_del_equipo_en_la_solicitud(web, demo):  # noqa: F811
    with nueva_sesion(demo) as db:
        u = db.execute(select(Usuario).where(Usuario.rol == "cliente")).scalar_one()
        co = db.get(Contacto, u.contacto_id)
        db.add(Equipo(tenant_id=demo, empresa_id=co.empresa_id, tipo="portatil", marca="Lenovo", modelo="ThinkPad T14",
                      numero_serie="PF3ABC12", nombre="PORTATIL-MARIA", contacto_id=co.id))
        db.commit()
        email = u.email
    c = entrar(web, email)
    r = _ok(c, "/portal/nuevo")
    assert "¿En qué equipo ocurre?" in r.text and 'name="nombre_equipo"' in r.text and 'id="datos-navegador"' in r.text
    assert "PORTATIL-MARIA" not in r.text  # no se ofrece una lista de equipos: el cliente no sabría elegir
    # El técnico no usa estas rutas.
    assert entrar(web, "ana@demo.es").post("/portal/diagnostico", headers={"x-csrf": "x"}).status_code in (403, 404)
    r = c.post("/portal/diagnostico", headers={"x-csrf": c.csrf, "hx-request": "true"})
    assert r.status_code == 200 and "Descargar el diagnóstico" in r.text
    did = re.search(r"/portal/diagnostico/([0-9a-f-]{36})/archivo", r.text).group(1)
    bat = c.get(f"/portal/diagnostico/{did}/archivo")
    assert bat.status_code == 200 and "attachment" in bat.headers["content-disposition"]
    contenido = bat.content.decode("utf-8")
    assert contenido.startswith("@echo off\r\n") and "#--POWERSHELL--" in contenido and "Read-Host" in contenido
    token = re.search(r"/diagnostico/([A-Za-z0-9_-]{30,})'", contenido).group(1)
    # Otra descarga cambia el código: el anterior ya no vale.
    contenido2 = c.get(f"/portal/diagnostico/{did}/archivo").content.decode("utf-8")
    token2 = re.search(r"/diagnostico/([A-Za-z0-9_-]{30,})'", contenido2).group(1)
    publico = web(HOST)
    datos = {"equipo": "PC-PRUEBA", "usuario": "maria", "sistema": "Microsoft Windows 11 Pro", "fabricante": "LENOVO", "modelo": "T14",
             "numero_serie": "pf3abc12", "memoria_gb": 16, "memoria_libre_gb": 3.2, "carga_cpu": 87,
             "discos": [{"unidad": "C:", "total_gb": 475.8, "libre_gb": 12.1}], "antivirus": ["Windows Defender"],
             "errores_recientes": [{"fecha": "16/10/2026 09:12", "origen": "disk", "id": 7, "texto": "Bloque defectuoso"}],
             "malicioso": "<script>no se guarda</script>"}
    assert publico.post(f"/diagnostico/{token}", json=datos).status_code == 404
    assert publico.post(f"/diagnostico/{token2}", content=b"x" * 70000, headers={"content-type": "application/json"}).status_code == 413
    assert publico.post(f"/diagnostico/{token2}", json={"sin_equipo": 1}).status_code == 422
    assert publico.post(f"/diagnostico/{token2}", json=datos).status_code == 200
    assert publico.post(f"/diagnostico/{token2}", json=datos).status_code == 404  # un solo uso
    r = _ok(c, f"/portal/diagnostico/{did}")
    assert "Datos de tu equipo recibidos" in r.text and "PC-PRUEBA" in r.text and f'value="{did}"' in r.text
    with nueva_sesion(demo) as db:
        d = db.get(DiagnosticoEquipo, __import__("uuid").UUID(did))
        assert "malicioso" not in d.datos and d.datos["equipo"] == "PC-PRUEBA"
    nav = json.dumps({"navegador": "Mozilla/5.0 (Windows NT 10.0) Edg/130", "pantalla": "1920x1080", "idioma": "es-ES"})
    r = c.post("/portal/nuevo", data={"csrf": c.csrf, "asunto": "El portátil va muy lento", "descripcion": "Desde ayer tarda mucho en abrir todo",
                                      "impacto": "me_limita", "nombre_equipo": "el portátil de recepción", "diagnostico_id": did, "navegador": nav})
    assert r.status_code == 303
    with nueva_sesion(demo) as db:
        t = db.execute(select(Ticket).where(Ticket.asunto == "El portátil va muy lento")).scalar_one()
        nota = db.execute(select(Mensaje).where(Mensaje.ticket_id == t.id, Mensaje.tipo == "interno")).scalar_one()
        assert "PC-PRUEBA" in nota.cuerpo and "Disco C:: libre 12.1 de 475.8 GB" in nota.cuerpo and "Bloque defectuoso" in nota.cuerpo
        assert "el portátil de recepción" in nota.cuerpo and "Navegador: Mozilla" in nota.cuerpo and "PORTATIL-MARIA" in nota.cuerpo
        # El número de serie coincide con el inventario: el equipo queda vinculado al ticket.
        assert db.execute(select(TicketEquipo).where(TicketEquipo.ticket_id == t.id)).scalars().first() is not None
        assert db.get(DiagnosticoEquipo, d.id).ticket_id == t.id
    # La nota interna no la ve el cliente.
    assert "PC-PRUEBA" not in c.get(f"/portal/tickets/{t.numero}").text


def test_nombre_escrito_que_coincide_con_el_inventario(web, demo):  # noqa: F811
    with nueva_sesion(demo) as db:
        u = db.execute(select(Usuario).where(Usuario.rol == "cliente")).scalar_one()
        co = db.get(Contacto, u.contacto_id)
        db.add(Equipo(tenant_id=demo, empresa_id=co.empresa_id, tipo="sobremesa", marca="HP", modelo="ProDesk", nombre="PC-RECEPCION"))
        db.commit()
        email = u.email
    c = entrar(web, email)
    r = c.post("/portal/nuevo", data={"csrf": c.csrf, "asunto": "No arranca el programa", "descripcion": "Sale un error al abrir",
                                      "impacto": "puedo_trabajar", "nombre_equipo": "pc-recepcion"})
    assert r.status_code == 303
    with nueva_sesion(demo) as db:
        t = db.execute(select(Ticket).where(Ticket.asunto == "No arranca el programa")).scalar_one()
        assert db.execute(select(TicketEquipo).where(TicketEquipo.ticket_id == t.id)).scalars().first() is not None
