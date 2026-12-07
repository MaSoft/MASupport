"""Flujos de negocio: prioridad por entrada, reparto, plazos con pausa, cronómetro, asistencia con parte firmado,
correo entrante, supresión de datos (bloqueo) y desconexión digital."""

import base64
import io
from datetime import datetime, timedelta, timezone

from PIL import Image
from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import (
    Adjunto, Buzon, Contacto, CorreoPendiente, Empresa, EmpresaExterna, Grupo, GrupoMiembro, Mensaje, Notificacion,
    RegistroTiempo, Tenant, Ticket, Usuario,
)
from app.servicios import asistencias as asvc
from app.servicios import avisos, correo_entrante, rgpd, tiempo
from app.servicios import tickets as svc


def _ten(db, t):
    return db.get(Tenant, t.id)


def test_portal_tiene_mas_prioridad_que_correo(fabrica):
    t = fabrica.empresa()
    with nueva_sesion(t.id) as db:
        ten = _ten(db, t)
        e = Empresa(tenant_id=t.id, nombre="Cli")
        db.add(e)
        db.flush()
        c = Contacto(tenant_id=t.id, nombre="Ana", email="ana@cli.es", empresa_id=e.id)
        db.add(c)
        db.flush()
        a = svc.crear_ticket(db, ten, asunto="x", cuerpo="y", origen="correo", contacto=c, avisar_cliente=False)
        b = svc.crear_ticket(db, ten, asunto="x", cuerpo="y", origen="portal", contacto=c, avisar_cliente=False)
        u = svc.crear_ticket(db, ten, asunto="x", cuerpo="y", origen="portal", contacto=c, impacto="no_puedo_trabajar", avisar_cliente=False)
        assert (a.prioridad, b.prioridad, u.prioridad) == ("baja", "media", "urgente")
        e.prioridad_minima = "alta"
        d = svc.crear_ticket(db, ten, asunto="x", cuerpo="y", origen="correo", contacto=c, avisar_cliente=False)
        assert d.prioridad == "alta"


def test_reparto_por_carga_y_turnos(fabrica):
    t = fabrica.empresa()
    t1 = fabrica.usuario(t, "tecnico", nombre="Uno")
    t2 = fabrica.usuario(t, "tecnico", nombre="Dos")
    with nueva_sesion(t.id) as db:
        ten = _ten(db, t)
        g = Grupo(tenant_id=t.id, nombre="G", reparto="turnos")
        db.add(g)
        db.flush()
        for u in (t1, t2):
            db.add(GrupoMiembro(tenant_id=t.id, grupo_id=g.id, usuario_id=u.id))
        db.flush()
        asignados = [svc.crear_ticket(db, ten, asunto=str(i), cuerpo="", origen="manual", grupo_id=g.id).asignado_id for i in range(4)]
        assert asignados[0] != asignados[1] and asignados[0] == asignados[2]
        g.reparto = "carga"
        db.get(Usuario, t2.id).disponible = False
        assert svc.crear_ticket(db, ten, asunto="c", cuerpo="", origen="manual", grupo_id=g.id).asignado_id == t1.id


def test_pendiente_del_cliente_para_el_plazo(fabrica):
    t = fabrica.empresa()
    with nueva_sesion(t.id) as db:
        ten = _ten(db, t)
        from app.modelos import PoliticaSla
        db.add(PoliticaSla(tenant_id=t.id, nombre="24x7", por_defecto=True, veinticuatro_siete=True,
                           objetivos={"media": {"respuesta": 60, "resolucion": 600}}))
        db.flush()
        tk = svc.crear_ticket(db, ten, asunto="x", cuerpo="", origen="telefono", avisar_cliente=False)
        antes = tk.vence_resolucion
        svc.cambiar_estado(db, ten, tk, "pendiente", motivo="Que confirme")
        tk.sla_pausado_desde = tk.sla_pausado_desde - timedelta(hours=3)
        svc.cambiar_estado(db, ten, tk, "abierto")
        assert abs((tk.vence_resolucion - antes).total_seconds() - 3 * 3600) < 120


