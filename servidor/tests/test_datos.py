"""Exportar e importar: exportación (Excel, CSV, JSON; sin suprimidos; fórmulas escapadas), importación de archivos de
otros programas con reconocimiento de columnas, sin duplicar al repetir y sin enviar nada, y conexión directa con
Freshdesk y Zendesk (simuladas: nunca se llama al servicio real)."""

import io
import json
import re
import zipfile
from datetime import datetime, timezone

import httpx
import pytest
from openpyxl import load_workbook
from sqlalchemy import func, select

from app.bd import nueva_sesion
from app.modelos import (
    ArticuloConocimiento, Contacto, CorreoSaliente, Empresa, Importacion, Mensaje, Notificacion, Tenant, Ticket, Usuario,
)
from app.servicios import conectores
from app.servicios import importacion as imp_svc
from app.servicios import tickets as svc
from tests.test_it import _entrar


def _empresa_con_datos(fabrica, nombre="Soporte Uno", host="uno.test"):
    t = fabrica.empresa(nombre, host)
    admin = fabrica.usuario(t, "admin", email=f"admin@{host}")
    tec = fabrica.usuario(t, "tecnico", email=f"tecnica@{host}", nombre="Técnica")
    with nueva_sesion(t.id) as db:
        ten = db.get(Tenant, t.id)
        e = Empresa(tenant_id=t.id, nombre="Ferretería Uno", nif="B12345678", dominios_correo="ferreuno.es")
        db.add(e)
        db.flush()
        ana = Contacto(tenant_id=t.id, empresa_id=e.id, nombre="Ana", email="ana@ferreuno.es", nivel="directivo")
        borrado = Contacto(tenant_id=t.id, empresa_id=e.id, nombre="Suprimido", email="fuera@ferreuno.es",
                           bloqueado_en=datetime.now(timezone.utc))
        db.add_all([ana, borrado])
        db.flush()
        tk = svc.crear_ticket(db, ten, asunto="=HYPERLINK(\"http://x\")", cuerpo="No imprime", origen="portal", contacto=ana,
                              asignado=db.get(Usuario, tec.id), avisar_cliente=False)
        svc.responder(db, ten, tk, "Lo miramos", usuario=db.get(Usuario, tec.id), avisar=False)
        svc.responder(db, ten, tk, "Nota solo nuestra", usuario=db.get(Usuario, tec.id), interno=True, avisar=False)
        db.add(ArticuloConocimiento(tenant_id=t.id, titulo="La impresora no imprime", solucion="Reiniciar la cola", estado="publicado"))
        db.commit()
    return t, admin


def _exportar(c, **datos):
    return c.post("/admin/datos/exportar", data={"csrf": c.csrf, **datos})


def test_exportar_formatos(web, fabrica):
    t, admin = _empresa_con_datos(fabrica)
    c = _entrar(web, admin, fabrica)
    r = _exportar(c, todo="1", formato="xlsx", internas="1")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Empresas", "Contactos", "Base de conocimiento", "Tickets", "Mensajes de los tickets"]
    contactos = [f[1] for f in wb["Contactos"].iter_rows(min_row=2, values_only=True)]
    assert contactos == ["Ana"]  # el suprimido no sale
    asunto = list(wb["Tickets"].iter_rows(min_row=2, values_only=True))[0][2]
    assert asunto.startswith("'=")  # fórmula escapada
    assert any(f[6] == "Nota solo nuestra" for f in wb["Mensajes de los tickets"].iter_rows(min_row=2, values_only=True))
    # Solo empresas y contactos, en CSV y sin notas internas en los tickets
    r = _exportar(c, tipo=["tickets"], formato="csv")
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert sorted(z.namelist()) == ["mensajes.csv", "tickets.csv"]
    assert "Nota solo nuestra" not in z.read("mensajes.csv").decode("utf-8-sig")
    assert z.read("tickets.csv").decode("utf-8-sig").splitlines()[0].startswith("Referencia;Número;Asunto")
    r = _exportar(c, tipo=["empresas", "conocimiento"], formato="json")
    doc = json.loads(r.content)
    assert doc["formato"] == "masupport" and set(doc) >= {"empresas", "conocimiento"} and "tickets" not in doc
    assert _exportar(c, formato="json").status_code == 303  # sin elegir nada
    with nueva_sesion(t.id) as db:
        from app.modelos import Auditoria
        assert db.execute(select(func.count()).select_from(Auditoria).where(Auditoria.accion == "datos_exportados")).scalar() == 3
    # Solo el administrador
    coord = fabrica.usuario(t, "coordinador")
    assert _entrar(web, coord, fabrica).get("/admin/datos").status_code == 403


