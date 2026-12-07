"""0.15.6: columna de filtros de Tickets plegable; en la ficha, columna derecha plegable y apartados que cada persona ordena
u oculta. Todo se recuerda en la base de datos."""

import re

from app.bd import nueva_sesion
from app.modelos import Usuario
from tests.test_cierre import _base
from tests.test_it import _entrar
from tests.test_pantallas import _ok


def _clase(html: str, apartado: str) -> str:
    m = re.search(r'<section class="tarjeta ([^"]*)" id="' + apartado + '"', html)
    assert m, apartado
    return m.group(1)


def test_ficha_organizable_y_plegable(web, fabrica):
    t, tec, coord, n = _base(fabrica)
    c = _entrar(web, tec, fabrica)
    ficha = _ok(c, f"/tickets/{n}").text
    assert _clase(ficha, "marcas") == "o1" and _clase(ficha, "plazos") == "o12"
    assert _clase(ficha, "copias") == "o4"  # «En copia» viene de _copias.html (compartida con el portal)
    assert 'id="dlg-organizar"' in ficha and "Restablecer" not in ficha and "lateral-der plegada" not in ficha

    # Guardar desde el diálogo (formulario): ids desconocidos se descartan; lo que falte va al final en su orden
    r = c.post("/perfil/preferencias", data={"csrf": c.csrf, "clave": "ficha_apartados", "orden": "plazos,inventado,marcas,plazos",
                                             "ocultos": "asistente,<script>", "volver": f"/tickets/{n}"}, follow_redirects=False)
    assert r.status_code in (302, 303) and r.headers["location"].endswith(f"/tickets/{n}")
    ficha = _ok(c, f"/tickets/{n}").text
    assert _clase(ficha, "plazos") == "o1" and _clase(ficha, "marcas") == "o2" and _clase(ficha, "propiedades") == "o3"
    assert _clase(ficha, "asistente") == "o7 oculto" and "Restablecer" in ficha
    # Es de la persona, no del ticket ni del resto del equipo
    assert _clase(_ok(_entrar(web, coord, fabrica), f"/tickets/{n}").text, "marcas") == "o1"

    # Plegar desde el JavaScript (cabecera X-CSRF): 204 y queda guardado
    r = c.post("/perfil/preferencias", data={"clave": "ficha_plegada", "valor": "1"}, headers={"X-CSRF": c.csrf})
    assert r.status_code == 204
    assert "lateral-der plegada" in _ok(c, f"/tickets/{n}").text
    c.post("/perfil/preferencias", data={"clave": "ficha_plegada", "valor": "0"}, headers={"X-CSRF": c.csrf})
    assert "lateral-der plegada" not in _ok(c, f"/tickets/{n}").text

    # Restablecer vuelve al orden de partida
    c.post("/perfil/preferencias", data={"csrf": c.csrf, "clave": "ficha_apartados", "restablecer": "1", "volver": f"/tickets/{n}"})
    ficha = _ok(c, f"/tickets/{n}").text
    assert _clase(ficha, "marcas") == "o1" and "oculto" not in _clase(ficha, "asistente")
    with nueva_sesion(t.id) as db:
        prefs = db.get(Usuario, tec.id).preferencias
        assert "ficha_orden" not in prefs and prefs.get("ficha_plegada") is False

    # Clave desconocida: 400; sin CSRF: rechazado
    assert c.post("/perfil/preferencias", data={"clave": "es_admin", "valor": "1"}, headers={"X-CSRF": c.csrf}).status_code == 400
    assert c.post("/perfil/preferencias", data={"clave": "ficha_plegada", "valor": "1"}).status_code in (400, 403)


def test_filtros_de_tickets_plegables(web, fabrica):
    t, tec, coord, n = _base(fabrica)
    c = _entrar(web, coord, fabrica)
    lista = _ok(c, "/tickets").text
    assert 'class="con-filtros"' in lista and 'class="carril-filtros"' in lista
    assert c.post("/perfil/preferencias", data={"clave": "filtros_tickets_plegados", "valor": "1"}, headers={"X-CSRF": c.csrf}).status_code == 204
    lista = _ok(c, "/tickets?estado=abierto&prioridad=alta").text
    assert 'class="con-filtros plegado"' in lista
    assert re.search(r'carril-filtros.*?<span class="contador">2</span>', lista, re.S)  # filtros activos a la vista aun plegados