def test_cronometros_dos_en_marcha_y_pausas(fabrica):
    import pytest
    t = fabrica.empresa()
    u = fabrica.usuario(t, "tecnico")
    with nueva_sesion(t.id) as db:
        ten = _ten(db, t)
        yo = db.get(Usuario, u.id)
        a, b, c3 = (svc.crear_ticket(db, ten, asunto=x, cuerpo="", origen="manual") for x in "abc")
        ca = tiempo.iniciar(db, ten, yo, a)
        ca.inicio = ca.inicio - timedelta(minutes=20)
        cb = tiempo.iniciar(db, ten, yo, b)
        db.flush()
        # Dos a la vez en marcha; un tercero no, salvo que se libere uno (aplicación móvil).
        assert len(tiempo.en_marcha_de(db, t.id, u.id)) == 2
        with pytest.raises(tiempo.ErrorCronometro):
            tiempo.iniciar(db, ten, yo, c3)
        # Pausar guarda el tramo y acumula; reanudar sigue sumando sobre lo acumulado.
        r = tiempo.pausar(db, ten, ca)
        assert r.minutos in (20, 21) and ca.estado == "pausado" and tiempo.segundos(ca) >= 1200
        tiempo.iniciar(db, ten, yo, c3)
        with pytest.raises(tiempo.ErrorCronometro):
            tiempo.reanudar(db, ten, ca)
        tiempo.detener(db, ten, cb)
        tiempo.reanudar(db, ten, ca)
        assert ca.estado == "en_marcha" and tiempo.segundos(ca) >= 1200
        db.flush()
        cd = tiempo.iniciar(db, ten, yo, b, liberar=True)
        assert cd.estado == "en_marcha" and len(tiempo.en_marcha_de(db, t.id, u.id)) == 2
        assert len(tiempo.cronometros_de(db, t.id, u.id)) == 3
        regs = db.execute(select(RegistroTiempo)).scalars().all()
        assert len(regs) == 1 and regs[0].ticket_id == a.id


def test_cronometro_olvidado_se_para_solo(fabrica):
    t = fabrica.empresa()
    u = fabrica.usuario(t, "tecnico")
    with nueva_sesion(t.id) as db:
        ten = _ten(db, t)
        a = svc.crear_ticket(db, ten, asunto="a", cuerpo="", origen="manual")
        c = tiempo.iniciar(db, ten, db.get(Usuario, u.id), a)
        c.inicio = datetime.now(timezone.utc) - timedelta(hours=11)
        db.flush()
        tiempo.revisar_olvidados(db, ten)
        r = db.execute(select(RegistroTiempo)).scalar_one()
        assert r.revisar and r.minutos == 600


def test_minimo_facturable_y_redondeo(fabrica):
    t = fabrica.empresa()
    with nueva_sesion(t.id) as db:
        ten = _ten(db, t)
        r = RegistroTiempo(minutos=7, facturable=True)
        assert tiempo.minutos_facturables(r, None, ten) == 15
        r.minutos = 31
        assert tiempo.minutos_facturables(r, None, ten) == 45
        r.facturable = False
        assert tiempo.minutos_facturables(r, None, ten) == 0


