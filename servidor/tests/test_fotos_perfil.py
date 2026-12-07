"""0.14.4: foto de perfil del personal con aceptación de coordinación o del supervisor."""

import io

from PIL import Image
from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import Grupo, GrupoMiembro, Notificacion, Usuario
from tests.test_it import _entrar
from tests.test_pantallas import _ok


def _png(color=(200, 30, 30), tam=(640, 480)) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", tam, color).save(b, format="PNG")
    return b.getvalue()


def _usuario(tid, uid):
    with nueva_sesion(tid) as db:
        u = db.get(Usuario, uid)
        db.expunge(u)
        return u


def test_foto_de_perfil_con_aceptacion(web, fabrica):
    t = fabrica.empresa()
    admin = fabrica.usuario(t, "admin", nombre="Admin Uno")
    sup = fabrica.usuario(t, "supervisor", nombre="Super Uno")
    otro_sup = fabrica.usuario(t, "supervisor", nombre="Super Dos")
    tec = fabrica.usuario(t, "tecnico", nombre="Tec Uno")
    with nueva_sesion(t.id) as db:
        g = Grupo(tenant_id=t.id, nombre="Sistemas", reparto="manual")
        db.add(g)
        db.flush()
        db.add_all([GrupoMiembro(tenant_id=t.id, grupo_id=g.id, usuario_id=sup.id, supervisa=True),
                    GrupoMiembro(tenant_id=t.id, grupo_id=g.id, usuario_id=tec.id, supervisa=False)])
        db.commit()

    c = _entrar(web, tec, fabrica)
    assert "Foto de perfil" in _ok(c, "/perfil").text
    # Lo que no es imagen se rechaza; una imagen buena queda pendiente y no se ve.
    r = c.post("/perfil/foto", data={"csrf": c.csrf}, files={"foto": ("x.png", b"no soy una imagen", "image/png")})
    assert r.status_code == 303
    assert _usuario(t.id, tec.id).foto_pendiente_ruta is None
    c.post("/perfil/foto", data={"csrf": c.csrf}, files={"foto": ("yo.png", _png(), "image/png")})
    u = _usuario(t.id, tec.id)
    assert u.foto_pendiente_ruta and u.foto_ruta is None
    assert c.get(f"/equipo/foto/{tec.id}").status_code == 404
    assert c.get(f"/equipo/foto/{tec.id}/pendiente").status_code == 200
    with nueva_sesion(t.id) as db:
        avisados = set(db.execute(select(Notificacion.usuario_id).where(Notificacion.titulo.like("Foto de perfil de%"))).scalars())
    assert avisados == {admin.id, sup.id}  # el supervisor de otro grupo no

    # El supervisor de otro grupo no la ve ni la acepta; el suyo sí.
    o = _entrar(web, otro_sup, fabrica)
    assert o.get(f"/equipo/foto/{tec.id}/pendiente").status_code == 404
    o.post(f"/equipo/fotos/{tec.id}", data={"csrf": o.csrf, "accion": "aceptar"})
    assert _usuario(t.id, tec.id).foto_ruta is None
    s = _entrar(web, sup, fabrica)
    assert "Tec Uno" in _ok(s, "/equipo/fotos").text
    s.post(f"/equipo/fotos/{tec.id}", data={"csrf": s.csrf, "accion": "aceptar"})
    u = _usuario(t.id, tec.id)
    assert u.foto_ruta and u.foto_pendiente_ruta is None
    r = c.get(f"/equipo/foto/{tec.id}")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    with Image.open(io.BytesIO(r.content)) as im:
        assert im.size == (256, 256)  # recortada y sin los metadatos del original
    assert f"/equipo/foto/{tec.id}?v=" in _ok(c, "/perfil").text

    # Una nueva se puede rechazar: la aceptada sigue y la persona recibe el motivo.
    c.post("/perfil/foto", data={"csrf": c.csrf}, files={"foto": ("otra.png", _png((0, 0, 200)), "image/png")})
    s.post(f"/equipo/fotos/{tec.id}", data={"csrf": s.csrf, "accion": "rechazar", "motivo": "Mejor una foto de frente"})
    u2 = _usuario(t.id, tec.id)
    assert u2.foto_ruta == u.foto_ruta and u2.foto_pendiente_ruta is None
    with nueva_sesion(t.id) as db:
        assert db.execute(select(Notificacion).where(Notificacion.usuario_id == tec.id, Notificacion.texto == "Mejor una foto de frente")).first()

    # Nadie acepta la suya: si no hay nadie más que pueda, se pone directamente (el único administrador).
    a = _entrar(web, admin, fabrica)
    a.post("/perfil/foto", data={"csrf": a.csrf}, files={"foto": ("a.png", _png((0, 120, 0)), "image/png")})
    ua = _usuario(t.id, admin.id)
    assert ua.foto_ruta and ua.foto_pendiente_ruta is None

    # Quitarla no necesita aceptación.
    c.post("/perfil/foto/quitar", data={"csrf": c.csrf})
    assert _usuario(t.id, tec.id).foto_ruta is None
