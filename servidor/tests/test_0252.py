"""0.25.2: la decisión del cliente sobre un presupuesto (portal) avisa también a Administración, que es quien pide al
proveedor; y un pedido cancelado no avisa dos veces a la misma persona."""

from sqlalchemy import func, select

from app.bd import nueva_sesion
from app.modelos import Notificacion, Pedido, Tenant, Usuario
from app.servicios import it
from tests.test_contactos import _escenario
from tests.test_it import _entrar


def _avisos(db, uid, texto: str) -> int:
    return db.execute(select(func.count()).select_from(Notificacion).where(
        Notificacion.usuario_id == uid, Notificacion.titulo.contains(texto))).scalar()


def _pedido_presupuestado(web, fabrica, d) -> int:
    berta = _entrar(web, d["ids"]["autorizado"][1], fabrica)
    assert berta.post("/portal/pedidos/nuevo", data={"csrf": berta.csrf, "lineas": "1 x Ratón"}).status_code == 303
    with nueva_sesion(d["t"].id) as db:
        p = db.execute(select(Pedido).order_by(Pedido.creado.desc())).scalars().first()
        it.presupuestar(db, db.get(Tenant, d["t"].id), p, "P-1", db.get(Usuario, d["adm"].id))
        db.commit()
        return p.numero


def test_aprobado_en_el_portal_avisa_a_administracion(web, fabrica):
    d = _escenario(fabrica)
    numero = _pedido_presupuestado(web, fabrica, d)
    berta = _entrar(web, d["ids"]["autorizado"][1], fabrica)
    assert berta.post(f"/portal/pedidos/{numero}/aceptar", data={"csrf": berta.csrf}).status_code == 303
    with nueva_sesion(d["t"].id) as db:
        assert db.execute(select(Pedido).where(Pedido.numero == numero)).scalar_one().estado == "aceptado"
        assert _avisos(db, d["adm"].id, f"Pedido {numero} aceptado por el cliente") == 1


def test_rechazado_en_el_portal_avisa_a_administracion(web, fabrica):
    d = _escenario(fabrica)
    numero = _pedido_presupuestado(web, fabrica, d)
    berta = _entrar(web, d["ids"]["autorizado"][1], fabrica)
    assert berta.post(f"/portal/pedidos/{numero}/rechazar", data={"csrf": berta.csrf, "motivo": "Muy caro"}).status_code == 303
    with nueva_sesion(d["t"].id) as db:
        assert _avisos(db, d["adm"].id, f"Pedido {numero} rechazado") == 1


def test_cancelado_avisa_una_sola_vez(web, fabrica):
    """Sin nadie con el rol Administración, avisa al administrador, que además está en coordinación: un solo aviso."""
    t = fabrica.empresa()
    jefe = fabrica.usuario(t, "admin", nombre="Jefa")
    tec = fabrica.usuario(t, "tecnico", nombre="Técnico")
    from app.modelos import Empresa
    with nueva_sesion(t.id) as db:
        ten = db.get(Tenant, t.id)
        e = Empresa(tenant_id=t.id, nombre="Cliente")
        db.add(e)
        db.flush()
        p = it.crear_pedido(db, ten, db.get(Usuario, tec.id), e, contacto=None, ticket=None, motivo="material",
                            descripcion="", lineas=[(1, "Ratón", "")])
        it.cancelar(db, ten, p, "Ya no hace falta", db.get(Usuario, tec.id))
        db.commit()
        assert _avisos(db, jefe.id, f"Pedido {p.numero} cancelado") == 1
