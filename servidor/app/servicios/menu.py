"""Contadores del menú y de la cabecera (una consulta ligera por página)."""

from __future__ import annotations

from sqlalchemy import func, select

from app.modelos import Asistencia, CorreoPendiente, Notificacion, Pedido, RegistroTiempo, Ticket, Usuario
from app.permisos import ROL_IT_INTERINO, es_gestion, filtro_asistencias, filtro_pedidos, filtro_tickets
from app.servicios import sedes
from app.servicios import tiempo
from app.servicios.tickets import ABIERTOS


def menu_de(s) -> dict:
    db = s.db
    m: dict = {}
    m["avisos"] = db.execute(select(func.count()).select_from(Notificacion).where(
        Notificacion.tenant_id == s.tid, Notificacion.usuario_id == s.uid, Notificacion.leida.is_(False))).scalar()
    if s.cliente or s.rol == ROL_IT_INTERINO:
        return m
    # IT interno con sedes: selector de la cabecera (las de su ámbito) y la elegida; los contadores siguen esa sede.
    m["sedes"] = sedes.disponibles(s)
    m["sede_vista"] = sedes.vista(s)
    from app.servicios import fichajes
    f = fichajes.estado(db, s.tenant, s.usuario)
    if f.get("aplica"):
        f["hoy"] = fichajes.date_local(s.tenant).isoformat()
        f["desde_ts"] = int(f["desde"].timestamp()) if f.get("desde") else 0
        # Lo que cuenta el reloj de la barra: lo trabajado hasta el último fichaje y, en marcha, desde entonces.
        f["base"] = f["trabajado_seg"] - int((fichajes.ahora() - f["desde"]).total_seconds()) if f.get("desde") else f["trabajado_seg"]
        m["fichaje"] = f
    from app.servicios import documentacion as doc
    if doc.puede_enviar(s.tenant, s.rol) or doc.puede_recibir(s.tenant, s.rol):
        # Documentación: lo que me falta leer o aceptar.
        from app.modelos import Documento, DocumentoDestinatario
        m["documentacion"] = True
        m["docs_pendientes"] = db.execute(select(func.count()).select_from(DocumentoDestinatario).join(
            Documento, Documento.id == DocumentoDestinatario.documento_id).where(
            DocumentoDestinatario.tenant_id == s.tid, DocumentoDestinatario.usuario_id == s.uid, Documento.retirado_en.is_(None),
            (DocumentoDestinatario.leido_en.is_(None)) | (Documento.pide_aceptacion.is_(True) & (DocumentoDestinatario.respuesta == "")))).scalar()
    if s.rol in ("admin", "coordinador", "administracion"):
        from app.modelos import Informe
        m["informes"] = True
        if s.rol in ("admin", "coordinador"):
            m["informes_pend"] = db.execute(select(func.count()).select_from(Informe).where(
                Informe.tenant_id == s.tid, Informe.estado == "pendiente", Informe.creado_por_id.is_distinct_from(s.uid))).scalar()
    if s.rol == "administracion":
        from app.modelos import Escalado
        m["escalados"] = db.execute(select(func.count()).select_from(Escalado).where(
            Escalado.tenant_id == s.tid, Escalado.atendido_en.is_(None), Escalado.tipo == "administracion")).scalar()
        # Lo que espera a administración: presupuestar o pedir al proveedor.
        m["pedidos"] = db.execute(select(func.count()).select_from(Pedido).where(
            filtro_pedidos(s), sedes.vista_departamento(s, Pedido.empresa_id), Pedido.estado.in_(("solicitado", "aceptado")))).scalar()
        return m
    estados_activos = ("propuesta", "aceptada", "en_curso", "devuelta") if s.externo else ("terminada",) if es_gestion(s.rol) else ("propuesta", "aceptada", "en_curso", "devuelta")
    m["asistencias_pend"] = db.execute(select(func.count()).select_from(Asistencia).where(
        filtro_asistencias(s), Asistencia.estado.in_(estados_activos), sedes.vista_asistencia(s))).scalar()
    if not s.staff:
        return m
    m["mis_abiertos"] = db.execute(select(func.count()).select_from(Ticket).where(
        Ticket.tenant_id == s.tid, Ticket.asignado_id == s.uid, Ticket.estado.in_(ABIERTOS), sedes.vista_columna(s, Ticket.sede_id))).scalar()
    if es_gestion(s.rol):
        m["por_revisar"] = db.execute(select(func.count()).select_from(CorreoPendiente).where(
            CorreoPendiente.tenant_id == s.tid, CorreoPendiente.estado == "pendiente")).scalar()
    if s.rol in ("admin", "coordinador", "supervisor"):
        from app.servicios import fotos
        m["fotos_pend"] = len(fotos.pendientes_para(db, s.usuario)) if db.execute(select(func.count()).select_from(Usuario).where(
            Usuario.tenant_id == s.tid, Usuario.foto_pendiente_ruta.is_not(None))).scalar() else 0
        from app.modelos import ArticuloConocimiento
        m["kb_borradores"] = db.execute(select(func.count()).select_from(ArticuloConocimiento).where(
            ArticuloConocimiento.tenant_id == s.tid, ArticuloConocimiento.estado == "borrador")).scalar()
        m["sin_asignar"] = db.execute(select(func.count()).select_from(Ticket).where(
            filtro_tickets(s), sedes.vista_columna(s, Ticket.sede_id), Ticket.asignado_id.is_(None), Ticket.estado.in_(ABIERTOS))).scalar()
    if s.tenant.tipo == "it_interno":
        from app.modelos import Cuenta
        m["boveda"] = s.rol == "admin" or bool(s.usuario.acceso_boveda)
        from app.modelos import Licencia
        from app.servicios import tiempo as _t
        m["licencias_caducan"] = sum(1 for caduca, dias in db.execute(select(Licencia.caduca, Licencia.aviso_dias).where(
            Licencia.tenant_id == s.tid, Licencia.activa.is_(True), Licencia.caduca.is_not(None), sedes.ambito_columna(s, Licencia.sede_id))).all()
            if (caduca - _t.hoy_local(s.tenant)).days <= dias)
        m["cuentas_sin_mfa"] = db.execute(select(func.count()).select_from(Cuenta).where(
            Cuenta.tenant_id == s.tid, Cuenta.estado == "activa", Cuenta.mfa == "no", sedes.ambito_columna(s, Cuenta.sede_id),
            sedes.vista_columna(s, Cuenta.sede_id))).scalar()
    m["tiempo_revisar"] = db.execute(select(func.count()).select_from(RegistroTiempo).where(
        RegistroTiempo.tenant_id == s.tid, RegistroTiempo.usuario_id == s.uid, RegistroTiempo.revisar.is_(True),
        RegistroTiempo.estado == "pendiente")).scalar()
    m["cronos"] = []
    for c in tiempo.cronometros_de(db, s.tid, s.uid):
        t = db.get(Ticket, c.ticket_id)
        m["cronos"].append({"c": c, "numero": t.numero if t else "?", "codigo": t.codigo if t else "?", "asunto": t.asunto if t else "", "seg": tiempo.segundos(c)})
    m["dia"] = tiempo.resumen_dia(db, s.tenant, s.usuario)
    # Destacados y seguimiento: la sección solo sale si la persona tiene alguno (aunque esté archivado).
    from app.modelos import TicketMarca, TicketNovedad
    marcas = dict(db.execute(select(TicketMarca.tipo, func.count()).where(TicketMarca.tenant_id == s.tid, TicketMarca.usuario_id == s.uid)
                             .group_by(TicketMarca.tipo)).all())
    if marcas.get("destacado"):
        m["destacados"] = db.execute(select(func.count()).select_from(TicketMarca).where(
            TicketMarca.usuario_id == s.uid, TicketMarca.tipo == "destacado", TicketMarca.archivado.is_(False))).scalar() or -1
    if marcas.get("seguimiento"):
        m["seguimiento"] = db.execute(select(func.count()).select_from(TicketNovedad).where(
            TicketNovedad.usuario_id == s.uid, TicketNovedad.leida.is_(False))).scalar() or -1
    if not es_gestion(s.rol):
        from app.servicios import proyectos as psvc
        m["mis_proyectos"] = len(psvc.de_usuario(db, s.tid, s.uid))
    if es_gestion(s.rol):
        from app.modelos import Escalado
        m["escalados"] = db.execute(select(func.count()).select_from(Escalado).where(
            Escalado.tenant_id == s.tid, Escalado.atendido_en.is_(None))).scalar()
    # Material pedido al proveedor que hay que recibir.
    m["pedidos"] = db.execute(select(func.count()).select_from(Pedido).where(
        filtro_pedidos(s), sedes.vista_departamento(s, Pedido.empresa_id), Pedido.estado.in_(("pedido", "parcial")))).scalar()
    return m
