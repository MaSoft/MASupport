"""0.21.0 (peticiones del usuario, 19/10/2026): IA por rol con excepciones por persona, cierre de sesión por inactividad,
Ajustes (probar la IA dentro de su cuadro, barra de guardar), agenda del equipo por meses, «Artículos» en Pedidos, vistas de
Tickets y atajos de la Auditoría."""

import re
import time

import jwt
from sqlalchemy import select

from app.bd import nueva_sesion
from app.config import ajustes
from app.modelos import Cita, Tenant, Ticket, Usuario
from app.seguridad.sesiones import crear_token
from app.servicios import ia
from tests.test_pantallas import _ok, demo, entrar  # noqa: F401


def _usuario(tid, email):
    with nueva_sesion(tid) as db:
        return db.execute(select(Usuario).where(Usuario.email == email)).scalar_one()


def _ajustes(tid, **valores):
    with nueva_sesion(tid) as db:
        t = db.get(Tenant, tid)
        t.ajustes = {**(t.ajustes or {}), **valores}
        db.commit()


def test_ia_por_rol_y_excepciones(web, demo):  # noqa: F811
    _ajustes(demo, ia_activa=True, ia_clave_cifrada="", ia_proveedor="compatible", ia_endpoint="https://ia.ejemplo", ia_modelo="m")
    with nueva_sesion(demo) as db:
        t = db.get(Tenant, demo)
        ana = db.execute(select(Usuario).where(Usuario.email == "ana@demo.es")).scalar_one()
        rosa = db.execute(select(Usuario).where(Usuario.email == "administracion@demo.es")).scalar_one()
        assert ia.puede_usar(t, ana) and not ia.puede_usar(t, rosa)  # de partida, todo el personal de tickets

    admin = entrar(web, "admin@demo.es")
    pagina = _ok(admin, "/admin/ajustes").text
    # El botón de probar va dentro del cuadro de la IA (formulario aparte enlazado con form=) y Guardar en su barra.
    cuadro = pagina[pagina.index('id="ia"'):pagina.index('class="barra-guardar"')]
    assert 'form="probar-ia"' in cuadro and 'name="ia_roles"' in cuadro
    assert '<form id="probar-ia" method="post" action="/admin/ia/probar">' in pagina

    # Solo coordinación y administración del sistema: los técnicos dejan de poder usarla.
    datos = {k: v for k, v in re.findall(r'name="([a-z_]+)" (?:type="(?:number|text|password)" )?value="([^"]*)"', pagina)}
    datos.update({"csrf": admin.csrf, "ia_activa": "1", "ia_proveedor": "compatible", "ia_endpoint": "https://ia.ejemplo", "ia_modelo": "m",
                  "zona_horaria": "Atlantic/Canary", "color": "#1a3a5c"})
    r = admin.post("/admin/ajustes", data={**datos, "ia_roles": ["admin", "coordinador"]})
    assert r.status_code == 303
    with nueva_sesion(demo) as db:
        t = db.get(Tenant, demo)
        assert t.ajustes["ia_roles"] == ["admin", "coordinador"]
        ana = db.execute(select(Usuario).where(Usuario.email == "ana@demo.es")).scalar_one()
        assert not ia.puede_usar(t, ana)
        with __import__("pytest").raises(ia.ErrorIA, match="No tienes permiso"):
            ia.llamar(db, t, "prueba", "s", "t", usuario=ana)

    # Excepción para Ana: permitir siempre (desde Equipo).
    equipo = _ok(admin, "/admin/usuarios").text
    assert "Según su rol (no)" in equipo and "Permitir siempre" in equipo
    assert admin.post(f"/admin/usuarios/{ana.id}", data={"csrf": admin.csrf, "accion": "ia", "ia": "si"}).status_code == 303
    with nueva_sesion(demo) as db:
        t = db.get(Tenant, demo)
        ana = db.get(Usuario, ana.id)
        assert ana.ia == "si" and ia.puede_usar(t, ana)
    # Y denegar siempre a la coordinadora aunque su rol pueda.
    laura = _usuario(demo, "coordinacion@demo.es")
    admin.post(f"/admin/usuarios/{laura.id}", data={"csrf": admin.csrf, "accion": "ia", "ia": "no"})
    with nueva_sesion(demo) as db:
        assert not ia.puede_usar(db.get(Tenant, demo), db.get(Usuario, laura.id))
    # En la ficha del ticket, sin permiso no hay botones de IA (el servidor también la niega: arriba).
    coord = entrar(web, "coordinacion@demo.es")
    with nueva_sesion(demo) as db:
        n = db.execute(select(Ticket.numero)).scalars().first()
    ficha = _ok(coord, f"/tickets/{n}").text
    assert "Analizar con IA" not in ficha and "No tienes permiso para usar el asistente de IA" in ficha
    assert "Analizar con IA" in _ok(entrar(web, "ana@demo.es"), f"/tickets/{n}").text


