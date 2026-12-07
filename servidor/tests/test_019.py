"""0.19.0, rehecho en la 0.19.6: cada artículo tiene DOS soluciones, la interna (el equipo y los niveles de contacto
marcados) y la a mostrar (la ven siempre los contactos). Antes era una marca del artículo entero (error de diseño)."""

from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import ArticuloConocimiento, Contacto, Empresa
from tests.test_cierre import _base
from tests.test_it import _entrar
from tests.test_pantallas import _ok


def _articulo(c, titulo, interna="", mostrar="", niveles=()):
    datos = {"csrf": c.csrf, "titulo": titulo, "solucion": interna, "solucion_mostrar": mostrar, "sintomas": titulo,
             "niveles_ver": list(niveles)}
    assert c.post("/conocimiento", data=datos).status_code == 303
    return titulo


def test_solucion_interna_y_a_mostrar(web, fabrica):
    t, tec, coord, n = _base(fabrica)
    c = _entrar(web, coord, fabrica)
    _articulo(c, "Reiniciar el router de la oficina", interna="Técnico: revisar el registro del router.", mostrar="Apaga y enciende el router.")
    _articulo(c, "Reconfigurar el cortafuegos del router", interna="Abrir la consola del cortafuegos.", niveles=["autorizado", "inventado"])
    _articulo(c, "Cambiar la clave del router corporativo", interna="La clave está en el gestor del cliente.")
    assert c.post("/conocimiento", data={"csrf": c.csrf, "titulo": "Sin ninguna solución"}).status_code == 303  # rechazado
    with nueva_sesion(t.id) as db:
        arts = {a.titulo: a for a in db.execute(select(ArticuloConocimiento)).scalars()}
        assert "Sin ninguna solución" not in arts
        for a in arts.values():
            a.estado = "publicado"
        db.commit()
        assert arts["Reiniciar el router de la oficina"].publico is True
        assert arts["Reconfigurar el cortafuegos del router"].niveles_ver == ",autorizado,"
        ids = {k: v.id for k, v in arts.items()}
        e = db.execute(select(Empresa)).scalar_one()
        ana = db.execute(select(Contacto).where(Contacto.email == "ana@cli.es")).scalar_one()  # nivel usuario
        jefa = Contacto(tenant_id=t.id, nombre="Marta", email="marta@cli.es", empresa_id=e.id, nivel="autorizado")
        db.add(jefa)
        db.commit()
        ana_id, jefa_id = ana.id, jefa.id
    # El equipo: una sola lista con los dos apartados marcados en cada artículo
    lista = _ok(c, "/conocimiento").text
    assert all(x in lista for x in ("Reiniciar el router", "Reconfigurar el cortafuegos", "Cambiar la clave")) and "A mostrar" in lista
    # Contacto «usuario»: solo los que tienen solución a mostrar, y solo esa parte
    u = _entrar(web, fabrica.usuario(t, "cliente", email="ana@cli.es", contacto_id=ana_id), fabrica)
    ayuda = _ok(u, "/portal/ayuda").text
    assert "Reiniciar el router" in ayuda and "Reconfigurar" not in ayuda and "Cambiar la clave" not in ayuda
    p = _ok(u, f"/portal/ayuda/{ids['Reiniciar el router de la oficina']}").text
    assert "Apaga y enciende" in p and "revisar el registro" not in p
    assert u.get(f"/portal/ayuda/{ids['Reconfigurar el cortafuegos del router']}").status_code == 404
    assert "Reconfigurar" not in _ok(u, "/portal/sugerencias?q=router cortafuegos").text
    # Contacto «autorizado»: además la solución interna abierta a su nivel, nunca la que no lo está
    a = _entrar(web, fabrica.usuario(t, "cliente", email="marta@cli.es", contacto_id=jefa_id), fabrica)
    ayuda = _ok(a, "/portal/ayuda").text
    assert "Reiniciar el router" in ayuda and "Reconfigurar el cortafuegos" in ayuda and "Cambiar la clave" not in ayuda
    assert "Abrir la consola" in _ok(a, f"/portal/ayuda/{ids['Reconfigurar el cortafuegos del router']}").text
    assert a.get(f"/portal/ayuda/{ids['Cambiar la clave del router corporativo']}").status_code == 404
    assert "Reconfigurar el cortafuegos" in _ok(a, "/portal/ayuda?q=cortafuegos").text
    # IT interino y subcontratas no ven la base de conocimiento
    it = _entrar(web, fabrica.usuario(t, "it_interino", empresa_id=e.id), fabrica)
    assert it.get("/conocimiento").status_code == 403
    assert _entrar(web, fabrica.usuario(t, "externo_tecnico"), fabrica).get("/conocimiento").status_code == 403
