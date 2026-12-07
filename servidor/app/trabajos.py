"""Proceso de fondo (contenedor «trabajos»): python -m app.trabajos

Cada ciclo y por empresa de soporte: leer buzones, enviar la cola de correo, enviar avisos aplazados (desconexión
digital), plazos a punto de vencer, cronómetros olvidados, recordatorios de citas y cierre automático de resueltos.
Base de conocimiento: enlace de cada ticket nuevo al artículo parecido, clasificación sugerida por la IA y aviso de
errores repetidos. Una vez al día: bolsas de horas al 80 % y 100 % y retención/destrucción de datos bloqueados.
Un fallo en una empresa no para a las demás.
"""

from __future__ import annotations

import logging
import signal
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select

from app.bd import nueva_sesion, sesion_de
from app.config import ajustes
from app.modelos import Buzon, Empresa, Notificacion, Tenant, Ticket, Usuario
from app.servicios import avisos, correo_entrante, correo_saliente, rgpd, tiempo
from app.servicios import tickets as tsvc

log = logging.getLogger("masupport.trabajos")
_parar = False


def ahora() -> datetime:
    return datetime.now(timezone.utc)


def enviar_avisos(db, tenant: Tenant) -> int:
    n = 0
    pendientes = db.execute(select(Notificacion).where(Notificacion.tenant_id == tenant.id, Notificacion.enviada.is_(False),
                                                       Notificacion.enviar_desde <= ahora()).limit(200)).scalars().all()
    bases = {p: tsvc.url_base(db, tenant, p) for p in ("soporte", "usuarios")}
    for no in pendientes:
        u = db.get(Usuario, no.usuario_id)
        no.enviada = True
        if u is None or not u.activo:
            continue
        # Lo que ya se ha leído en la web no se reenvía.
        if no.leida:
            continue
        from app.servicios.dominios import para_rol
        enlace = bases[para_rol(u.rol)] + no.enlace if no.enlace.startswith("/") else ""
        if u.avisos_correo:
            correo_saliente.encolar(db, tenant.id, u.email, f"{no.titulo} · {tenant.nombre}", f"{no.texto}\n\n{enlace}\n\n— MASupport")
        if u.ntfy_tema:
            avisos.enviar_ntfy(tenant, u.ntfy_tema, no.titulo, no.texto, enlace, no.urgente)
        n += 1
    db.commit()
    return n


def revisar_plazos(db, tenant: Tenant) -> int:
    """Aviso a 30 minutos de vencer (una vez) y al vencer (una vez, urgente)."""
    n = 0
    limite = ahora() + timedelta(minutes=30)
    tickets = db.execute(select(Ticket).where(Ticket.tenant_id == tenant.id, Ticket.estado.in_(("nuevo", "abierto")), or_(
        (Ticket.primera_respuesta_en.is_(None)) & (Ticket.vence_respuesta < limite), Ticket.vence_resolucion < limite))).scalars().all()
    for t in tickets:
        vence = t.vence_respuesta if t.primera_respuesta_en is None else t.vence_resolucion
        if vence is None:
            continue
        tipo = ("respuesta" if t.primera_respuesta_en is None else "resolucion") + (":vencido" if vence <= ahora() else ":pronto")
        if t.aviso_sla_enviado == tipo:
            continue
        t.aviso_sla_enviado = tipo
        que = "la primera respuesta" if tipo.startswith("respuesta") else "la resolución"
        asignado = db.get(Usuario, t.asignado_id) if t.asignado_id else None
        destino = ([asignado] if asignado else []) + avisos.coordinadores(db, tenant.id, t.sede_id) if tipo.endswith("vencido") else ([asignado] if asignado else avisos.coordinadores(db, tenant.id, t.sede_id))
        titulo = f"{t.codigo}: {'ha vencido' if tipo.endswith('vencido') else 'vence en menos de 30 min'} {que}"
        avisos.notificar_varios(db, tenant, destino, titulo, t.asunto, f"/tickets/{t.numero}", urgente=tipo.endswith("vencido"))
        n += 1
    db.commit()
    return n


def bolsas(db, tenant: Tenant) -> int:
    n = 0
    estado = dict((tenant.ajustes or {}).get("bolsa_avisos") or {})
    for e in db.execute(select(Empresa).where(Empresa.tenant_id == tenant.id, Empresa.activo.is_(True), Empresa.bolsa_minutos > 0)).scalars():
        c = tiempo.consumo_bolsa(db, tenant, e)
        nivel = 100 if c["porcentaje"] >= 100 else (80 if c["porcentaje"] >= 80 else 0)
        clave = f"{c['desde'].isoformat()}:{nivel}"
        if nivel and estado.get(str(e.id)) != clave:
            estado[str(e.id)] = clave
            avisos.notificar_varios(db, tenant, avisos.coordinadores(db, tenant.id), f"Bolsa de horas de {e.nombre} al {c['porcentaje']} %",
                                    f"Usado {c['usados'] // 60} h de {c['contratados'] // 60} h", f"/empresas/{e.id}", urgente=nivel == 100)
            n += 1
    tenant.ajustes = {**(tenant.ajustes or {}), "bolsa_avisos": estado}
    db.commit()
    return n