def _token(u, act):
    return crear_token("usuario", u.id, u.tenant_id, 600, act=act)


def test_cierre_por_inactividad(web, demo):  # noqa: F811
    ana = _usuario(demo, "ana@demo.es")
    c = entrar(web, "ana@demo.es")
    pagina = _ok(c, "/inicio").text
    assert '<meta name="inactividad" content="1800,60">' in pagina  # 30 min y aviso 1 min (valores de partida)

    # Más del tiempo sin actividad: el servidor la da por cerrada y lo explica en el acceso.
    c.cookies.set("mas_sesion", _token(ana, int(time.time()) - 31 * 60 - 130))
    r = c.get("/inicio")
    assert r.status_code == 303 and "inactividad=1" in r.headers["location"]
    assert "Se ha cerrado la sesión por inactividad" in c.get(r.headers["location"]).text

    # Dentro del tiempo: cada petición de la persona renueva la actividad (como mucho una vez por minuto)…
    viejo = int(time.time()) - 10 * 60
    c.cookies.set("mas_sesion", _token(ana, viejo))
    r = c.get("/inicio")
    assert r.status_code == 200
    nuevo = re.search(r"mas_sesion=([^;]+)", r.headers.get("set-cookie", "")).group(1)
    assert jwt.decode(nuevo, ajustes().jwt_secret_key, algorithms=["HS256"])["act"] > viejo
    # … pero no los refrescos automáticos de la página.
    c.cookies.set("mas_sesion", _token(ana, viejo))
    r = c.get("/tiempo/cronometros", headers={"X-Sondeo": "1"})
    assert r.status_code == 200 and "mas_sesion=" not in r.headers.get("set-cookie", "")
    # El latido de la página (escribiendo sin cambiar de página) también la renueva.
    r = c.get("/sesion/actividad")
    assert r.status_code == 204 and "mas_sesion=" in r.headers.get("set-cookie", "")
    # Salir por inactividad (lo hace la página al llegar al tiempo).
    r = c.post("/salir", data={"csrf": c.csrf, "motivo": "inactividad"})
    assert r.status_code == 303 and r.headers["location"] == "/login?inactividad=1"

    # Clientes con su propio tiempo; 0 = no se cierra.
    _ajustes(demo, inactividad_minutos=0, inactividad_clientes_minutos=15, inactividad_clientes_aviso_minutos=2)
    c = entrar(web, "ana@demo.es")
    assert 'name="inactividad"' not in _ok(c, "/inicio").text
    c.cookies.set("mas_sesion", _token(ana, int(time.time()) - 5 * 3600))
    assert _ok(c, "/inicio")
    with nueva_sesion(demo) as db:
        cliente = db.execute(select(Usuario).where(Usuario.rol == "cliente")).scalars().first()
    p = entrar(web, cliente.email)
    assert '<meta name="inactividad" content="900,120">' in _ok(p, "/portal").text


def test_agenda_equipo_por_meses(web, demo):  # noqa: F811
    coord = entrar(web, "coordinacion@demo.es")
    ana = _usuario(demo, "ana@demo.es")
    with nueva_sesion(demo) as db:
        cita = db.execute(select(Cita).where(Cita.usuario_id == ana.id)).scalars().first()
        dia = cita.inicio.date().isoformat()
    mes = _ok(coord, f"/agenda/equipo?vista=mes&dia={dia}").text
    assert "agenda-mes" in mes and cita.titulo in mes and ">Ana</strong>" in mes
    # Se recuerda la vista y se puede ver solo un técnico.
    assert "agenda-mes" in _ok(coord, "/agenda/equipo").text
    solo = _ok(coord, f"/agenda/equipo?vista=mes&dia={dia}&tecnico={ana.id}").text
    assert cita.titulo in solo and ">Ana</strong>" not in solo
    assert "rejilla-n" in _ok(coord, f"/agenda/equipo?vista=dia&dia={dia}").text
    # Un técnico no entra.
    assert entrar(web, "ana@demo.es").get("/agenda/equipo?vista=mes").status_code == 403