def _subir(c, nombre, contenido, programa=""):
    r = c.post("/admin/datos/importar", data={"csrf": c.csrf, "programa": programa}, files={"archivo": (nombre, contenido)})
    assert r.status_code == 303, r.text[:300]
    iid = r.headers["location"].rsplit("/", 1)[-1]
    return iid, c.get(f"/admin/datos/importaciones/{iid}")


def _confirmar(c, iid, html, cambios=None):
    """Envía la revisión tal cual la propone la pantalla (con los cambios indicados)."""
    datos = {"csrf": c.csrf}
    for nombre, valor in re.findall(r'<select id="[^"]+" name="([^"]+)">.*?<option value="([^"]*)" selected', html, re.S):
        datos[nombre] = valor
    datos.update(cambios or {})
    return c.post(f"/admin/datos/importaciones/{iid}/confirmar", data=datos)


def _cuentas(tid, iid):
    with nueva_sesion(tid) as db:
        imp = db.get(Importacion, __import__("uuid").UUID(iid))
        return imp.estado, imp.progreso.get("cuentas", {}), imp.archivo


def test_copia_de_masupport_a_otra_empresa_sin_duplicar(web, fabrica):
    t, admin = _empresa_con_datos(fabrica)
    copia = _exportar(_entrar(web, admin, fabrica), todo="1", formato="json", internas="1").content
    t2 = fabrica.empresa("Soporte Dos", "dos.test")
    admin2 = fabrica.usuario(t2, "admin", email="admin@dos.test")
    fabrica.usuario(t2, "tecnico", email="tecnica@uno.test", nombre="Técnica")  # la misma persona en la otra empresa
    c = _entrar(web, admin2, fabrica, "dos.test")
    iid, r = _subir(c, "copia.json", copia)
    assert "MASupport" in r.text and r.text.count('<option value="" selected') == 0
    assert _confirmar(c, iid, r.text).status_code == 303
    estado, cuentas, archivo = _cuentas(t2.id, iid)
    assert estado == "terminada" and archivo == ""  # el archivo subido se borra al terminar
    assert cuentas["tickets"]["nuevos"] == 1 and cuentas["contactos"]["nuevos"] == 1 and cuentas["conocimiento"]["nuevos"] == 1
    with nueva_sesion(t2.id) as db:
        tk = db.execute(select(Ticket)).scalar_one()
        assert tk.asunto.startswith("=HYPERLINK")  # el escape del archivo se deshace al leerlo
        assert db.get(Usuario, tk.asignado_id).email == "tecnica@uno.test"
        tipos = sorted(m.tipo for m in db.execute(select(Mensaje).where(Mensaje.ticket_id == tk.id)).scalars())
        assert tipos.count("interno") == 1 and tipos.count("publico") == 2
        assert db.execute(select(Contacto)).scalar_one().nivel == "directivo"
        assert db.execute(select(func.count()).select_from(CorreoSaliente)).scalar() == 0
        assert db.execute(select(func.count()).select_from(Notificacion)).scalar() == 0
    # Repetirla no duplica nada
    iid, r = _subir(c, "copia.json", copia)
    _confirmar(c, iid, r.text)
    _, cuentas, _ = _cuentas(t2.id, iid)
    assert all(v.get("nuevos", 0) == 0 for v in cuentas.values()), cuentas
    with nueva_sesion(t2.id) as db:
        assert db.execute(select(func.count()).select_from(Ticket)).scalar() == 1


