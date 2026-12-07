"""Estados «Esperando al cliente» y «Esperando a un tercero» (motivo obligatorio, plazo parado, lo ve el cliente) y
«Aparcado» (no cuenta para nada, no se reabre solo)."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import Contacto, Empresa, Mensaje, Tenant, Ticket, Usuario
from app.servicios import tickets as svc
from tests.test_it import _api, _entrar
from tests.test_pantallas import _ok


def _base(fabrica):
    t = fabrica.empresa()
    tec = fabrica.usuario(t, "tecnico")
    with nueva_sesion(t.id) as db:
        ten = db.get(Tenant, t.id)
        e = Empresa(tenant_id=t.id, nombre="Cli")
        db.add(e)
        db.flush()
        c = Contacto(tenant_id=t.id, nombre="Ana", email="ana@cli.es", empresa_id=e.id)
        db.add(c)
        db.flush()
        cli = Usuario(tenant_id=t.id, email="ana@cli.es", nombre="Ana", rol="cliente", contacto_id=c.id,
                      password_hash=db.get(Usuario, tec.id).password_hash)
        db.add(cli)
        tk = svc.crear_ticket(db, ten, asunto="NAS lento", cuerpo="Va lento", origen="portal", contacto=c,
                              asignado=db.get(Usuario, tec.id), avisar_cliente=False)
        db.commit()
        return t, tec, cli, tk.numero


def test_esperas_con_motivo(web, fabrica):
    t, tec, cli, n = _base(fabrica)
    c = _entrar(web, tec, fabrica)
    # Sin motivo no se puede (ni desde Propiedades ni al responder)
    r = c.post(f"/tickets/{n}/propiedades", data={"csrf": c.csrf, "estado": "tercero", "prioridad": "media", "tipo": "incidencia"},
               follow_redirects=True)
    assert "Indica el motivo" in r.text
    r = c.post(f"/tickets/{n}/responder", data={"csrf": c.csrf, "cuerpo": "Lo consultamos", "tipo": "publico", "estado_despues": "pendiente"},
               follow_redirects=True)
    assert "Indica el motivo" in r.text
    with nueva_sesion(t.id) as db:
        tk = db.execute(select(Ticket)).scalar_one()
        assert tk.estado == "abierto" and not db.execute(select(Mensaje).where(Mensaje.cuerpo == "Lo consultamos")).first()
    c.post(f"/tickets/{n}/propiedades", data={"csrf": c.csrf, "estado": "tercero", "motivo": "Respuesta del fabricante del NAS",
                                              "prioridad": "media", "tipo": "incidencia"})
    with nueva_sesion(t.id) as db:
        tk = db.execute(select(Ticket)).scalar_one()
        assert (tk.estado, tk.motivo_espera) == ("tercero", "Respuesta del fabricante del NAS") and tk.sla_pausado_desde
    # El cliente lo ve en su portal; si contesta, sigue esperando al tercero (no se reabre)
    p = _entrar(web, cli, fabrica)
    assert "Respuesta del fabricante del NAS" in _ok(p, f"/portal/tickets/{n}").text
    p.post(f"/portal/tickets/{n}/responder", data={"csrf": p.csrf, "cuerpo": "¿Alguna novedad?"})
    with nueva_sesion(t.id) as db:
        assert db.execute(select(Ticket)).scalar_one().estado == "tercero"
    # Al cliente: con motivo, y si contesta vuelve a abierto
    c.post(f"/tickets/{n}/responder", data={"csrf": c.csrf, "cuerpo": "¿Nos confirma el modelo?", "tipo": "publico",
                                            "estado_despues": "pendiente", "motivo": "El modelo exacto del NAS"})
    with nueva_sesion(t.id) as db:
        tk = db.execute(select(Ticket)).scalar_one()
        assert (tk.estado, tk.motivo_espera) == ("pendiente", "El modelo exacto del NAS")
        assert db.execute(select(Mensaje).where(Mensaje.cuerpo.like("Estado: Esperando al cliente: El modelo exacto%"))).first()
    p.post(f"/portal/tickets/{n}/responder", data={"csrf": p.csrf, "cuerpo": "Es un DS920+"})
    with nueva_sesion(t.id) as db:
        tk = db.execute(select(Ticket)).scalar_one()
        assert (tk.estado, tk.motivo_espera, tk.sla_pausado_desde) == ("abierto", "", None)
    # API del móvil: también pide el motivo
    a, cab = _api(web, tec, fabrica)
    assert a.post(f"/api/v1/tickets/{n}/estado", json={"estado": "tercero"}, headers=cab).status_code == 400
    assert a.post(f"/api/v1/tickets/{n}/estado", json={"estado": "tercero", "motivo": "Proveedor"}, headers=cab).status_code == 200


def test_aparcado_no_cuenta(web, fabrica):
    t, tec, cli, n = _base(fabrica)
    coord = fabrica.usuario(t, "coordinador")
    with nueva_sesion(t.id) as db:
        ten = db.get(Tenant, t.id)
        tk = db.execute(select(Ticket)).scalar_one()
        antes = tk.vence_resolucion
        svc.cambiar_estado(db, ten, tk, "aparcado", db.get(Usuario, coord.id))
        assert tk.motivo_espera == "" and tk.sla_pausado_desde
        tk.sla_pausado_desde -= timedelta(days=60)  # dos meses aparcado
        db.commit()
    c = _entrar(web, coord, fabrica)
    assert "NAS lento" not in _ok(c, "/tickets?vista=abiertos").text
    assert "NAS lento" in _ok(c, "/tickets?vista=todos&estado=aparcado").text
    _ok(c, "/estadisticas")
    # El cliente contesta: no se reabre
    p = _entrar(web, cli, fabrica)
    p.post(f"/portal/tickets/{n}/responder", data={"csrf": p.csrf, "cuerpo": "¿Cuándo seguimos?"})
    with nueva_sesion(t.id) as db:
        ten = db.get(Tenant, t.id)
        tk = db.execute(select(Ticket)).scalar_one()
        assert tk.estado == "aparcado"
        # Al sacarlo, los plazos se alargan lo que estuvo aparcado: no sale vencido
        svc.cambiar_estado(db, ten, tk, "abierto", db.get(Usuario, coord.id))
        assert tk.vence_resolucion > antes + timedelta(days=30)
        db.commit()
    with pytest.raises(svc.ErrorEstado):
        with nueva_sesion(t.id) as db:
            svc.cambiar_estado(db, db.get(Tenant, t.id), db.execute(select(Ticket)).scalar_one(), "pendiente")
