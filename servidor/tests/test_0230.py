"""0.23.0 (decisión del usuario del 20/10/2026): en IT interno las sedes forman parte de toda la estructura técnica.

- Tickets y equipos tienen sede (de partida, la de su departamento; se cambia a mano y un departamento que cambia de sede
  se lleva sus tickets abiertos y sus equipos).
- Ámbito: quien tiene sedes asignadas (coordinador, supervisor, técnico, administración) solo ve lo de esas sedes, más lo
  que no tiene sede y lo que se le asigna a él; el administrador ve todo.
- Selector de la cabecera: «Todas» o una sede; filtra los listados de la web, no los enlaces directos.
- Inventario en árbol Sede → Departamento → Empleado; traslado de equipos; reparto y avisos por sede; ficha de sede.
"""

from sqlalchemy import select

from app.bd import fijar_tenant, nueva_sesion
from app.modelos import Contacto, Empresa, Equipo, EquipoEvento, Grupo, GrupoMiembro, Mensaje, Notificacion, Sede, Ticket, Usuario, UsuarioSede
from app.servicios import tickets as svc
from tests.test_it import _entrar

HOST = "it.test"


def _org(fabrica):
    """Cadena de dos hoteles: Norte (Recepción, con Ana) y Sur (Cocina, con Luis), y Sistemas sin sede."""
    t = fabrica.empresa(nombre="Hoteles IT", host=HOST, tipo="it_interno", ajustes={"sedes_activas": True})
    with nueva_sesion(t.id) as db:
        fijar_tenant(db, t.id)
        norte, sur = Sede(tenant_id=t.id, nombre="Hotel Norte"), Sede(tenant_id=t.id, nombre="Hotel Sur")
        db.add_all([norte, sur])
        db.flush()
        rec = Empresa(tenant_id=t.id, nombre="Recepción", sede_id=norte.id)
        coc = Empresa(tenant_id=t.id, nombre="Cocina", sede_id=sur.id)
        sis = Empresa(tenant_id=t.id, nombre="Sistemas")
        db.add_all([rec, coc, sis])
        db.flush()
        ana = Contacto(tenant_id=t.id, empresa_id=rec.id, nombre="Ana Norte", email="ana@hoteles.es")
        luis = Contacto(tenant_id=t.id, empresa_id=coc.id, nombre="Luis Sur", email="luis@hoteles.es")
        db.add_all([ana, luis])
        db.commit()
        ids = {k: v.id for k, v in dict(t=t, norte=norte, sur=sur, rec=rec, coc=coc, sis=sis, ana=ana, luis=luis).items()}
    return t, ids


def _ticket(t, empresa_id, asunto, **kw):
    with nueva_sesion(t.id) as db:
        fijar_tenant(db, t.id)
        tk = svc.crear_ticket(db, db.get(type(t), t.id), asunto=asunto, cuerpo="x", origen="manual",
                              empresa=db.get(Empresa, empresa_id) if empresa_id else None, avisar_cliente=False, **kw)
        db.commit()
        return tk.numero, tk.id, tk.sede_id


def _equipo(t, empresa_id, modelo, contacto_id=None):
    with nueva_sesion(t.id) as db:
        e = Equipo(tenant_id=t.id, empresa_id=empresa_id, modelo=modelo, contacto_id=contacto_id)
        db.add(e)
        db.commit()
        return e.id, e.sede_id


def _sedes_de(t, usuario, *sedes):
    with nueva_sesion(t.id) as db:
        for x in sedes:
            db.add(UsuarioSede(tenant_id=t.id, usuario_id=usuario.id, sede_id=x))
        db.commit()


def test_ticket_y_equipo_toman_la_sede_de_su_departamento(fabrica):
    t, i = _org(fabrica)
    _, tid, sede = _ticket(t, i["rec"], "Impresora")
    assert sede == i["norte"]
    _, _, sede = _ticket(t, i["sis"], "Servidor")
    assert sede is None
    _, _, sede = _ticket(t, i["rec"], "Elegida a mano", sede_id=i["sur"])
    assert sede == i["sur"]
    eid, sede = _equipo(t, i["coc"], "Portátil cocina")
    assert sede == i["sur"]
    # Cambiar de departamento sin elegir sede: toma la del nuevo.
    with nueva_sesion(t.id) as db:
        tk = db.get(Ticket, tid)
        tk.empresa_id = i["coc"]
        db.commit()
        assert db.get(Ticket, tid).sede_id == i["sur"]


