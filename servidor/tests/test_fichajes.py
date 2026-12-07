"""Control horario: fichar entrada/pausa/salida (las pausas no cuentan), registro que no se puede alterar, cadena de
huellas, correcciones con aprobación de la otra parte, avisos, pantallas, exportación, Inspección y API móvil."""

import re
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, text

from app.bd import nueva_sesion
from app.modelos import Auditoria, CorreccionFichaje, Fichaje, Notificacion, Tenant, Ticket, Usuario
from app.servicios import fichajes as fsvc
from tests.test_pantallas import HOST, _ok, demo, entrar  # noqa: F401


def _ten(db, t):
    return db.get(Tenant, t.id)


def test_jornada_pausas_y_estados(fabrica):
    t = fabrica.empresa()
    u = fabrica.usuario(t, "tecnico")
    with nueva_sesion(t.id) as db:
        ten, yo = _ten(db, t), db.get(Usuario, u.id)
        assert fsvc.estado(db, ten, yo)["estado"] == "fuera"
        with pytest.raises(fsvc.ErrorFichaje):
            fsvc.registrar(db, ten, yo, "pausa")
        ahora = datetime.now(timezone.utc)
        # Entrada hace 5 h, pausa de 1 h, sigue trabajando: 4 h trabajadas (la pausa no cuenta).
        fsvc._insertar(db, ten, yo, "entrada", ahora - timedelta(hours=5), "web")
        fsvc._insertar(db, ten, yo, "pausa", ahora - timedelta(hours=3), "web")
        fsvc._insertar(db, ten, yo, "reanudar", ahora - timedelta(hours=2), "web")
        e = fsvc.estado(db, ten, yo)
        assert e["estado"] == "trabajando" and abs(e["trabajado_seg"] - 4 * 3600) < 60
        with pytest.raises(fsvc.ErrorFichaje):
            fsvc.registrar(db, ten, yo, "entrada")
        fsvc.registrar(db, ten, yo, "salida")
        js = fsvc.jornadas(db, ten, yo.id, fsvc.date_local(ten) - timedelta(days=1), fsvc.date_local(ten))
        assert len(js) == 1 and not js[0]["abierta"] and abs(js[0]["pausa_seg"] - 3600) < 60
        assert fsvc.estado(db, ten, yo)["estado"] == "fuera"
        assert fsvc.verificar_cadena(db, t.id, yo.id)
        db.commit()
        # Ni la aplicación puede cambiar ni borrar un fichaje (lo impide la base de datos).
        with pytest.raises(Exception, match="permission denied|no se puede modificar"):
            db.execute(text("update fichajes set momento = now()"))
        db.rollback()
        with pytest.raises(Exception):
            db.execute(text("delete from fichajes"))
        db.rollback()
    # Si alguien con acceso total a la base de datos lo altera, la cadena lo delata.
    from tests.conftest import SUPER
    from sqlalchemy import create_engine
    with create_engine(SUPER).begin() as c:
        c.execute(text("alter table fichajes disable trigger fichajes_inalterables"))
        c.execute(text("update fichajes set momento = momento - interval '1 hour' where tipo = 'salida'"))
        c.execute(text("alter table fichajes enable trigger fichajes_inalterables"))
    with nueva_sesion(t.id) as db:
        assert not fsvc.verificar_cadena(db, t.id, u.id)


