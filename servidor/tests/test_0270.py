"""0.27.0 (peticiones del usuario, 21/10/2026, solo multiempresa): escalados externos (reclamación del IT interino o de un
directivo del cliente con el plazo vencido hace más de 24 h laborables), mensajes que se van a los 15 s (los de error con su
X), barra de cronómetros solo con los que están en marcha, lo registrado hoy en Cronómetros, tiempo confirmado al resolver,
leyenda de la agenda, números de Empresas que llevan a sus listas, filtro de Contactos por empresa, conflictos destacados,
«vencido hace» en dos líneas como mucho y diagnóstico con el Inicio rápido."""

import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import Cronometro, Empresa, Escalado, Notificacion, RegistroTiempo, Tenant, Ticket, Usuario
from app.seguridad.claves import hash_contrasena
from app.servicios import diagnostico, marcas
from app.servicios import reclamaciones as rec
from app.servicios import tickets as svc
from tests.test_pantallas import CLAVE, _ok, demo, entrar  # noqa: F401


def _preparar(demo):
    """Tres tickets de la ferretería: dos con el plazo vencido hace 10 días y uno vencido hace una hora; y su IT interino."""
    ahora = datetime.now(timezone.utc)
    with nueva_sesion(demo) as db:
        ferr = db.execute(select(Empresa).where(Empresa.nombre == "Ferretería La Laguna S.L.")).scalar_one()
        tks = db.execute(select(Ticket).where(Ticket.empresa_id == ferr.id).order_by(Ticket.numero)).scalars().all()[:3]
        for tk, vence in zip(tks, (ahora - timedelta(days=10), ahora - timedelta(days=10), ahora - timedelta(hours=1))):
            tk.estado, tk.vence_resolucion = "abierto", vence
        db.add(Usuario(tenant_id=demo, email="it@ferreterialalaguna.demo", nombre="Pablo IT", rol="it_interino", empresa_id=ferr.id,
                       password_hash=hash_contrasena(CLAVE)))
        db.commit()
        return ferr.id, [t.numero for t in tks]