CSV_FRESHDESK = (
    "Ticket ID,Subject,Description,Status,Priority,Source,Type,Agent,Group,Created time,Resolved time,Closed time,"
    "Last update time,Tags,Full name,Email,Company Name\r\n"
    "101,No arranca el PC,<p>Pantalla negra</p>,Closed,High,Email,Incident,Técnica,Sistemas,2024-03-05 10:22:11,"
    "2024-03-05 12:00:00,2024-03-06 09:00:00,2024-03-06 09:00:00,\"hardware,pc\",Luis Pérez,luis@cliente.es,Cliente Uno\r\n"
    "102,Alta de usuario,Necesitamos cuenta,Open,Low,Portal,Service Request,Desconocido,,05/03/2024 11:00,,,,,"
    "Marta Gil,marta@cliente.es,Cliente Uno\r\n"
)


def test_importar_csv_de_freshdesk(web, fabrica):
    t = fabrica.empresa()
    admin = fabrica.usuario(t, "admin")
    fabrica.usuario(t, "tecnico", email="tecnica@sop.es", nombre="Técnica")
    c = _entrar(web, admin, fabrica)
    iid, r = _subir(c, "tickets.csv", CSV_FRESHDESK.encode("cp1252"))
    assert "Freshdesk" in r.text
    _confirmar(c, iid, r.text)
    estado, cuentas, _ = _cuentas(t.id, iid)
    assert estado == "terminada" and cuentas["tickets"]["nuevos"] == 2
    with nueva_sesion(t.id) as db:
        a, b = db.execute(select(Ticket).order_by(Ticket.numero)).scalars().all()
        assert (a.estado, a.prioridad, a.origen, a.ref_externa) == ("cerrado", "alta", "correo", "freshdesk:101")
        assert a.cerrado_en and a.cerrado_en.year == 2024 and a.creado.day == 5
        assert db.get(Usuario, a.asignado_id).nombre == "Técnica" and "importado-freshdesk" in a.etiquetas
        assert (b.estado, b.prioridad, b.tipo, b.asignado_id) == ("abierto", "baja", "peticion", None)
        assert b.vence_resolucion > datetime.now(timezone.utc)  # plazos desde la importación, no vencidos
        assert db.execute(select(Mensaje.cuerpo).where(Mensaje.ticket_id == a.id, Mensaje.tipo == "publico")).scalar() == "Pantalla negra"
        nota = db.execute(select(Mensaje.cuerpo).where(Mensaje.ticket_id == b.id, Mensaje.tipo == "sistema")).scalar()
        assert "Freshdesk (n.º 102)" in nota and "técnico en el origen: Desconocido" in nota
        assert db.execute(select(func.count()).select_from(Empresa)).scalar() == 1
        assert {x.email for x in db.execute(select(Contacto)).scalars()} == {"luis@cliente.es", "marta@cliente.es"}
        assert db.execute(select(func.count()).select_from(CorreoSaliente)).scalar() == 0


def test_importar_excel_generico_con_asignacion_a_mano_y_en_segundo_plano(web, fabrica, monkeypatch):
    from openpyxl import Workbook
    t = fabrica.empresa()
    admin = fabrica.usuario(t, "admin")
    wb = Workbook()
    ws = wb.active
    ws.title = "Hoja1"
    ws.append(["Cliente", "Persona", "Mail", "Teléfono fijo"])
    ws.append(["Hotel Sol", "Pedro", "pedro@hotelsol.es", "922000000"])
    ws.append(["Hotel Sol", "Rosa", "ROSA@hotelsol.es", ""])
    buf = io.BytesIO()
    wb.save(buf)
    monkeypatch.setattr(imp_svc, "INMEDIATA", 1)
    c = _entrar(web, admin, fabrica)
    iid, r = _subir(c, "clientes.xlsx", buf.getvalue())
    # «Persona» no se reconoce sola: se asigna a mano.
    r = _confirmar(c, iid, r.text, {"tipo_0": "contactos", "col_0_0": "empresa", "col_0_1": "nombre", "col_0_2": "email", "col_0_3": "telefono"})
    assert r.status_code == 303
    assert _cuentas(t.id, iid)[0] == "pendiente"  # más filas que el límite inmediato: lo hace el proceso de trabajos
    assert "every 5s" in c.get(f"/admin/datos/importaciones/{iid}?parcial=1").text
    with nueva_sesion(t.id) as db:
        imp_svc.procesar_pendientes(db, db.get(Tenant, t.id))
    estado, cuentas, _ = _cuentas(t.id, iid)
    assert estado == "terminada" and cuentas["contactos"]["nuevos"] == 2 and cuentas["empresas"]["nuevos"] == 1
    with nueva_sesion(t.id) as db:
        assert {x.email for x in db.execute(select(Contacto)).scalars()} == {"pedro@hotelsol.es", "rosa@hotelsol.es"}