def _png_firma() -> str:
    im = Image.new("RGB", (300, 100), "white")
    for x in range(20, 280):
        im.putpixel((x, 50 + (x % 20)), (0, 0, 0))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def test_asistencia_externa_con_parte_firmado(fabrica):
    t = fabrica.empresa()
    coord = fabrica.usuario(t, "coordinador")
    with nueva_sesion(t.id) as db:
        ten = _ten(db, t)
        ext = EmpresaExterna(tenant_id=t.id, nombre="Ext")
        e = Empresa(tenant_id=t.id, nombre="Cli")
        db.add_all([ext, e])
        db.flush()
        tec = Usuario(tenant_id=t.id, email="ext@e.es", nombre="Externo", rol="externo_tecnico", externa_id=ext.id)
        db.add(tec)
        tk = svc.crear_ticket(db, ten, asunto="Visita", cuerpo="Revisar", origen="manual", empresa=e)
        db.flush()
        a = asvc.crear(db, ten, tk, db.get(Usuario, coord.id), externa=ext, ejecutor=tec, modalidad="presencial",
                       fecha=datetime.now(timezone.utc) + timedelta(days=1), duracion=60, direccion="C/ Mayor 1", persona="Pepe", telefono="", instrucciones="")
        assert a.estado == "propuesta"
        a.estado = "en_curso"
        a.llegada_en = datetime.now(timezone.utc) - timedelta(minutes=40)
        a.salida_en = datetime.now(timezone.utc)
        a.minutos = 40
        a.trabajo_realizado = "Cambio de fuente"
        asvc.firmar(db, ten, a, tk, asvc.leer_firma(_png_firma()), "Pepe Cliente")
        assert a.estado == "terminada" and len(a.huella) == 64
        asvc.validar(db, ten, a, tk, db.get(Usuario, coord.id))
        assert asvc.pdf_parte(db, ten, a, tk)[:4] == b"%PDF"
        # cualquier cambio posterior rompe la huella
        import hashlib
        from app.config import ajustes
        firma_sha = hashlib.sha256((ajustes().almacen_ruta / a.firma_ruta).read_bytes()).hexdigest()
        assert asvc.huella_parte(a, tk, firma_sha) == a.huella
        a.trabajo_realizado = "Otra cosa"
        assert asvc.huella_parte(a, tk, firma_sha) != a.huella


def test_firma_no_valida(fabrica):
    import pytest
    for valor in ["", "data:image/png;base64,AAAA", "data:image/jpeg;base64," + base64.b64encode(b"x" * 500).decode()]:
        with pytest.raises(Exception):
            asvc.leer_firma(valor)


def _buzon(db, t):
    b = Buzon(tenant_id=t.id, nombre="Soporte", direccion="soporte@sop.es", tipo="imap")
    db.add(b)
    db.flush()
    return b


def test_correo_contacto_conocido_desconocido_y_respuesta(fabrica):
    t = fabrica.empresa()
    with nueva_sesion(t.id) as db:
        ten = _ten(db, t)
        b = _buzon(db, t)
        e = Empresa(tenant_id=t.id, nombre="Cli", dominios_correo="cli.es")
        db.add(e)
        db.flush()
        db.add(Contacto(tenant_id=t.id, nombre="Ana", email="ana@cli.es", empresa_id=e.id))
        db.flush()
        base = dict(nombre="", html="", referencias=[], cabeceras={}, archivos=[])
        assert correo_entrante.procesar(db, ten, b, remitente="ana@cli.es", asunto="Fallo", texto="No va", message_id="<1@x>", **base) == "ticket"
        tk = db.execute(select(Ticket)).scalar_one()
        assert tk.origen == "correo" and tk.prioridad == "baja"
        assert correo_entrante.procesar(db, ten, b, remitente="ana@cli.es", asunto="Fallo", texto="No va", message_id="<1@x>", **base) == "ignorado"
        r = correo_entrante.procesar(db, ten, b, remitente="ana@cli.es", asunto=f"RE: [#{tk.numero}] Fallo", texto="Sigue igual\n\nEl lun, Soporte escribió:\n> hola",
                                     message_id="<2@x>", **base)
        assert r == "respuesta"
        ultimo = db.execute(select(Mensaje).where(Mensaje.ticket_id == tk.id).order_by(Mensaje.creado.desc())).scalars().first()
        assert ultimo.cuerpo == "Sigue igual"
        # Mismo dominio de la empresa: contacto nuevo en esa empresa
        assert correo_entrante.procesar(db, ten, b, remitente="luis@cli.es", asunto="Otra", texto="x", message_id="<3@x>", **base) == "ticket"
        # Desconocido: a «Por revisar»
        assert correo_entrante.procesar(db, ten, b, remitente="spam@nadie.com", asunto="Oferta", texto="x", message_id="<4@x>", **base) == "revisar"
        assert db.execute(select(CorreoPendiente)).scalar_one().remitente == "spam@nadie.com"


