"""Base de conocimiento y asistente de IA (el proveedor se simula: ninguna prueba sale a internet)."""

import json
import re

import pytest
from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import ArticuloConocimiento, Notificacion, Tenant, Ticket, TicketArticulo, UsoIA, Usuario
from app.seguridad.cifrado import cifrar
from app.servicios import conocimiento as kb
from app.servicios import ia
from app.servicios.conocimiento_semilla import ARTICULOS
from tests.test_pantallas import HOST, demo, entrar  # noqa: F401  (demo es un fixture)

# El envío real (las pruebas lo bloquean por defecto): aquí se prueba con httpx simulado, sin red.
_ENVIAR_REAL = ia._enviar


@pytest.fixture
def ia_simulada(monkeypatch):
    """Sustituye la llamada al proveedor: guarda lo que se le envía y devuelve la respuesta preparada."""
    llamadas = []
    respuestas = {}

    def falso(c, sistema, texto, max_tokens):
        llamadas.append({"config": c, "sistema": sistema, "texto": texto})
        for clave, valor in respuestas.items():
            if clave in texto:
                return valor, 120, 40
        return json.dumps({"ok": True, "mensaje": "Conexión correcta"}), 10, 5

    monkeypatch.setattr(ia, "_enviar", falso)
    return llamadas, respuestas


def activar_ia(tid, **extra):
    with nueva_sesion() as db:
        t = db.get(Tenant, tid)
        t.ajustes = {**(t.ajustes or {}), "ia_activa": True, "ia_proveedor": "anthropic", "ia_clave_cifrada": cifrar("sk-prueba", "ia"), **extra}
        db.commit()


def ticket_de(tid, asunto):
    with nueva_sesion(tid) as db:
        return db.execute(select(Ticket).where(Ticket.asunto == asunto)).scalars().first()


def test_semilla_busqueda_y_aislamiento(fabrica):
    a = fabrica.empresa("Soporte A", "a.test")
    b = fabrica.empresa("Soporte B", "b.test")
    with nueva_sesion(a.id) as db:
        assert kb.cargar_semilla(db, db.get(Tenant, a.id)) == len(ARTICULOS)
        assert kb.cargar_semilla(db, db.get(Tenant, a.id)) == 0  # idempotente
        db.commit()
        filas = kb.buscar(db, a.id, "No puedo imprimir, los documentos se quedan en la cola de impresión")
        assert filas and "cola" in filas[0][0].titulo.lower()
        assert kb.buscar(db, a.id, "Outlook no envía los correos, se quedan en la bandeja de salida")[0][0].categoria == "Correo"
        assert kb.buscar(db, a.id, "de la el") == []  # sin palabras útiles no se busca
    with nueva_sesion(b.id) as db:  # otra empresa no ve los artículos de A
        assert db.execute(select(ArticuloConocimiento)).scalars().all() == []
        assert kb.buscar(db, b.id, "impresora cola") == []


def test_anonimizar():
    t = kb.anonimizar("Soy María López, mi correo es maria@cliente.es y mi móvil 612 345 678. Contraseña: Abc12345!", ["María López"])
    assert "maria@cliente.es" not in t and "612" not in t and "Abc12345" not in t and "María López" not in t
    assert "[correo]" in t and "[teléfono]" in t and "[persona]" in t