def conocimiento_e_ia(db, tenant: Tenant) -> int:
    """Tickets nuevos: se enlazan al artículo más parecido de la base de conocimiento (para detectar errores que se
    repiten) y, si la empresa lo tiene activado, la IA sugiere su clasificación (como mucho 5 por ciclo; un fallo no se
    reintenta en bucle). Después, aviso semanal a coordinación de los errores repetidos."""
    from app.servicios import conocimiento as kb
    from app.servicios import ia
    desde = ahora() - timedelta(days=2)
    n = 0
    for t in db.execute(select(Ticket).where(Ticket.tenant_id == tenant.id, Ticket.creado >= desde)
                        .order_by(Ticket.creado.desc()).limit(100)).scalars():
        if not (t.ia or {}).get("kb"):
            kb.vincular_automatico(db, t)
            n += 1
    db.commit()
    if ia.disponible(tenant) and ia.configuracion(tenant)["clasificar_auto"]:
        hechos = 0
        for t in db.execute(select(Ticket).where(Ticket.tenant_id == tenant.id, Ticket.creado >= desde, Ticket.estado == "nuevo")
                            .order_by(Ticket.creado)).scalars().all():
            marcas = t.ia or {}
            if marcas.get("clasificacion") or marcas.get("clasificacion_error") or hechos >= 5:
                continue
            try:
                ia.clasificar(db, tenant, t)
                hechos += 1
            except ia.ErrorIA as e:
                t.ia = {**marcas, "clasificacion_error": str(e)[:200]}
                log.warning("IA en %s: no se pudo clasificar #%s: %s", tenant.slug, t.numero, e)
            db.commit()
        n += hechos
    kb.avisar_recurrentes(db, tenant)
    db.commit()
    return n


def ciclo_empresa(tenant_id, diario: bool) -> None:
    with sesion_de(tenant_id) as db:
        tenant = db.get(Tenant, tenant_id)
        if tenant is None or not tenant.activo:
            return
        from app.servicios import plan
        if plan.revisar_prueba(db, tenant):  # versión de prueba terminada: desactivada
            return
        for b in db.execute(select(Buzon).where(Buzon.tenant_id == tenant.id, Buzon.activo.is_(True))).scalars().all():
            correo_entrante.leer_buzon(db, tenant, b)
        tiempo.revisar_olvidados(db, tenant)
        from app.rutas.agenda import avisar_citas
        avisar_citas(db, tenant)
        tsvc.cierre_automatico(db, tenant)
        db.commit()
        conocimiento_e_ia(db, tenant)
        revisar_plazos(db, tenant)
        enviar_avisos(db, tenant)
        correo_saliente.procesar_cola(db, tenant)
        from app.servicios import fichajes, proyectos
        proyectos.revisar_consumo(db, tenant)
        fichajes.revisar_abiertas(db, tenant)
        from app.servicios import documentacion
        documentacion.avisar_sin_leer(db, tenant)
        db.commit()
        from app.servicios import importacion
        importacion.procesar_pendientes(db, tenant)
        if diario:
            bolsas(db, tenant)
            from app.servicios import ciclo_vida
            ciclo_vida.avisos_diarios(db, tenant)  # IT interno: garantías, renovaciones y licencias
            db.commit()
            from app.servicios import informes
            informes.preparar_automatico(db, tenant)
            db.commit()
            fichajes.purgar(db)
            db.commit()
            r = rgpd.tareas_retencion(db, tenant)
            db.commit()
            if r["contactos"] or r["tickets"]:
                log.info("Retención en %s: %s", tenant.slug, r)


def un_ciclo(diario: bool = False) -> None:
    with nueva_sesion() as db:
        ids = list(db.execute(select(Tenant.id).where(Tenant.activo.is_(True))).scalars())
    for tid in ids:
        try:
            ciclo_empresa(tid, diario)
        except Exception:  # noqa: BLE001 - se registra y se sigue con las demás
            log.exception("Fallo en el ciclo de una empresa")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    signal.signal(signal.SIGTERM, lambda *_: globals().__setitem__("_parar", True))
    ultimo_diario = None
    log.info("Trabajos de MASupport en marcha")
    while not _parar:
        hoy = datetime.now().date()
        diario = ultimo_diario != hoy and datetime.now().hour >= 3
        inicio = time.monotonic()
        un_ciclo(diario)
        if diario:
            ultimo_diario = hoy
        espera = max(5.0, ajustes().trabajos_ciclo_segundos - (time.monotonic() - inicio))
        for _ in range(int(espera)):
            if _parar:
                break
            time.sleep(1)


if __name__ == "__main__":
    main()
