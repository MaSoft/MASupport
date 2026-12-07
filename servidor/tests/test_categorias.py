"""Categorías de ticket (lista de cada empresa, editable por el administrador) y tipo «notificación»."""

from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import Categoria, Tenant, Ticket
from app.servicios import categorias as cats
from app.servicios import tickets as svc
from tests.test_it import _api, _entrar
from tests.test_pantallas import _ok


def test_categorias_de_principio_a_fin(web, fabrica):
    t = fabrica.empresa()
    admin = fabrica.usuario(t, "admin")
    tec = fabrica.usuario(t, "tecnico")
    otra = fabrica.empresa("Soporte Dos", "dos.test")
    a = _entrar(web, admin, fabrica)
    # La lista inicial se crea la primera vez y se queda (no se deshace al ser una página de consulta)
    r = _ok(a, "/tickets/nuevo")
    assert "Correo y Microsoft 365" in r.text and "Notificación" in r.text
    with nueva_sesion(t.id) as db:
        ids = {c.nombre: c.id for c in db.execute(select(Categoria)).scalars()}
    assert len(ids) == len(cats.POR_DEFECTO)
    with nueva_sesion(otra.id) as db:
        assert db.execute(select(Categoria)).scalars().all() == []  # cada empresa la suya
    r = a.post("/tickets/nuevo", data={"csrf": a.csrf, "asunto": "Exchange no envía", "origen": "telefono", "tipo": "notificacion",
                                       "categoria_id": str(ids["Correo y Microsoft 365"])})
    numero = int(r.headers["location"].rsplit("/", 1)[-1])
    with nueva_sesion(t.id) as db:
        tk = db.execute(select(Ticket).where(Ticket.numero == numero)).scalar_one()
        assert tk.tipo == "notificacion" and tk.categoria_id == ids["Correo y Microsoft 365"]
    # Filtro del listado y estadísticas
    assert "Exchange no envía" in _ok(a, f"/tickets?vista=todos&categoria={ids['Correo y Microsoft 365']}").text
    assert "Exchange no envía" not in _ok(a, f"/tickets?vista=todos&categoria={ids['Hardware']}").text
    assert "Exchange no envía" not in _ok(a, "/tickets?vista=todos&categoria=sin").text
    assert "Por categoría" in _ok(a, "/estadisticas").text
    # Cambiarla en la ficha; una categoría de otra empresa no vale
    a.post(f"/tickets/{numero}/propiedades", data={"csrf": a.csrf, "estado": "abierto", "prioridad": "media", "tipo": "incidencia",
                                                   "categoria_id": str(ids["Servidores"])})
    with nueva_sesion(otra.id) as db:
        ajena = cats.crear(db, db.get(Tenant, otra.id), "Ajena")
        db.commit()
    a.post(f"/tickets/{numero}/propiedades", data={"csrf": a.csrf, "estado": "abierto", "prioridad": "media", "tipo": "incidencia",
                                                   "categoria_id": str(ajena.id)})
    with nueva_sesion(t.id) as db:
        assert db.execute(select(Ticket).where(Ticket.numero == numero)).scalar_one().categoria_id is None
    # Administración: nueva, renombrar, ordenar y desactivar (sigue en los tickets que la tienen)
    assert "Categorías de ticket" in _ok(a, "/admin/categorias").text
    a.post("/admin/categorias", data={"csrf": a.csrf, "accion": "nueva", "nombre": "Videovigilancia"})
    r = a.post("/admin/categorias", data={"csrf": a.csrf, "accion": "nueva", "nombre": "videovigilancia"}, follow_redirects=True)
    assert "Ya existe" in r.text
    a.post("/admin/categorias", data={"csrf": a.csrf, "accion": "renombrar", "id": str(ids["Servidores"]), "nombre": "Servidores y nube"})
    a.post("/admin/categorias", data={"csrf": a.csrf, "accion": "subir", "id": str(ids["Servidores"])})
    a.post("/admin/categorias", data={"csrf": a.csrf, "accion": "desactivar", "id": str(ids["Hardware"])})
    with nueva_sesion(t.id) as db:
        ten = db.get(Tenant, t.id)
        nombres = [c.nombre for c in cats.lista(db, ten)]
        assert "Hardware" not in nombres and "Videovigilancia" in nombres and nombres[0] == "Servidores y nube"
    assert _entrar(web, tec, fabrica).get("/admin/categorias").status_code == 403
    # API del móvil
    c, cab = _api(web, admin, fabrica)
    d = c.get(f"/api/v1/tickets/{numero}", headers=cab).json()
    assert d["tipo"] == "incidencia" and d["categoria"] is None


def test_ia_e_importacion_usan_las_categorias(fabrica):
    t = fabrica.empresa()
    with nueva_sesion(t.id) as db:
        ten = db.get(Tenant, t.id)
        assert cats.por_nombre(db, ten, "correo y microsoft 365").nombre == "Correo y Microsoft 365"  # sin mayúsculas ni tildes
        assert cats.por_nombre(db, ten, "TELEFONIA").nombre == "Telefonía"
        assert cats.por_nombre(db, ten, "Domótica") is None
        nueva = cats.por_nombre(db, ten, "Domótica", crear=True)
        assert nueva.activa and cats.por_nombre(db, ten, "domotica").id == nueva.id
        tk = svc.crear_ticket(db, ten, asunto="x", cuerpo="y", origen="telefono", avisar_cliente=False)
        assert tk.categoria_id is None
        db.commit()