def test_ficha_parecidos_resultado_y_articulo_sin_ia(web, demo):
    c = entrar(web, "ana@demo.es")
    t = ticket_de(demo, "No imprime la impresora de recepción")
    r = c.get(f"/tickets/{t.numero}")
    assert r.status_code == 200 and "Base de conocimiento" in r.text and "Asistente" in r.text
    assert "El asistente de IA no está disponible" in r.text  # técnico, IA sin activar
    with nueva_sesion(demo) as db:
        enlace = db.execute(select(TicketArticulo).where(TicketArticulo.ticket_id == t.id)).scalars().first()
        a = db.get(ArticuloConocimiento, enlace.articulo_id)
        antes = (a.usos, a.aciertos, a.fallos)
    assert c.post(f"/tickets/{t.numero}/conocimiento/{a.id}", data={"csrf": c.csrf, "resultado": "no_sirvio"}).status_code == 303
    with nueva_sesion(demo) as db:
        a2 = db.get(ArticuloConocimiento, a.id)
        assert a2.fallos == antes[2] + 1 and a2.aciertos == antes[1] - 1  # estaba marcado «sirvió» por la demo
    # Proponer artículo sin IA: borrador con el texto del ticket, sin datos del cliente
    resuelto = ticket_de(demo, "Cambiar contraseña de la wifi")
    coord = entrar(web, "coordinacion@demo.es")
    assert c.post(f"/tickets/{resuelto.numero}/articulo", data={"csrf": c.csrf}).status_code == 404  # no es suyo
    r = coord.post(f"/tickets/{resuelto.numero}/articulo", data={"csrf": coord.csrf})
    assert r.status_code == 303 and "/conocimiento/" in r.headers["location"]
    aid = r.headers["location"].split("/conocimiento/")[1].split("?")[0]
    with nueva_sesion(demo) as db:
        nuevo = db.get(ArticuloConocimiento, aid)
        assert nuevo.estado == "borrador" and nuevo.origen == "ticket" and "@" not in nuevo.sintomas
    # El técnico no publica; coordinación sí
    assert c.post(f"/conocimiento/{aid}/estado", data={"csrf": c.csrf, "estado": "publicado"}).status_code == 403
    assert coord.post(f"/conocimiento/{aid}/estado", data={"csrf": coord.csrf, "estado": "publicado"}).status_code == 303
    for ruta in ("/conocimiento", "/conocimiento?estado=todos&q=impresora", f"/conocimiento/{aid}", f"/conocimiento/{aid}?editar=1", "/conocimiento/nuevo"):
        assert coord.get(ruta).status_code == 200, ruta


def test_errores_repetidos_en_coordinacion(web, demo):
    with nueva_sesion(demo) as db:
        t = db.get(Tenant, demo)
        rec = kb.recurrentes(db, demo)
        assert rec and "cola" in rec[0]["articulo"].titulo.lower() and rec[0]["empresas"] >= 2
        assert kb.avisar_recurrentes(db, t) >= 1
        assert kb.avisar_recurrentes(db, t) == 0  # una vez por semana
        db.commit()
        avisos = db.execute(select(Notificacion).where(Notificacion.titulo.like("Error repetido:%"))).scalars().all()
        assert avisos
    coord = entrar(web, "coordinacion@demo.es")
    assert "Errores que se repiten" in coord.get("/coordinacion").text


def test_asistente_ia_con_proveedor_simulado(web, demo, ia_simulada):
    llamadas, respuestas = ia_simulada
    activar_ia(demo)
    t = ticket_de(demo, "Correo no sincroniza en el móvil")
    respuestas["Analiza el ticket"] = json.dumps({"resumen": "El móvil no recibe correo.", "causa_probable": "Sesión caducada.",
                                                  "pasos": ["Volver a iniciar sesión", "Quitar y añadir la cuenta"], "preguntas": ["¿Qué app usa?"],
                                                  "riesgos": "", "articulos": [1]})
    respuestas["Redacta la próxima respuesta"] = "```json\n" + json.dumps({"respuesta": "Buenos días:\n1. Abra Outlook..."}) + "\n```"
    respuestas["Resume el ticket"] = json.dumps({"resumen": "Pendiente de que el cliente pruebe."})
    c = entrar(web, "javier@demo.es")
    ficha = c.get(f"/tickets/{t.numero}").text
    assert "Analizar con IA" in ficha
    r = c.post(f"/tickets/{t.numero}/ia/analizar", headers={"X-CSRF": c.csrf, "HX-Request": "true"})
    assert r.status_code == 200 and "Análisis sugerido por la IA" in r.text and "Quitar y añadir la cuenta" in r.text
    r = c.post(f"/tickets/{t.numero}/ia/borrador", data={"indicaciones": "pedir modelo de móvil"}, headers={"X-CSRF": c.csrf, "HX-Request": "true"})
    assert "Abra Outlook" in r.text and "Usar en la respuesta" in r.text
    assert "Pendiente de que el cliente pruebe" in c.post(f"/tickets/{t.numero}/ia/resumen", headers={"X-CSRF": c.csrf, "HX-Request": "true"}).text
    # Lo enviado al proveedor no lleva el correo ni el nombre del contacto
    enviado = "\n".join(x["texto"] for x in llamadas)
    assert "@" not in enviado.replace("[correo]", "") and "José García" not in enviado
    with nueva_sesion(demo) as db:
        usos = db.execute(select(UsoIA)).scalars().all()
        assert len(usos) == 3 and all(u.ok and u.tokens_entrada == 120 for u in usos)