def test_archivos_no_validos(web, fabrica):
    t = fabrica.empresa()
    admin = fabrica.usuario(t, "admin")
    c = _entrar(web, admin, fabrica)
    for nombre, contenido in (("virus.exe", b"MZ"), ("roto.zip", b"no es zip"), ("roto.xlsx", b"no es excel"), ("vacio.csv", b"")):
        r = c.post("/admin/datos/importar", data={"csrf": c.csrf}, files={"archivo": (nombre, contenido)})
        assert r.status_code == 303 and r.headers["location"] == "/admin/datos", nombre
    # ZIP bomba: mucho más grande al descomprimir
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("a.csv", "a" * (imp_svc.MAX_DESCOMPRIMIDO + 10))
    with pytest.raises(imp_svc.ErrorImportacion, match="demasiado grande"):
        imp_svc.leer("bomba.zip", buf.getvalue())


def test_dominios_permitidos():
    assert conectores.dominio("freshdesk", "acme") == "acme.freshdesk.com"
    assert conectores.dominio("zendesk", "https://acme.zendesk.com/agent/") == "acme.zendesk.com"
    for malo in ("169.254.169.254", "acme.freshdesk.com.evil.com", "127.0.0.1:8080", "acme.zendesk.com", "a_b.freshdesk.com"):
        with pytest.raises(conectores.ErrorConexion):
            conectores.dominio("freshdesk", malo)


# ---- Conexión directa simulada ----------------------------------------------------------------------------------

def _transporte(rutas: dict, vistas: list):
    def manejar(req: httpx.Request):
        vistas.append(str(req.url))
        clave = req.url.path
        valor = rutas.get(clave)
        if callable(valor):
            valor = valor(req)
        if valor is None:
            return httpx.Response(404, json={})
        return httpx.Response(200, json=valor)
    return httpx.MockTransport(manejar)


def _fd_rutas():
    t1 = {"id": 7, "subject": "VPN caída", "description_text": "No conecta la VPN", "status": 5, "priority": 4, "source": 3,
          "type": "Incident", "requester_id": 50, "responder_id": 900, "group_id": 3, "company_id": 20, "tags": ["red"],
          "created_at": "2023-01-10T08:00:00Z", "updated_at": "2023-01-11T08:00:00Z",
          "stats": {"resolved_at": "2023-01-10T12:00:00Z", "closed_at": "2023-01-11T08:00:00Z"}}
    t2 = {"id": 8, "subject": "Consulta licencias", "description_text": "¿Cuántas quedan?", "status": 2, "priority": 1, "source": 2,
          "requester_id": 51, "requester": {"id": 51, "name": "Nuevo", "email": "nuevo@cliente.es"}, "tags": [],
          "created_at": "2023-02-01T08:00:00Z", "updated_at": "2023-02-01T08:00:00Z", "stats": {}}
    return {
        "/api/v2/tickets": lambda req: [] if req.url.params.get("per_page") == "1" else [t1, t2],
        "/api/v2/agents": [{"id": 900, "contact": {"name": "Técnica", "email": "tecnica@sop.es"}}],
        "/api/v2/groups": [{"id": 3, "name": "Sistemas"}],
        "/api/v2/companies": [{"id": 20, "name": "Cliente Uno", "domains": ["cliente.es"], "description": "VIP"}],
        "/api/v2/contacts": [{"id": 50, "name": "Luis", "email": "luis@cliente.es", "company_id": 20, "job_title": "Gerente"}],
        "/api/v2/solutions/categories": [{"id": 1, "name": "Redes"}],
        "/api/v2/solutions/categories/1/folders": [{"id": 11, "name": "VPN"}],
        "/api/v2/solutions/folders/11/articles": [{"id": 300, "title": "Reconectar la VPN", "description_text": "Cerrar y abrir el cliente", "status": 2, "tags": ["vpn"]}],
        "/api/v2/tickets/7/conversations": [
            {"body_text": "Reiniciamos el router", "private": False, "incoming": False, "user_id": 900, "created_at": "2023-01-10T09:00:00Z"},
            {"body_text": "Era el firmware", "private": True, "user_id": 900, "created_at": "2023-01-10T10:00:00Z"},
            {"body_text": "Ya va, gracias", "incoming": True, "user_id": 50, "from_email": "luis@cliente.es", "created_at": "2023-01-10T11:00:00Z"}],
        "/api/v2/tickets/8/conversations": [],
    }