def test_escalados_externos_de_principio_a_fin(web, demo):  # noqa: F811
    ferr_id, (n1, n2, n3) = _preparar(demo)
    maria = entrar(web, "maria@ferreterialalaguna.demo")  # directiva de la ferretería con portal
    r = _ok(maria, f"/portal/tickets/{n1}")
    assert 'data-abrir-dialogo="dlg-reclamar"' in r.text and "Demasiado tiempo sin respuesta" in r.text
    r = maria.post(f"/portal/tickets/{n1}/reclamar", data={"csrf": maria.csrf, "motivo": "sin_respuesta", "explicacion": "Mal"},
                   follow_redirects=True)
    assert "Explica con claridad" in r.text
    r = maria.post(f"/portal/tickets/{n1}/reclamar", data={"csrf": maria.csrf, "motivo": "sin_respuesta",
                                                          "explicacion": "Llevamos diez días sin poder imprimir las facturas del mostrador."},
                   follow_redirects=True)
    assert "Reclamación enviada a coordinación" in r.text and "Pendiente de respuesta de coordinación" in r.text
    r = maria.post(f"/portal/tickets/{n1}/reclamar", data={"csrf": maria.csrf, "motivo": "otro", "explicacion": "Otra vez lo mismo de antes."},
                   follow_redirects=True)
    assert "Ya hay una reclamación pendiente" in r.text
    # Vencido hace solo una hora: todavía no se puede (24 horas laborables).
    r = _ok(maria, f"/portal/tickets/{n3}")
    assert "dlg-reclamar" not in r.text and "más de 24 horas laborables vencido" in r.text
    r = maria.post(f"/portal/tickets/{n3}/reclamar", data={"csrf": maria.csrf, "motivo": "sin_respuesta",
                                                          "explicacion": "Queremos saber cuándo lo vais a mirar."}, follow_redirects=True)
    assert "más de 24 horas laborables vencido" in r.text

    # El IT interino del cliente también puede, desde su pantalla.
    it = entrar(web, "it@ferreterialalaguna.demo")
    assert "dlg-reclamar" in _ok(it, f"/it-cliente/tickets/{n2}").text
    r = it.post(f"/it-cliente/tickets/{n2}/reclamar", data={"csrf": it.csrf, "motivo": "mal_resuelto",
                                                           "explicacion": "Lo dieron por arreglado y la impresora sigue fallando."},
                follow_redirects=True)
    assert "Reclamación enviada" in r.text

    # Coordinación: sección «Escalados externos», aviso en la ficha y en Coordinación; el equipo puede seguir escalando.
    coord = entrar(web, "coordinacion@demo.es")
    r = _ok(coord, "/escalados")
    assert 'id="externos"' in r.text and "Llevamos diez días sin poder imprimir" in r.text and "IT del cliente" in r.text
    assert "Reclamación del cliente" in _ok(coord, "/coordinacion").text
    assert "Reclamación del cliente" in _ok(coord, f"/tickets/{n1}").text
    ana = entrar(web, "ana@demo.es")
    r = ana.post(f"/tickets/{n1}/escalar", data={"csrf": ana.csrf, "tipo": "apoyo", "motivo": "Necesito ayuda con la cola"}, follow_redirects=True)
    assert "Escalado: se ha avisado" in r.text
    with nueva_sesion(demo) as db:
        e = db.execute(select(Escalado).where(Escalado.tipo == rec.TIPO, Escalado.motivo.like("%diez días%"))).scalar_one()
        assert e.motivo.startswith("Demasiado tiempo sin respuesta: ")
        eid = e.id
        maria_id = db.execute(select(Usuario.id).where(Usuario.email == "maria@ferreterialalaguna.demo")).scalar_one()
    r = coord.post(f"/escalados/externos/{eid}/responder", data={"csrf": coord.csrf, "respuesta": "Mañana a las 9:00 va Ana con un tóner nuevo."},
                   follow_redirects=True)
    assert "Reclamación respondida" in r.text
    with nueva_sesion(demo) as db:
        assert db.execute(select(Notificacion).where(Notificacion.usuario_id == maria_id, Notificacion.titulo.like("Respuesta a tu reclamación%"))).first()
    r = _ok(maria, f"/portal/tickets/{n1}")
    assert "Mañana a las 9:00 va Ana con un tóner nuevo." in r.text and "dlg-reclamar" not in r.text  # otra, tras 24 h laborables
    # Un técnico no ve los escalados externos ni puede responderlos.
    assert ana.get("/escalados").status_code in (403, 404)
    assert ana.post(f"/escalados/externos/{eid}/responder", data={"csrf": ana.csrf, "respuesta": "x" * 10}).status_code in (403, 404)


def test_escalados_externos_solo_en_multiempresa():
    assert rec.disponible(Tenant(nombre="A", slug="a", tipo="soporte")) and not rec.disponible(Tenant(nombre="B", slug="b", tipo="it_interno"))