def test_ambito_del_tecnico_y_del_coordinador(web, fabrica):
    t, i = _org(fabrica)
    tec = fabrica.usuario(t, "tecnico", con_2fa=False)
    coord = fabrica.usuario(t, "coordinador", con_2fa=False)
    _sedes_de(t, tec, i["norte"])
    _sedes_de(t, coord, i["norte"])
    with nueva_sesion(t.id) as db:
        db.get(Tenant_ := type(t), t.id).ajustes = {"sedes_activas": True, "tecnicos_ven_cola": True}
        db.commit()
    n_norte, _, _ = _ticket(t, i["rec"], "Norte sin asignar")
    n_sur, _, _ = _ticket(t, i["coc"], "Sur sin asignar")
    n_sin, _, _ = _ticket(t, i["sis"], "Sin sede")
    with nueva_sesion(t.id) as db:
        tecnico = db.get(Usuario, tec.id)
    n_sur_mio, _, _ = _ticket(t, i["coc"], "Sur asignado al técnico", asignado=tecnico)
    c = _entrar(web, tec, fabrica, host=HOST)
    lista = c.get("/tickets?vista=todos").text
    assert "Norte sin asignar" in lista and "Sin sede" in lista and "Sur asignado al técnico" in lista
    assert "Sur sin asignar" not in lista
    assert c.get(f"/tickets/{n_sur}").status_code == 404 and c.get(f"/tickets/{n_sur_mio}").status_code == 200
    # Coordinador de Norte: departamentos, empleados, inventario y sedes solo de lo suyo.
    _equipo(t, i["rec"], "Equipo de recepción")
    eq_sur, _ = _equipo(t, i["coc"], "Equipo de cocina")
    k = _entrar(web, coord, fabrica, host=HOST)
    deps = k.get("/empresas").text
    assert "Recepción" in deps and "Sistemas" in deps and "Cocina" not in deps
    assert "Ana Norte" in k.get("/contactos").text and "Luis Sur" not in k.get("/contactos").text
    inv = k.get("/inventario").text
    assert "Equipo de recepción" in inv and "Equipo de cocina" not in inv
    assert k.get(f"/equipos/{eq_sur}").status_code == 404
    assert k.get(f"/empresas/{i['coc']}").status_code == 404 and k.get(f"/sedes/{i['sur']}").status_code == 404
    assert k.get(f"/sedes/{i['norte']}").status_code == 200
    # El coordinador con sedes no crea ni cambia sedes.
    assert k.post("/sedes", data={"csrf": k.csrf, "nombre": "Hotel Este"}).status_code == 403
    _ = n_norte, n_sin


def test_selector_de_sede_filtra_listados_pero_no_enlaces(web, fabrica):
    t, i = _org(fabrica)
    admin = fabrica.usuario(t, "admin", con_2fa=False)
    _ticket(t, i["rec"], "Del norte")
    n_sur, _, _ = _ticket(t, i["coc"], "Del sur")
    _equipo(t, i["rec"], "PC norte")
    _equipo(t, i["coc"], "PC sur")
    a = _entrar(web, admin, fabrica, host=HOST)
    cab = a.get("/inicio").text
    assert 'action="/sede-activa"' in cab and "Todas las sedes" in cab
    r = a.post("/sede-activa", data={"csrf": a.csrf, "sede": str(i["norte"]), "volver": "/tickets?vista=todos&pagina=3"})
    assert r.status_code == 303 and r.headers["location"] == "/tickets?vista=todos"
    lista = a.get("/tickets?vista=todos").text
    assert "Del norte" in lista and "Del sur" not in lista
    assert "PC norte" in a.get("/inventario").text and "PC sur" not in a.get("/inventario").text
    assert a.get(f"/tickets/{n_sur}").status_code == 200  # un enlace directo sigue abriendo
    a.post("/sede-activa", data={"csrf": a.csrf, "sede": "", "volver": "/tickets"})
    assert "Del sur" in a.get("/tickets?vista=todos").text
    # Una sede que no es de las suyas no se elige.
    coord = fabrica.usuario(t, "coordinador", con_2fa=False)
    _sedes_de(t, coord, i["norte"])
    k = _entrar(web, coord, fabrica, host=HOST)
    r = k.post("/sede-activa", data={"csrf": k.csrf, "sede": str(i["sur"]), "volver": "/tickets"}, follow_redirects=True)
    assert "Esa sede no es de las tuyas" in r.text
    # Volver a otro sitio: no.
    r = a.post("/sede-activa", data={"csrf": a.csrf, "sede": "", "volver": "//malo.es/x"})
    assert r.headers["location"] == "/inicio"