def test_conexion_freshdesk(web, fabrica, monkeypatch):
    t = fabrica.empresa()
    admin = fabrica.usuario(t, "admin")
    fabrica.usuario(t, "tecnico", email="tecnica@sop.es", nombre="Técnica")
    with nueva_sesion(t.id) as db:
        from app.modelos import Grupo
        db.add(Grupo(tenant_id=t.id, nombre="Sistemas"))
        db.commit()
    vistas = []
    monkeypatch.setattr(conectores, "TRANSPORTE", _transporte(_fd_rutas(), vistas))
    c = _entrar(web, admin, fabrica)
    r = c.post("/admin/datos/conectar", data={"csrf": c.csrf, "via": "freshdesk", "dominio": "acme", "clave": "secreta",
                                              "que": ["empresas", "contactos", "conocimiento", "tickets"]})
    assert r.status_code == 303 and "/importaciones/" in r.headers["location"]
    iid = r.headers["location"].rsplit("/", 1)[-1]
    with nueva_sesion(t.id) as db:
        imp = db.execute(select(Importacion)).scalar_one()
        assert imp.estado == "pendiente" and "secreta" not in imp.credenciales  # cifrada
        imp_svc.procesar_pendientes(db, db.get(Tenant, t.id))
    estado, cuentas, _ = _cuentas(t.id, iid)
    assert estado == "terminada", cuentas
    assert all(u.startswith("https://acme.freshdesk.com/") for u in vistas)
    assert any("updated_since=2000-01-01" in u for u in vistas)  # si no, Freshdesk solo da los últimos 30 días
    with nueva_sesion(t.id) as db:
        assert db.get(Importacion, imp.id).credenciales == ""  # la clave se borra al terminar
        vpn = db.execute(select(Ticket).where(Ticket.ref_externa == "freshdesk:7")).scalar_one()
        assert (vpn.estado, vpn.prioridad, vpn.origen) == ("cerrado", "urgente", "telefono")
        assert db.get(Empresa, vpn.empresa_id).nombre == "Cliente Uno" and vpn.grupo_id is not None
        msgs = db.execute(select(Mensaje).where(Mensaje.ticket_id == vpn.id, Mensaje.tipo != "sistema").order_by(Mensaje.creado)).scalars().all()
        assert [(m.tipo, m.cuerpo) for m in msgs] == [("publico", "No conecta la VPN"), ("publico", "Reiniciamos el router"),
                                                       ("interno", "Era el firmware"), ("publico", "Ya va, gracias")]
        assert msgs[1].autor_usuario_id is not None and msgs[3].autor_contacto_id is not None
        assert vpn.primera_respuesta_en is not None
        art = db.execute(select(ArticuloConocimiento)).scalar_one()
        assert (art.categoria, art.estado, art.publico, art.origen) == ("VPN", "publicado", False, "importado")
        assert db.execute(select(Contacto).where(Contacto.email == "nuevo@cliente.es")).scalar_one().ref_externa == "freshdesk:51"
    # Otra vez: no duplica
    r = c.post("/admin/datos/conectar", data={"csrf": c.csrf, "via": "freshdesk", "dominio": "acme", "clave": "secreta", "que": ["tickets"]})
    with nueva_sesion(t.id) as db:
        imp_svc.procesar_pendientes(db, db.get(Tenant, t.id))
        assert db.execute(select(func.count()).select_from(Ticket)).scalar() == 2
    # Clave mala: no se crea la importación
    monkeypatch.setattr(conectores, "TRANSPORTE", httpx.MockTransport(lambda req: httpx.Response(401, json={})))
    r = c.post("/admin/datos/conectar", data={"csrf": c.csrf, "via": "freshdesk", "dominio": "acme", "clave": "mala", "que": ["tickets"]},
               follow_redirects=True)
    assert "no es válida" in r.text