def test_pedidos_tickets_y_auditoria(web, demo):  # noqa: F811
    admin = entrar(web, "admin@demo.es")
    pedidos = _ok(admin, "/pedidos?estado=todos").text
    assert ">Artículos</th>" in pedidos and ">Qué</th>" not in pedidos and 'class="corte"' in pedidos

    lista = _ok(admin, "/tickets").text
    opciones = re.findall(r'<option value="(\w+)"', lista[lista.index('name="vista"'):lista.index("</select>", lista.index('name="vista"'))])
    assert opciones[:4] == ["todos", "mios", "mios_sin", "abiertos"] and "Sin filtros (todos)" in lista and ">Vista rápida<" in lista

    # «Abiertos + sin asignar» = mis abiertos + los de nadie (no los de otros técnicos).
    coord = _usuario(demo, "coordinacion@demo.es")
    with nueva_sesion(demo) as db:
        ts = db.execute(select(Ticket).where(Ticket.estado.in_(("nuevo", "abierto")))).scalars().all()
        mio, libre, ajeno = ts[0], ts[1], ts[2]
        mio.asignado_id, libre.asignado_id = coord.id, None
        ajeno.asignado_id = _usuario(demo, "ana@demo.es").id
        nums = (mio.numero, libre.numero, ajeno.numero)
        db.commit()
    c = entrar(web, "coordinacion@demo.es")
    vista = {int(n) for n in re.findall(r'href="/tickets/(\d+)"', _ok(c, "/tickets?vista=abiertos").text)}
    assert nums[0] in vista and nums[1] in vista and nums[2] not in vista
    assert nums[2] in {int(n) for n in re.findall(r'href="/tickets/(\d+)"', _ok(c, "/tickets?vista=todos").text)}

    aud = _ok(admin, "/admin/auditoria").text
    for nombre in ("Ayer", "Hoy", "Últimos 3 días", "Última semana", "Último mes"):
        assert f">{nombre}</a>" in aud
    assert "registros" in _ok(admin, "/admin/auditoria?desde=2026-01-01&hasta=2026-12-31").text