def test_clasificacion_automatica_y_aplicar(web, demo, ia_simulada):
    _llamadas, respuestas = ia_simulada
    respuestas["Clasifica este ticket"] = json.dumps({"tipo": "incidencia", "prioridad": "urgente", "grupo": "Redes",
                                                      "categoria": "Impresión", "motivo": "Varias personas no pueden imprimir."})
    activar_ia(demo)
    from app.trabajos import conocimiento_e_ia
    with nueva_sesion(demo) as db:
        conocimiento_e_ia(db, db.get(Tenant, demo))
    t = ticket_de(demo, "La impresora no saca los documentos")
    assert t.ia["clasificacion"]["estado"] == "pendiente" and t.ia["clasificacion"]["prioridad"] == "urgente"
    coord = entrar(web, "coordinacion@demo.es")
    assert "Clasificación sugerida por la IA" in coord.get(f"/tickets/{t.numero}").text
    assert coord.post(f"/tickets/{t.numero}/ia-sugerencia", data={"csrf": coord.csrf, "accion": "aplicar"}).status_code == 303
    t2 = ticket_de(demo, "La impresora no saca los documentos")
    assert t2.prioridad == "urgente" and "Impresión" in t2.etiquetas and t2.ia["clasificacion"]["estado"] == "aceptada"


def test_limite_mensual_y_errores_del_proveedor(web, demo, ia_simulada, monkeypatch):
    _llamadas, respuestas = ia_simulada
    respuestas["Resume el ticket"] = json.dumps({"resumen": "Hecho."})
    activar_ia(demo, ia_limite_mensual=1)
    t = ticket_de(demo, "Alta de usuario nuevo")
    c = entrar(web, "admin@demo.es")
    assert "Hecho." in c.post(f"/tickets/{t.numero}/ia/resumen", headers={"X-CSRF": c.csrf, "HX-Request": "true"}).text
    r = c.post(f"/tickets/{t.numero}/ia/resumen", headers={"X-CSRF": c.csrf, "HX-Request": "true"})
    assert "límite de 1 usos" in r.text  # el segundo uso del mes ya no se hace
    activar_ia(demo, ia_limite_mensual=0)  # 0 = sin límite
    assert "Hecho." in c.post(f"/tickets/{t.numero}/ia/resumen", headers={"X-CSRF": c.csrf, "HX-Request": "true"}).text

    def rechaza(*_a, **_k):
        raise ia.ErrorIA("El proveedor de IA rechaza la clave o no tiene permiso para ese modelo.")

    monkeypatch.setattr(ia, "_enviar", rechaza)
    r = c.post(f"/tickets/{t.numero}/ia/analizar", headers={"X-CSRF": c.csrf, "HX-Request": "true"})
    assert "rechaza la clave" in r.text
    with nueva_sesion(demo) as db:
        u = db.execute(select(UsoIA).where(UsoIA.ok.is_(False))).scalars().first()
        assert u is not None and "rechaza" in u.error


def test_proveedores_formatos_de_peticion(monkeypatch):
    """Cada proveedor recibe la petición en su formato (URL, cabeceras y cuerpo) y se lee su respuesta."""
    enviadas = []

    class Resp:
        def __init__(self, datos):
            self.status_code, self._d = 200, datos

        def json(self):
            return self._d

    def post(url, timeout, headers, json):
        enviadas.append((url, headers, json))
        if "anthropic" in url:
            return Resp({"content": [{"type": "text", "text": "hola"}], "usage": {"input_tokens": 3, "output_tokens": 1}})
        return Resp({"choices": [{"message": {"content": "hola"}}], "usage": {"prompt_tokens": 3, "completion_tokens": 1}})

    monkeypatch.setattr(ia.httpx, "post", post)
    base = {"clave": "k", "modelo": "m", "endpoint": ""}
    assert _ENVIAR_REAL({**base, "proveedor": "anthropic"}, "s", "t", 10) == ("hola", 3, 1)
    assert enviadas[-1][1]["x-api-key"] == "k" and enviadas[-1][2]["system"] == "s"
    assert _ENVIAR_REAL({**base, "proveedor": "openai"}, "s", "t", 10)[0] == "hola"
    assert enviadas[-1][0] == "https://api.openai.com/v1/chat/completions" and enviadas[-1][1]["Authorization"] == "Bearer k"
    _ENVIAR_REAL({**base, "proveedor": "azure", "endpoint": "https://r.openai.azure.com"}, "s", "t", 10)
    assert enviadas[-1][0].startswith("https://r.openai.azure.com/openai/deployments/m/chat/completions?api-version=")
    assert enviadas[-1][1] == {"api-key": "k"} and "model" not in enviadas[-1][2]
    _ENVIAR_REAL({**base, "proveedor": "compatible", "endpoint": "http://ollama:11434/v1", "clave": ""}, "s", "t", 10)
    assert enviadas[-1][0] == "http://ollama:11434/v1/chat/completions" and enviadas[-1][1] == {}