def test_conexion_zendesk(fabrica, monkeypatch):
    t = fabrica.empresa()
    admin = fabrica.usuario(t, "admin")
    rutas = {
        "/api/v2/users/me.json": {"user": {"id": 1}},
        "/api/v2/groups.json": {"groups": [], "meta": {"has_more": False}},
        "/api/v2/organizations.json": {"organizations": [{"id": 70, "name": "Clínica Sur", "domain_names": ["clinicasur.es"]}],
                                       "meta": {"has_more": False}},
        "/api/v2/incremental/users/cursor.json": {"users": [
            {"id": 1, "name": "Agente", "email": "agente@sop.es", "role": "agent"},
            {"id": 2, "name": "Eva", "email": "eva@clinicasur.es", "role": "end-user", "organization_id": 70}],
            "after_cursor": "x", "end_of_stream": True},
        "/api/v2/incremental/tickets/cursor.json": {"tickets": [
            {"id": 900, "subject": "Impresora", "description": "Atasca papel", "status": "solved", "priority": "normal", "type": "problem",
             "requester_id": 2, "organization_id": 70, "assignee_id": 1, "via": {"channel": "web"}, "tags": ["imp"],
             "created_at": "2024-05-01T10:00:00Z", "updated_at": "2024-05-02T10:00:00Z"},
            {"id": 901, "status": "deleted", "subject": "Borrado"}], "after_cursor": "y", "end_of_stream": True},
        "/api/v2/tickets/900/comments.json": {"comments": [
            {"author_id": 2, "plain_body": "Atasca papel", "public": True, "created_at": "2024-05-01T10:00:00Z"},
            {"author_id": 1, "plain_body": "Cambiado el rodillo", "public": True, "created_at": "2024-05-01T12:00:00Z"},
            {"author_id": 1, "plain_body": "Pedir rodillos", "public": False, "created_at": "2024-05-01T12:05:00Z"}],
            "meta": {"has_more": False}},
    }
    vistas = []
    monkeypatch.setattr(conectores, "TRANSPORTE", _transporte(rutas, vistas))
    cred = conectores.credenciales("zendesk", "clinica", "tok", "admin@sop.es")
    conectores.probar("zendesk", cred)
    with nueva_sesion(t.id) as db:
        ten = db.get(Tenant, t.id)
        imp = conectores.preparar(db, ten, db.get(Usuario, admin.id), "zendesk", cred, ["empresas", "contactos", "conocimiento", "tickets"])
        db.commit()
        imp_svc.procesar(db, ten, imp)
        assert imp.estado == "terminada", imp.registro
        tk = db.execute(select(Ticket)).scalar_one()  # el borrado no se importa
        assert (tk.estado, tk.prioridad, tk.tipo, tk.origen) == ("resuelto", "media", "incidencia", "portal")
        msgs = db.execute(select(Mensaje).where(Mensaje.ticket_id == tk.id, Mensaje.tipo != "sistema").order_by(Mensaje.creado)).scalars().all()
        # El primer comentario de Zendesk repite la descripción: no se duplica.
        assert [(m.tipo, m.cuerpo) for m in msgs] == [("publico", "Atasca papel"), ("publico", "Cambiado el rodillo"), ("interno", "Pedir rodillos")]
        assert db.execute(select(Contacto)).scalar_one().email == "eva@clinicasur.es"  # el agente no es contacto
        # Sin centro de ayuda (404): se sigue sin fallar
        assert imp.progreso["cuentas"].get("conocimiento") is None