def test_correo_automatico_y_suplantado(fabrica):
    t = fabrica.empresa()
    with nueva_sesion(t.id) as db:
        ten = _ten(db, t)
        b = _buzon(db, t)
        db.add(Contacto(tenant_id=t.id, nombre="Ana", email="ana@cli.es"))
        db.flush()
        base = dict(nombre="", html="", referencias=[], archivos=[], texto="x", asunto="a")
        assert correo_entrante.procesar(db, ten, b, remitente="ana@cli.es", message_id="<1@x>", cabeceras={"Auto-Submitted": "auto-replied"}, **base) == "ignorado"
        assert correo_entrante.procesar(db, ten, b, remitente="soporte@sop.es", message_id="<2@x>", cabeceras={}, **base) == "ignorado"
        falso = {"Authentication-Results": "mx.sop.es; spf=fail smtp.mailfrom=cli.es; dkim=none; dmarc=fail header.from=cli.es"}
        assert correo_entrante.procesar(db, ten, b, remitente="ana@cli.es", message_id="<3@x>", cabeceras=falso, **base) == "revisar"
        assert db.execute(select(CorreoPendiente)).scalar_one().motivo == "sospechoso"


def test_html_del_correo_saneado():
    limpio = correo_entrante.sanear_html('<p onclick="x()">Hola<script>alert(1)</script><img src="http://rastreo/x.gif"><a href="javascript:x">e</a></p>')
    assert "script" not in limpio and "onclick" not in limpio and "<img" not in limpio and "javascript" not in limpio


def test_supresion_bloquea_y_luego_destruye(fabrica):
    t = fabrica.empresa()
    with nueva_sesion(t.id) as db:
        ten = _ten(db, t)
        c = Contacto(tenant_id=t.id, nombre="Ana Pérez", email="ana@cli.es", telefono="600")
        db.add(c)
        db.flush()
        u = Usuario(tenant_id=t.id, email="ana@cli.es", nombre="Ana", rol="cliente", contacto_id=c.id)
        db.add(u)
        tk = svc.crear_ticket(db, ten, asunto="x", cuerpo="Mis datos", origen="portal", contacto=c, avisar_cliente=False)
        db.flush()
        rgpd.bloquear_contacto(db, ten, c)
        assert c.bloqueado_en and not c.activo and not db.get(Usuario, u.id).activo
        c.bloqueado_en = datetime.now(timezone.utc) - timedelta(days=365 * 6)
        db.flush()
        rgpd.tareas_retencion(db, ten)
        assert c.email == "" and c.nombre == "Contacto suprimido"
        m = db.execute(select(Mensaje).where(Mensaje.ticket_id == tk.id, Mensaje.tipo == "publico")).scalars().first()
        assert "eliminado" in m.cuerpo


def test_desconexion_digital(fabrica):
    t = fabrica.empresa()
    u = fabrica.usuario(t, "tecnico")
    with nueva_sesion(t.id) as db:
        ten = _ten(db, t)
        yo = db.get(Usuario, u.id)
        yo.horario = {"dias": [0, 1, 2, 3, 4], "inicio": "08:00", "fin": "17:00"}
        from zoneinfo import ZoneInfo
        sabado_noche = datetime(2026, 10, 17, 22, 0, tzinfo=ZoneInfo("Europe/Madrid"))
        siguiente = avisos.proximo_inicio(ten, yo, sabado_noche)
        assert siguiente.astimezone(ZoneInfo("Europe/Madrid")) == datetime(2026, 10, 19, 8, 0, tzinfo=ZoneInfo("Europe/Madrid"))
        dentro = datetime(2026, 10, 19, 10, 0, tzinfo=ZoneInfo("Europe/Madrid"))
        assert avisos.proximo_inicio(ten, yo, dentro) == dentro
        avisos.notificar(db, ten, yo, "Urgente", urgente=True)
        db.flush()
        n = db.execute(select(Notificacion)).scalar_one()
        assert n.urgente
        _ = Adjunto