def test_correcciones_con_aprobacion_de_la_otra_parte(fabrica):
    t = fabrica.empresa()
    u = fabrica.usuario(t, "tecnico")
    coord = fabrica.usuario(t, "coordinador")
    with nueva_sesion(t.id) as db:
        ten, yo, jefa = _ten(db, t), db.get(Usuario, u.id), db.get(Usuario, coord.id)
        ent = fsvc._insertar(db, ten, yo, "entrada", datetime.now(timezone.utc) - timedelta(days=1, hours=8), "web")
        # Olvidó la salida: la pide; no se la puede aprobar ella misma.
        c = fsvc.solicitar(db, ten, yo, yo, "anadir", "Salí a las 17:00 y olvidé fichar", tipo="salida",
                           momento=ent.momento + timedelta(hours=8))
        assert not fsvc.puede_resolver(c, yo) and fsvc.puede_resolver(c, jefa)
        with pytest.raises(fsvc.ErrorFichaje):
            fsvc.resolver(db, ten, c, yo, True)
        f = fsvc.resolver(db, ten, c, jefa, True, "Correcto")
        assert f.origen == "correccion" and c.estado == "aprobada"
        js = fsvc.jornadas(db, ten, yo.id, fsvc.date_local(ten, ent.momento), fsvc.date_local(ten, ent.momento))
        assert js[0]["salida"] is not None and abs(js[0]["trabajado_seg"] - 8 * 3600) < 60
        # Coordinación propone anular un fichaje: lo acepta la persona, no coordinación.
        c2 = fsvc.solicitar(db, ten, jefa, yo, "anular", "Entrada duplicada por error", fichaje_id=ent.id)
        assert fsvc.puede_resolver(c2, yo) and not fsvc.puede_resolver(c2, jefa)
        fsvc.resolver(db, ten, c2, yo, True)
        assert ent.id not in {e.id for e in fsvc.eventos(db, t.id, yo.id)}
        # El original sigue ahí (se anula, no se borra).
        assert db.get(Fichaje, ent.id) is not None
        with pytest.raises(fsvc.ErrorFichaje):
            fsvc.solicitar(db, ten, yo, yo, "anadir", "x", tipo="salida", momento=datetime.now(timezone.utc))
        assert db.execute(select(Notificacion).where(Notificacion.usuario_id == jefa.id)).scalars().first()