def test_ajustes_de_ia_y_prueba(web, demo, ia_simulada):
    c = entrar(web, "admin@demo.es")
    pagina = c.get("/admin/ajustes").text
    assert "Asistente de IA" in pagina and "Azure OpenAI" in pagina and "subencargado" in pagina
    datos = {"csrf": c.csrf, "ia_activa": "1", "ia_proveedor": "openai", "ia_modelo": "modelo-x", "ia_clave": "sk-secreta",
             "ia_limite_mensual": "50", "ia_anonimizar": "1", "cierre_auto_dias": "3", "dias": ["0", "1"], "inicio": "08:00", "fin": "17:00"}
    assert c.post("/admin/ajustes", data=datos).status_code == 303
    with nueva_sesion() as db:
        a = db.get(Tenant, demo).ajustes
        assert a["ia_proveedor"] == "openai" and a["ia_modelo"] == "modelo-x" and "sk-secreta" not in json.dumps(a)
    r = c.post("/admin/ia/probar", data={"csrf": c.csrf})
    assert r.status_code == 303
    assert ia_simulada[0][-1]["config"]["clave"] == "sk-secreta"


def test_portal_solo_articulos_publicos(web, demo):
    c = entrar(web, "maria@ferreterialalaguna.demo")
    r = c.get("/portal/sugerencias", params={"asunto": "No puedo imprimir, se queda en la cola"})
    assert r.status_code == 200 and "Quizá te sirva" in r.text
    with nueva_sesion(demo) as db:
        privado = db.execute(select(ArticuloConocimiento).where(ArticuloConocimiento.publico.is_(False))).scalars().first()
        publico = db.execute(select(ArticuloConocimiento).where(ArticuloConocimiento.publico.is_(True))).scalars().first()
    assert c.get(f"/portal/ayuda/{publico.id}").status_code == 200
    assert c.get(f"/portal/ayuda/{privado.id}").status_code == 404
    # Desde «Nueva solicitud» el artículo se abre encima del formulario: «seguir» lo cierra sin perder lo escrito
    assert "?en=formulario" in r.text and 'data-abrir-dialogo="dlg-articulo"' in r.text and 'target="_blank"' not in r.text
    assert 'id="dlg-articulo"' in c.get("/portal/nuevo").text
    v = c.get(f"/portal/ayuda/{publico.id}", params={"en": "formulario"})
    assert v.status_code == 200 and "seguir con la solicitud" in v.text and "data-cerrar-dialogo" in v.text and "<html" not in v.text
    assert c.get("/portal/ayuda").status_code == 200 and privado.titulo not in c.get("/portal/ayuda").text
    assert c.get("/conocimiento").status_code in (403, 303)  # el cliente no entra en la base interna


def test_cargar_conocimiento_en_empresa_existente(fabrica, monkeypatch, capsys):
    import sys
    from scripts import cargar_conocimiento
    t = fabrica.empresa("Ya en marcha", "marcha.test")
    fabrica.usuario(t, "admin", email="jefe@marcha.es")
    monkeypatch.setattr(sys, "argv", ["cargar_conocimiento", "marcha.test"])
    cargar_conocimiento.main()
    assert f"{len(ARTICULOS)} artículos nuevos" in capsys.readouterr().out
    cargar_conocimiento.main()
    assert "0 artículos nuevos" in capsys.readouterr().out