def test_cronometros_tiempo_y_pantallas(web, demo):  # noqa: F811
    ana = entrar(web, "ana@demo.es")
    r = ana.post("/fichaje/entrada", data={"csrf": ana.csrf}, follow_redirects=True)
    assert 'data-se-va="15"' in r.text and "alerta-fija" not in r.text  # «Jornada iniciada» se va sola
    r = ana.post("/control-horario/correcciones", data={"csrf": ana.csrf, "accion": "anadir", "motivo": ""}, follow_redirects=True)
    assert "alerta peligro alerta-fija" in r.text and "data-cerrar-alerta" in r.text  # el error se queda con su X
    with nueva_sesion(demo) as db:
        ana_id = db.execute(select(Usuario.id).where(Usuario.email == "ana@demo.es")).scalar_one()
        suyos = db.execute(select(Ticket).where(Ticket.asignado_id == ana_id, Ticket.estado.in_(svc.ABIERTOS)).order_by(Ticket.numero)).scalars().all()
        a, b = suyos[0], suyos[1]
        na, nb, ca, cb = a.numero, b.numero, a.codigo, b.codigo
    for n in (na, nb):
        assert ana.post(f"/tickets/{n}/cronometro", data={"csrf": ana.csrf}).status_code == 303
    with nueva_sesion(demo) as db:
        cid_b = db.execute(select(Cronometro.id).where(Cronometro.usuario_id == ana_id, Cronometro.ticket_id == b.id)).scalar_one()
    assert ana.post(f"/tiempo/cronometros/{cid_b}/pausar", data={"csrf": ana.csrf}).status_code == 303
    cab = re.search(r'<div class="cronos-cab">(.*?)</div>', _ok(ana, "/agenda").text, re.S).group(1)
    assert ca in cab and cb not in cab  # en la barra, solo el que está en marcha
    r = _ok(ana, "/agenda")
    assert "leyenda-agenda" in r.text and "Asistencia (visita de un ticket)" in r.text
    assert 'title="Lo que has registrado hoy en este ticket"' in _ok(ana, "/tiempo/cronometros").text

    # Al resolver, el tiempo pendiente de quien resuelve en ese ticket queda confirmado (lo de «Revisar» y lo de otros, no).
    ahora = datetime.now(timezone.utc)
    with nueva_sesion(demo) as db:
        t = db.get(Ticket, a.id)
        ana_u = db.get(Usuario, ana_id)
        javier = db.execute(select(Usuario).where(Usuario.email == "javier@demo.es")).scalar_one()
        regs = [RegistroTiempo(tenant_id=demo, ticket_id=t.id, usuario_id=u.id, inicio=ahora - timedelta(hours=2), fin=ahora - timedelta(hours=1),
                               minutos=60, estado="pendiente", revisar=rv) for u, rv in ((ana_u, False), (ana_u, True), (javier, False))]
        db.add_all(regs)
        db.flush()
        svc.resolver(db, db.get(Tenant, demo), t, ana_u, "sin_aviso")
        db.commit()
        assert [db.get(RegistroTiempo, x.id).estado for x in regs] == ["confirmado", "pendiente", "pendiente"]
    assert "Sin confirmar (lo confirma el técnico)" in _ok(entrar(web, "coordinacion@demo.es"), f"/tickets/{na}").text


def test_empresas_contactos_conflictos_y_plazos(web, demo):  # noqa: F811
    coord = entrar(web, "coordinacion@demo.es")
    with nueva_sesion(demo) as db:
        ferr = db.execute(select(Empresa).where(Empresa.nombre == "Ferretería La Laguna S.L.")).scalar_one()
        fid = ferr.id
        tks = db.execute(select(Ticket).order_by(Ticket.numero)).scalars().all()
        ten = db.get(Tenant, demo)
        coord_u = db.execute(select(Usuario).where(Usuario.email == "coordinacion@demo.es")).scalar_one()
        marcas.escalar(db, ten, tks[1], coord_u, "apoyo", "Hace falta alguien de redes")
        marcas.escalar(db, ten, tks[2], coord_u, "conflicto", "El cliente amenaza con dejar el servicio")
        tks[3].estado, tks[3].vence_resolucion, tks[3].primera_respuesta_en = "abierto", datetime.now(timezone.utc) - timedelta(days=3), datetime.now(timezone.utc)
        db.commit()
    r = _ok(coord, "/empresas")
    assert f'href="/contactos?empresa={fid}"' in r.text and f'href="/tickets?vista=todos&empresa={fid}' in r.text
    r = _ok(coord, f"/contactos?empresa={fid}")
    assert "María López" in r.text and "José García" not in r.text and 'id="arbol-contactos"' in r.text and "de Ferretería" in r.text
    r = _ok(coord, f"/tickets?vista=todos&empresa={fid}")
    assert "de Ferretería La Laguna" in r.text and f'name="empresa" value="{fid}" checked' in r.text
    assert "plazo-2l" in _ok(coord, "/tickets?vista=todos").text  # «Vencido · hace 3 d» en dos trozos
    r = _ok(coord, "/escalados")
    assert "situación de conflicto sin atender" in r.text and r.text.index("fila-conflicto") < r.text.index("Hace falta alguien de redes")
    r = _ok(coord, "/coordinacion")
    assert r.text.index("El cliente amenaza") < r.text.index("Hace falta alguien de redes") and "aviso permanente" in r.text