def test_reparto_y_avisos_por_sede(fabrica):
    t, i = _org(fabrica)
    tec_norte = fabrica.usuario(t, "tecnico", nombre="Aaron Norte", con_2fa=False)
    tec_sur = fabrica.usuario(t, "tecnico", nombre="Zoe Sur", con_2fa=False)
    coord_norte = fabrica.usuario(t, "coordinador", con_2fa=False)
    coord_sur = fabrica.usuario(t, "coordinador", con_2fa=False)
    _sedes_de(t, tec_norte, i["norte"])
    _sedes_de(t, tec_sur, i["sur"])
    _sedes_de(t, coord_norte, i["norte"])
    _sedes_de(t, coord_sur, i["sur"])
    with nueva_sesion(t.id) as db:
        g = Grupo(tenant_id=t.id, nombre="Soporte", reparto="carga")
        db.add(g)
        db.flush()
        db.add_all([GrupoMiembro(tenant_id=t.id, grupo_id=g.id, usuario_id=u.id) for u in (tec_norte, tec_sur)])
        db.commit()
        gid = g.id
    _, tid, _ = _ticket(t, i["coc"], "Va al sur", grupo_id=gid)
    with nueva_sesion(t.id) as db:
        assert db.get(Ticket, tid).asignado_id == tec_sur.id
    _ticket(t, i["rec"], "Sin asignar en el norte")
    with nueva_sesion(t.id) as db:
        avisados = set(db.execute(select(Notificacion.usuario_id).where(Notificacion.titulo.like("%sin asignar%"))).scalars())
    assert coord_norte.id in avisados and coord_sur.id not in avisados


def test_cambiar_sede_del_ticket_y_menu_de_asignar(web, fabrica):
    t, i = _org(fabrica)
    admin = fabrica.usuario(t, "admin", con_2fa=False)
    tec_sur = fabrica.usuario(t, "tecnico", nombre="Zoe Sur", con_2fa=False)
    _sedes_de(t, tec_sur, i["sur"])
    n, tid, _ = _ticket(t, i["rec"], "Mover")
    a = _entrar(web, admin, fabrica, host=HOST)
    ficha = a.get(f"/tickets/{n}").text
    assert f'action="/tickets/{n}/sede"' in ficha and "otra sede" in ficha  # Zoe atiende el sur, no el norte
    a.post(f"/tickets/{n}/sede", data={"csrf": a.csrf, "sede_id": str(i["sur"])})
    with nueva_sesion(t.id) as db:
        assert db.get(Ticket, tid).sede_id == i["sur"]
        assert db.execute(select(Mensaje).where(Mensaje.ticket_id == tid, Mensaje.cuerpo.like("Sede: Hotel Norte → Hotel Sur%"))).first()
    assert "otra sede" not in a.get(f"/tickets/{n}").text


def test_departamento_que_cambia_de_sede_se_lleva_lo_abierto(web, fabrica):
    t, i = _org(fabrica)
    admin = fabrica.usuario(t, "admin", con_2fa=False)
    _, abierto, _ = _ticket(t, i["rec"], "Abierto")
    _, cerrado, _ = _ticket(t, i["rec"], "Cerrado")
    with nueva_sesion(t.id) as db:
        db.get(Ticket, cerrado).estado = "cerrado"
        db.commit()
    eq, _ = _equipo(t, i["rec"], "PC recepción")
    a = _entrar(web, admin, fabrica, host=HOST)
    r = a.post(f"/empresas/{i['rec']}", data={"csrf": a.csrf, "nombre": "Recepción", "sede_id": str(i["sur"]), "activo": "1"}, follow_redirects=True)
    assert "Pasan a la sede nueva 1 ticket abierto y 1 equipo" in r.text
    with nueva_sesion(t.id) as db:
        assert db.get(Ticket, abierto).sede_id == i["sur"] and db.get(Ticket, cerrado).sede_id == i["norte"]
        assert db.get(Equipo, eq).sede_id == i["sur"]


