"""0.15.3: Cronómetros con lo trabajado hoy, lo guardado hoy y el total del ticket; el equipo por jerarquía, con búsqueda y
filtros. Al detener uno, su tiempo pasa al ticket y el siguiente empieza de cero."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import Cronometro, Grupo, GrupoMiembro, RegistroTiempo, Tenant, Ticket, Usuario
from app.servicios import tiempo
from tests.test_cierre import _base
from tests.test_it import _entrar
from tests.test_pantallas import _ok


def test_cronometros_por_jerarquia(web, fabrica):
    t, tec, coord, n = _base(fabrica)
    admin = fabrica.usuario(t, "admin", nombre="Admin Uno")
    sup = fabrica.usuario(t, "supervisor", nombre="Super Uno")
    otro_tec = fabrica.usuario(t, "tecnico", nombre="Tecnico Ajeno")
    with nueva_sesion(t.id) as db:
        ten = db.get(Tenant, t.id)
        g = Grupo(tenant_id=t.id, nombre="Sistemas", reparto="manual")
        db.add(g)
        db.flush()
        db.add_all([GrupoMiembro(tenant_id=t.id, grupo_id=g.id, usuario_id=sup.id, supervisa=True),
                    GrupoMiembro(tenant_id=t.id, grupo_id=g.id, usuario_id=tec.id, supervisa=False)])
        tk = db.execute(select(Ticket)).scalar_one()
        tk.asunto = "Servidor de correo caído"
        # La técnica trabajó 40 min esta mañana (ya detenido) y ahora tiene un cronómetro en marcha que empieza de cero.
        ahora = datetime.now(timezone.utc)
        db.add(RegistroTiempo(tenant_id=t.id, ticket_id=tk.id, usuario_id=tec.id, inicio=ahora - timedelta(minutes=50),
                              fin=ahora - timedelta(minutes=10), minutos=40, origen="cronometro"))
        db.add(RegistroTiempo(tenant_id=t.id, ticket_id=tk.id, usuario_id=otro_tec.id, inicio=ahora - timedelta(days=3),
                              fin=ahora - timedelta(days=3) + timedelta(minutes=20), minutos=20, origen="manual"))
        tiempo.iniciar(db, ten, db.get(Usuario, tec.id), tk)
        # El técnico ajeno (fuera del grupo del supervisor) también trabajó hoy.
        db.add(RegistroTiempo(tenant_id=t.id, ticket_id=tk.id, usuario_id=otro_tec.id, inicio=ahora - timedelta(minutes=30),
                              fin=ahora - timedelta(minutes=15), minutos=15, origen="cronometro"))
        db.commit()
        crono = db.execute(select(Cronometro).where(Cronometro.usuario_id == tec.id)).scalar_one()
        assert crono.acumulado_seg in (0, None)  # empieza de cero

    # La técnica: solo lo suyo, con lo guardado hoy y el total del ticket (de todos, también de otros días).
    from app.web import duracion
    with nueva_sesion(t.id) as db:
        ten = db.get(Tenant, t.id)
        a0, b0 = tiempo.limites_dia(ten, tiempo.hoy_local(ten))
        regs = db.execute(select(RegistroTiempo).where(RegistroTiempo.ticket_id == tk.id)).scalars().all()
        hoy_tec = sum(r.minutos for r in regs if r.usuario_id == tec.id and a0 <= r.inicio < b0)
        total = sum(r.minutos for r in regs)
    c = _entrar(web, tec, fabrica)
    pagina = _ok(c, "/tiempo/cronometros").text
    assert f'data-valor="{hoy_tec}">{duracion(hoy_tec)}<' in pagina and f'data-valor="{total}">{duracion(total)}<' in pagina
    assert "En marcha" in pagina and 'data-base="0"' in pagina and "Tecnico Ajeno" not in pagina
    # Supervisor: él y los técnicos de su grupo; no el técnico de fuera.
    s = _entrar(web, sup, fabrica)
    pagina = _ok(s, "/tiempo/cronometros").text
    assert "Técnica Uno" in pagina and "Tecnico Ajeno" not in pagina
    # Coordinación: supervisores y técnicos (los dos técnicos), no el administrador.
    co = _entrar(web, coord, fabrica)
    pagina = _ok(co, "/tiempo/cronometros").text
    assert "Técnica Uno" in pagina and "Tecnico Ajeno" in pagina and "Admin Uno · " not in pagina
    # Filtros: por estado, por persona y búsqueda.
    assert "Tecnico Ajeno" not in _ok(co, "/tiempo/cronometros?estado=en_marcha").text.split("<tbody>")[1]
    assert "Técnica Uno" not in _ok(co, f"/tiempo/cronometros?persona={otro_tec.id}").text.split("<tbody>")[1]
    assert "Nada coincide" in _ok(co, "/tiempo/cronometros?q=impresora").text
    assert "Servidor de correo" in _ok(co, "/tiempo/cronometros?q=correo").text
    # El administrador ve a todo el equipo en su selector.
    a = _entrar(web, admin, fabrica)
    assert "Super Uno · Supervisor" in _ok(a, "/tiempo/cronometros").text