def test_equipo_solo_coordinacion_y_cada_tecnico_lo_suyo(web, demo):  # noqa: F811
    coord = entrar(web, "coordinacion@demo.es")
    r = _ok(coord, "/estadisticas/equipo")
    assert "Comparativa por persona" in r.text and "Ana Rodríguez" in r.text and "Javier Díaz" in r.text and "Media del equipo" in r.text
    assert "Laura Martín" not in r.text.split("Comparativa por persona")[1]  # solo técnicos y supervisores
    assert 'href="/estadisticas/equipo"' in r.text  # en el menú, junto a Estadísticas
    with nueva_sesion(demo) as db:
        from app.modelos import Grupo
        gid = db.execute(select(Grupo.id).where(Grupo.nombre == "Redes")).scalar_one()
        ana_id = db.execute(select(Usuario.id).where(Usuario.email == "ana@demo.es")).scalar_one()
        javier_id = db.execute(select(Usuario.id).where(Usuario.email == "javier@demo.es")).scalar_one()
    r = _ok(coord, f"/estadisticas/equipo?grupo={gid}")
    assert "Javier Díaz" in r.text and "Ana Rodríguez" not in r.text.split("Comparativa por persona")[1]
    assert coord.get("/estadisticas/equipo/exportar?formato=xlsx").content[:2] == b"PK"
    assert coord.get("/estadisticas/equipo/exportar?formato=pdf").content.startswith(b"%PDF")
    r = _ok(coord, "/estadisticas")
    assert "Ver Equipo" in r.text and "<h2>Por técnico</h2>" not in r.text
    assert "Detalle de la persona" in _ok(coord, f"/estadisticas/tecnico/{ana_id}").text
    # Un técnico: en Estadísticas, solo lo suyo; ni Equipo ni las de otra persona.
    ana = entrar(web, "ana@demo.es")
    r = ana.get("/estadisticas", follow_redirects=True)
    assert r.status_code == 200 and "Las tuyas" in r.text and "Ana Rodríguez" in r.text and 'href="/estadisticas/equipo"' not in r.text
    assert ana.get("/estadisticas/equipo").status_code == 403
    assert ana.get(f"/estadisticas/tecnico/{javier_id}").status_code == 403
    assert ana.get("/estadisticas/equipo/exportar").status_code == 403
    sup = entrar(web, "supervisor@demo.es")
    assert "Las tuyas" in sup.get("/estadisticas", follow_redirects=True).text


def test_diagnostico_con_inicio_rapido():
    texto = diagnostico.texto(diagnostico.limpiar({"equipo": "PC-01", "encendido_horas": 292.5, "arranque_completo": "09/10/2026 08:01",
                                                   "inicio_rapido": "si", "ultimo_encendido": "21/10/2026 08:02", "ultimo_encendido_tipo": "1"}))
    assert "Sin reiniciar desde hace: 12 d 4 h (último arranque completo el 09/10/2026 08:01)" in texto
    assert "Último encendido: 21/10/2026 08:02 · inicio rápido" in texto and "Inicio rápido de Windows: ACTIVADO" in texto
    assert "__URL__" not in diagnostico.archivo_bat("https://x.test/d/abc", "Soporte").decode("utf-8") and b"HiberbootEnabled" in diagnostico.archivo_bat("https://x", "S")