def test_salida_olvidada_no_cuenta_horas_inventadas(fabrica):
    t = fabrica.empresa()
    u = fabrica.usuario(t, "tecnico")
    with nueva_sesion(t.id) as db:
        ten, yo = _ten(db, t), db.get(Usuario, u.id)
        hace3 = datetime.now(timezone.utc) - timedelta(days=3)
        fsvc._insertar(db, ten, yo, "entrada", hace3, "web")
        fsvc._insertar(db, ten, yo, "pausa", hace3 + timedelta(hours=4), "web")
        fsvc._insertar(db, ten, yo, "reanudar", hace3 + timedelta(hours=5), "web")
        # Olvidó la salida; al día siguiente vuelve a entrar y sale.
        fsvc._insertar(db, ten, yo, "entrada", hace3 + timedelta(days=1), "web")
        fsvc._insertar(db, ten, yo, "salida", hace3 + timedelta(days=1, hours=8), "web")
        # Y la última jornada también sin salida, de hace 2 días.
        fsvc._insertar(db, ten, yo, "entrada", hace3 + timedelta(days=2), "web")
        js = fsvc.jornadas(db, ten, yo.id, fsvc.date_local(ten) - timedelta(days=5), fsvc.date_local(ten))
        assert [j["trabajado_seg"] // 3600 for j in js] == [4, 8, 0]
        assert "Sin salida registrada" in js[0]["incidencias"] and "Sin salida registrada" in js[2]["incidencias"]
        assert "Más de 6 h seguidas sin pausa" not in js[0]["incidencias"]


def test_jornada_abierta_avisa_y_no_se_cierra_sola(fabrica):
    t = fabrica.empresa()
    u = fabrica.usuario(t, "tecnico")
    fabrica.usuario(t, "coordinador")
    with nueva_sesion(t.id) as db:
        ten, yo = _ten(db, t), db.get(Usuario, u.id)
        fsvc._insertar(db, ten, yo, "entrada", datetime.now(timezone.utc) - timedelta(hours=11), "web")
        assert fsvc.revisar_abiertas(db, ten) == 1 and fsvc.revisar_abiertas(db, ten) == 0
        assert fsvc.estado(db, ten, yo)["estado"] == "trabajando"
        assert db.execute(select(Notificacion).where(Notificacion.titulo == "¿Sigues trabajando?")).scalars().first()
        # Quien no es trabajador (socio, autónomo) o no es personal propio no ficha.
        yo.registra_jornada = False
        assert not fsvc.aplica(ten, yo)
        assert fsvc.purgar(db) == 0


def test_pantallas_de_control_horario(web, demo):  # noqa: F811
    ana = entrar(web, "ana@demo.es")
    r = _ok(ana, "/inicio")
    assert "Todavía no has fichado hoy" in r.text and "Sin fichar" in r.text
    # «Ahora no» del día: no vuelve a preguntar (la barra sigue avisando).
    ana.cookies.set("fichaje_omitido", re.search(r'data-dia="([\d-]+)"', r.text).group(1))
    r = _ok(ana, "/inicio")
    assert "Todavía no has fichado hoy" not in r.text and "Sin fichar" in r.text
    with nueva_sesion(demo) as db:
        numero = db.execute(select(Ticket.numero).join(Usuario, Usuario.id == Ticket.asignado_id).where(Usuario.email == "ana@demo.es")).scalars().first()
    r = ana.post(f"/tickets/{numero}/cronometro", data={"csrf": ana.csrf}, follow_redirects=True)
    assert "Usuario sin fichar" in r.text
    assert ana.post("/fichaje/entrada", data={"csrf": ana.csrf}).status_code == 303
    r = _ok(ana, "/control-horario")
    assert "Trabajando" in r.text and "Registro íntegro" in r.text
    assert ana.post("/fichaje/pausa", data={"csrf": ana.csrf, "motivo": "Comida"}).status_code == 303
    r = ana.post(f"/tickets/{numero}/responder", data={"csrf": ana.csrf, "cuerpo": "Revisado", "tipo": "interno"}, follow_redirects=True)
    assert "fichaje en pausa" in r.text
    assert ana.post("/fichaje/reanudar", data={"csrf": ana.csrf}).status_code == 303
    assert ana.post("/fichaje/salida", data={"csrf": ana.csrf}).status_code == 303
    pdf = ana.get("/control-horario/mes.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert ana.get("/control-horario/equipo").status_code == 403
    r = ana.post("/control-horario/correcciones", data={"csrf": ana.csrf, "accion": "anadir", "tipo": "entrada",
                                                         "fecha": (datetime.now() - timedelta(days=2)).date().isoformat(), "hora": "08:00",
                                                         "motivo": "Olvidé fichar la entrada"}, follow_redirects=True)
    assert "Corrección enviada" in r.text
    coord = entrar(web, "coordinacion@demo.es")
    r = _ok(coord, "/control-horario/equipo")
    assert "Ana" in r.text and "Olvidé fichar la entrada" in r.text
    with nueva_sesion(demo) as db:
        cid = db.execute(select(CorreccionFichaje.id).where(CorreccionFichaje.motivo == "Olvidé fichar la entrada")).scalar_one()
        ana_id = db.execute(select(Usuario.id).where(Usuario.email == "ana@demo.es")).scalar_one()
    assert coord.post(f"/control-horario/correcciones/{cid}/aprobar", data={"csrf": coord.csrf}).status_code == 303
    _ok(coord, f"/control-horario/equipo?usuario={ana_id}")
    x = coord.get("/control-horario/exportar.xlsx")
    assert x.status_code == 200 and x.content[:2] == b"PK"
    # Enlace para la Inspección (solo el administrador), de solo lectura y registrado.
    assert coord.post("/control-horario/inspeccion", data={"csrf": coord.csrf}).status_code == 403
    adm = entrar(web, "admin@demo.es")
    r = adm.post("/control-horario/inspeccion", data={"csrf": adm.csrf}, headers={"hx-request": "true"})
    ruta = re.search(r'value="http://demo\.test(/registro-jornada/[^"]+)"', r.text).group(1)
    publico = web(HOST)
    r = publico.get(ruta)
    assert r.status_code == 200 and "Registro diario de jornada" in r.text and "Ana" in r.text
    assert publico.get(ruta + "/exportar.xlsx").content[:2] == b"PK"
    assert publico.get("/registro-jornada/falso").status_code == 404
    with nueva_sesion(demo) as db:
        assert db.execute(select(Auditoria).where(Auditoria.accion == "fichajes_consulta_inspeccion")).scalars().first()
    # Se puede quitar a quien no es trabajador.
    assert adm.post(f"/admin/usuarios/{ana_id}", data={"csrf": adm.csrf, "accion": "jornada"}).status_code == 303
    assert "Sin fichar" not in _ok(ana, "/inicio").text


def test_api_movil_fichaje_y_varios_cronometros(web, fabrica):
    from tests.test_api import _token
    from app.servicios import tickets as svc
    t = fabrica.empresa()
    u = fabrica.usuario(t, "tecnico")
    with nueva_sesion(t.id) as db:
        ten = db.get(Tenant, t.id)
        nums = [svc.crear_ticket(db, ten, asunto=f"T{i}", cuerpo="", origen="manual", asignado=db.get(Usuario, u.id)).numero for i in range(3)]
        db.commit()
    c, cab = _token(web, t, u, fabrica)
    yo = c.get("/api/v1/yo", headers=cab).json()
    assert yo["fichaje"]["aplica"] and yo["fichaje"]["estado"] == "fuera" and yo["max_cronometros"] == 2
    hace = (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat()
    r = c.post("/api/v1/fichaje", json={"accion": "entrada", "momento": hace}, headers=cab | {"Idempotency-Key": "f-1"})
    assert r.json()["ok"] and r.json()["fichaje"]["estado"] == "trabajando"
    # Reintento sin cobertura: misma respuesta, un solo fichaje.
    assert c.post("/api/v1/fichaje", json={"accion": "entrada", "momento": hace}, headers=cab | {"Idempotency-Key": "f-1"}).json() == r.json()
    assert c.post("/api/v1/fichaje", json={"accion": "entrada"}, headers=cab | {"Idempotency-Key": "f-2"}).json()["ok"] is False
    with nueva_sesion(t.id) as db:
        f = db.execute(select(Fichaje)).scalar_one()
        assert f.origen == "app" and (f.registrado - f.momento).total_seconds() > 1000
    # Dos cronómetros en marcha a la vez; el tercero, no.
    for i, n in enumerate(nums[:2]):
        assert c.post("/api/v1/cronometro/iniciar", json={"ticket": n, "varios": True}, headers=cab | {"Idempotency-Key": f"c-{i}"}).status_code == 200
    assert c.post("/api/v1/cronometro/iniciar", json={"ticket": nums[2], "varios": True}, headers=cab).status_code == 409
    assert c.post("/api/v1/cronometro/pausar", json={"ticket": nums[0]}, headers=cab).json()["estado"] == "pausado"
    assert c.post("/api/v1/cronometro/iniciar", json={"ticket": nums[2], "varios": True}, headers=cab).status_code == 200
    assert c.post("/api/v1/cronometro/reanudar", json={"ticket": nums[0]}, headers=cab).status_code == 409
    estados = {x["ticket"]: x["estado"] for x in c.get("/api/v1/yo", headers=cab).json()["cronometros"]}
    assert estados == {nums[0]: "pausado", nums[1]: "en_marcha", nums[2]: "en_marcha"}
    assert c.post("/api/v1/cronometro/parar", json={"ticket": nums[1]}, headers=cab).status_code == 200
    assert c.post("/api/v1/cronometro/reanudar", json={"ticket": nums[0]}, headers=cab).json()["estado"] == "en_marcha"
    assert c.post("/api/v1/fichaje", json={"accion": "salida"}, headers=cab | {"Idempotency-Key": "f-3"}).json()["fichaje"]["estado"] == "fuera"