def test_demo_conserva_cuentas_y_diez_dias(fabrica, monkeypatch, capsys):
    """La demo nueva: diez días de actividad con fecha y hora y, al recargar sin borrar cuentas, cada una sigue igual."""
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import func

    from app.bd import fijar_tenant
    from app.modelos import ArticuloConocimiento, Asistencia, Auditoria, Mensaje
    from app.seguridad.cifrado import cifrar
    from scripts import reiniciar_demo as rd
    t = fabrica.empresa(nombre="Masoft Pruebas", host="soporte.demo.test")
    fabrica.usuario(t, "admin", email="admin@masoft.es")
    monkeypatch.setattr("builtins.input", lambda _texto="": "Masoft Pruebas")
    rd.ejecutar(t.id, "soporte.demo.test", conservar_usuarios=False)
    with nueva_sesion(t.id) as db:
        fijar_tenant(db, t.id)
        antes = {u.email: (u.id, u.password_hash) for u in db.execute(select(Usuario)).scalars()}
        laura = db.execute(select(Usuario).where(Usuario.email == "prueba2@masoft.es")).scalar_one()
        laura.totp_secreto, laura.totp_activo = cifrar("JBSWY3DPEHPK3PXP", "totp"), True
        db.commit()
        ahora = datetime.now(timezone.utc)
        dias = {d for (d,) in db.execute(select(func.date(Ticket.creado)))}
        assert len(dias) >= 8 and db.execute(select(func.count()).select_from(Ticket)).scalar() >= 50
        assert not db.execute(select(Ticket).where(Ticket.creado > ahora)).first()
        assert not db.execute(select(Mensaje).where(Mensaje.creado > ahora)).first()
        assert db.execute(select(Ticket).where(Ticket.estado == "cerrado")).first() and db.execute(select(Ticket).where(Ticket.satisfaccion.is_not(None))).first()
        assert db.execute(select(Asistencia).where(Asistencia.firma_ruta.is_not(None), Asistencia.estado == "validada")).first()
        assert db.execute(select(ArticuloConocimiento).where(ArticuloConocimiento.origen == "ticket", ArticuloConocimiento.publico.is_(True))).first()
        assert db.execute(select(ArticuloConocimiento).where(ArticuloConocimiento.origen == "ticket", ArticuloConocimiento.publico.is_(False))).first()
        assert len({d for (d,) in db.execute(select(func.date(Auditoria.creado)).where(Auditoria.accion == "acceso"))}) >= 6
        assert db.execute(select(Cita).where(Cita.inicio > ahora + timedelta(days=7))).first()  # agenda de las próximas semanas
    capsys.readouterr()

    rd.ejecutar(t.id, "soporte.demo.test", conservar_usuarios=True)
    salida = capsys.readouterr().out
    assert "(sin cambios)" in salida and "CONSERVAN" in salida
    with nueva_sesion(t.id) as db:
        fijar_tenant(db, t.id)
        despues = {u.email: (u.id, u.password_hash) for u in db.execute(select(Usuario)).scalars()}
        assert despues == antes  # mismas cuentas, mismos identificadores y contraseñas
        assert db.execute(select(Usuario).where(Usuario.email == "prueba2@masoft.es")).scalar_one().totp_activo
        cliente = db.execute(select(Usuario).where(Usuario.email == "prueba10@masoft.es")).scalar_one()
        assert cliente.contacto_id is not None  # vuelve a estar unido a su contacto nuevo
        assert db.execute(select(Usuario).where(Usuario.email == "prueba12@masoft.es")).scalar_one().empresa_id is not None


def test_cargar_demo_en_empresa_nueva_it_interno(monkeypatch, capsys):
    """Opción 0: crear una empresa nueva de IT interno con su dominio y cargarle la demo de su tipo."""
    from app.bd import fijar_tenant
    from app.modelos import Dominio, Sede
    from scripts import cargar_demo
    respuestas = iter(["0", "Cadena Demo", "cadena", "2"])  # 0.22.1: una palabra, como el alta de /plataforma
    monkeypatch.setattr("builtins.input", lambda _texto="": next(respuestas))
    cargar_demo.main()
    salida = capsys.readouterr().out
    assert "Empresa «Cadena Demo» creada (IT interno): entra por https://cadena.plataforma.test" in salida
    assert "Empleado con portal" in salida
    with nueva_sesion() as db:
        d = db.execute(select(Dominio).where(Dominio.host == "cadena.plataforma.test")).scalar_one()
        assert d.verificado
        tid = d.tenant_id
    with nueva_sesion(tid) as db:
        fijar_tenant(db, tid)
        assert db.get(Tenant, tid).tipo == "it_interno" and db.execute(select(Sede)).first()
        assert db.execute(select(Usuario).where(Usuario.email == "prueba1@masoft.es")).scalar_one().rol == "admin"
        assert db.execute(select(Ticket)).first()


def test_sesion_anterior_sin_marca_de_actividad(web, demo):  # noqa: F811
    """Al subir la 0.21.0, quien ya tenía la sesión abierta (token sin «act») no es expulsado: se le pone la marca."""
    import datetime as _dt
    ana = _usuario(demo, "ana@demo.es")
    c = entrar(web, "ana@demo.es")
    viejo = jwt.encode({"tipo": "usuario", "sub": str(ana.id), "tid": str(ana.tenant_id),
                        "iat": int(time.time()) - 3 * 3600, "exp": _dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(hours=5)},
                       ajustes().jwt_secret_key, algorithm="HS256")
    c.cookies.set("mas_sesion", viejo)
    r = c.get("/inicio")
    assert r.status_code == 200
    nuevo = re.search(r"mas_sesion=([^;]+)", r.headers.get("set-cookie", "")).group(1)
    assert "act" in jwt.decode(nuevo, ajustes().jwt_secret_key, algorithms=["HS256"])