def test_inventario_en_arbol_y_traslado_de_equipo(web, fabrica):
    t, i = _org(fabrica)
    admin = fabrica.usuario(t, "admin", con_2fa=False)
    eq, _ = _equipo(t, i["rec"], "Portátil de Ana", contacto_id=i["ana"])
    _equipo(t, i["rec"], "Impresora recepción")
    _equipo(t, i["coc"], "Tablet cocina")
    a = _entrar(web, admin, fabrica, host=HOST)
    inv = a.get("/inventario").text
    assert "Sedes y departamentos" in inv and f'value="s:{i["norte"]}"' in inv and f'value="p:{i["norte"]}:{i["rec"]}:{i["ana"]}"' in inv
    solo_ana = a.get(f"/inventario?nodo=p:{i['norte']}:{i['rec']}:{i['ana']}").text
    assert "Portátil de Ana" in solo_ana and "Impresora recepción" not in solo_ana and "Hotel Norte › Recepción › Ana Norte" in solo_ana
    sin_persona = a.get(f"/inventario?nodo=p:{i['norte']}:{i['rec']}:sin").text
    assert "Impresora recepción" in sin_persona and "Portátil de Ana" not in sin_persona
    sur = a.get(f"/inventario?nodo=s:{i['sur']}").text
    assert "Tablet cocina" in sur and "Portátil de Ana" not in sur
    assert a.get("/inventario?nodo=basura").status_code == 200
    # Traslado: a Luis (Cocina, Hotel Sur) → pasa a Cocina y a su sede.
    ficha = a.get(f"/equipos/{eq}").text
    assert "En la organización" in ficha and "Trasladar o reasignar" in ficha
    r = a.post(f"/equipos/{eq}/traslado", data={"csrf": a.csrf, "contacto_id": str(i["luis"]), "empresa_id": str(i["rec"]), "sede_id": ""},
               follow_redirects=True)
    assert "Equipo trasladado" in r.text
    with nueva_sesion(t.id) as db:
        e = db.get(Equipo, eq)
        assert (e.empresa_id, e.sede_id, e.contacto_id) == (i["coc"], i["sur"], i["luis"])
        textos = [x.texto for x in db.execute(select(EquipoEvento).where(EquipoEvento.equipo_id == eq)).scalars()]
    assert "Trasladado: Hotel Norte › Recepción → Hotel Sur › Cocina" in textos and "Ahora lo usa Luis Sur" in textos


def test_sedes_de_cada_persona_y_ficha_de_sede(web, fabrica):
    t, i = _org(fabrica)
    admin = fabrica.usuario(t, "admin", con_2fa=False)
    tec = fabrica.usuario(t, "tecnico", nombre="Tecla", con_2fa=False)
    a = _entrar(web, admin, fabrica, host=HOST)
    assert ">Todas<" in a.get("/admin/usuarios").text
    assert "Sedes de Tecla" in a.get(f"/admin/usuarios/{tec.id}/sedes").text
    a.post(f"/admin/usuarios/{tec.id}", data={"csrf": a.csrf, "accion": "sedes", "sedes": [str(i["sur"])]})
    with nueva_sesion(t.id) as db:
        assert set(db.execute(select(UsuarioSede.sede_id).where(UsuarioSede.usuario_id == tec.id)).scalars()) == {i["sur"]}
    # El administrador no tiene sedes.
    a.post(f"/admin/usuarios/{admin.id}", data={"csrf": a.csrf, "accion": "sedes", "sedes": [str(i["sur"])]})
    with nueva_sesion(t.id) as db:
        assert not db.execute(select(UsuarioSede).where(UsuarioSede.usuario_id == admin.id)).first()
    ficha = a.get(f"/sedes/{i['sur']}").text
    assert "Cocina" in ficha and "Tecla" in ficha and "Trabajar en esta sede" in ficha
    # Desde la ficha: Tecla pasa al norte (y deja el sur).
    a.post(f"/sedes/{i['norte']}/equipo", data={"csrf": a.csrf, "personas": [str(tec.id)]})
    a.post(f"/sedes/{i['sur']}/equipo", data={"csrf": a.csrf})
    with nueva_sesion(t.id) as db:
        assert set(db.execute(select(UsuarioSede.sede_id).where(UsuarioSede.usuario_id == tec.id)).scalars()) == {i["norte"]}
    assert "Equipo IT" in a.get("/empresas").text


def test_estadisticas_por_sede_elegida(web, fabrica):
    t, i = _org(fabrica)
    admin = fabrica.usuario(t, "admin", con_2fa=False)
    _ticket(t, i["rec"], "Uno")
    _ticket(t, i["rec"], "Dos")
    _ticket(t, i["coc"], "Tres")
    a = _entrar(web, admin, fabrica, host=HOST)
    from app.contexto import Sesion
    from app.rutas.estadisticas import calcular
    from app.servicios import tiempo
    with nueva_sesion(t.id) as db:
        ten, u = db.get(type(t), t.id), db.get(Usuario, admin.id)
        hoy = tiempo.hoy_local(ten)
        todo = calcular(Sesion(usuario=u, tenant=ten, db=db, ip=None, extra={"web": True}), hoy, hoy)
        u.preferencias = {"sede_vista": str(i["norte"])}
        norte = calcular(Sesion(usuario=u, tenant=ten, db=db, ip=None, extra={"web": True}), hoy, hoy)
    assert todo["creados"] == 3 and norte["creados"] == 2
    assert {x["nombre"]: x["creados"] for x in todo["por_sede"]} == {"Hotel Norte": 2, "Hotel Sur": 1}
    assert a.get("/estadisticas").status_code == 200
