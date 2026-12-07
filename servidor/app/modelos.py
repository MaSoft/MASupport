"""Modelo de datos de MASupport.

Tablas de PLATAFORMA (sin RLS): empresas de soporte (``tenants``), sus dominios y los superadministradores.
Todas las demás llevan ``tenant_id`` y están protegidas por RLS (ver migración inicial y ``TABLAS_EMPRESA``).
Fechas siempre con zona (UTC en la base de datos); en pantalla, la zona de la empresa.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import (
    JSON, Boolean, Date, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, Uuid,
)
from sqlalchemy import event, text
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.bd import Base


def ahora() -> datetime:
    return datetime.now(timezone.utc)


def _id() -> Mapped[uuid.UUID]:
    return mapped_column(Uuid, primary_key=True, default=uuid.uuid4)


def _tenant() -> Mapped[uuid.UUID]:
    return mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)


def _creado() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), default=ahora, nullable=False)


# ================================================================ PLATAFORMA =====================================

class Tenant(Base):
    """Empresa de soporte de la plataforma (cada una aislada del resto)."""
    __tablename__ = "tenants"
    id: Mapped[uuid.UUID] = _id()
    nombre: Mapped[str] = mapped_column(String(160))
    slug: Mapped[str] = mapped_column(String(60), unique=True)
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    zona_horaria: Mapped[str] = mapped_column(String(40), default="Europe/Madrid")
    # Límites del plan (None = sin límite). Ver app/planes.py.
    plan: Mapped[dict] = mapped_column(JSON, default=dict)
    # Ajustes de la empresa (prioridades por origen, cierre automático, horario por defecto...). Ver app/ajustes_empresa.py.
    ajustes: Mapped[dict] = mapped_column(JSON, default=dict)
    # LSSI art. 10.1: datos para el aviso legal del portal (razón social, NIF, domicilio, registro, correo...).
    datos_legales: Mapped[dict] = mapped_column(JSON, default=dict)
    color: Mapped[str] = mapped_column(String(9), default="#1a3a5c")
    logo_ruta: Mapped[str | None] = mapped_column(String(300))
    creado: Mapped[datetime] = _creado()
    # «soporte» (multicliente: empresas cliente y sus contactos) o «it_interno» (IT de la propia empresa: departamentos,
    # sedes opcionales y empleados). Mismas tablas: cambian los textos y lo que se ve (app/vocabulario.py). Migración 0028.
    tipo: Mapped[str] = mapped_column(String(12), default="soporte", server_default="soporte")


class Dominio(Base):
    __tablename__ = "dominios"
    # Varias empresas pueden SOLICITAR un nombre, pero solo una lo tiene verificado: la primera que lo verifica (0027).
    __table_args__ = (Index("uq_dominio_verificado", "host", unique=True, postgresql_where=text("verificado")),
                      UniqueConstraint("tenant_id", "host", name="uq_dominio_empresa"))
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    host: Mapped[str] = mapped_column(String(253), index=True)
    verificado: Mapped[bool] = mapped_column(Boolean, default=False)
    token_verificacion: Mapped[str] = mapped_column(String(64))
    principal: Mapped[bool] = mapped_column(Boolean, default=False)
    # «soporte» (equipo y, si no hay otro, clientes) o «usuarios» (opcional, uno por empresa: portada propia para los
    # contactos; el personal que entra por él se redirige al de soporte). Ver servicios/dominios.py.
    tipo: Mapped[str] = mapped_column(String(10), default="soporte", server_default="soporte")
    creado: Mapped[datetime] = _creado()


class SuperAdmin(Base):
    __tablename__ = "superadmins"
    id: Mapped[uuid.UUID] = _id()
    email: Mapped[str] = mapped_column(String(254), unique=True)
    nombre: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(100))
    totp_secreto: Mapped[str | None] = mapped_column(Text)
    totp_activo: Mapped[bool] = mapped_column(Boolean, default=False)
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    sesiones_validas_desde: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    intentos_fallidos: Mapped[int] = mapped_column(Integer, default=0)
    bloqueado_hasta: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    creado: Mapped[datetime] = _creado()


class AuditoriaPlataforma(Base):
    __tablename__ = "auditoria_plataforma"
    id: Mapped[uuid.UUID] = _id()
    superadmin_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    accion: Mapped[str] = mapped_column(String(60))
    detalle: Mapped[dict] = mapped_column(JSON, default=dict)
    ip: Mapped[str | None] = mapped_column(String(45))
    creado: Mapped[datetime] = _creado()


# ================================================================ USUARIOS =======================================

class Usuario(Base):
    """Personal de la empresa de soporte, técnicos externos y clientes con acceso al portal."""
    __tablename__ = "usuarios"
    __table_args__ = (UniqueConstraint("tenant_id", "email", name="uq_usuario_email"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    email: Mapped[str] = mapped_column(String(254))
    nombre: Mapped[str] = mapped_column(String(120))
    telefono: Mapped[str] = mapped_column(String(40), default="")
    rol: Mapped[str] = mapped_column(String(30))
    # Vacío hasta que acepta la invitación.
    password_hash: Mapped[str | None] = mapped_column(String(100))
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    totp_secreto: Mapped[str | None] = mapped_column(Text)
    totp_activo: Mapped[bool] = mapped_column(Boolean, default=False)
    # Doble factor obligatorio para esta cuenta (Administración › Doble factor). None = lo de su rol
    # (permisos.ROLES_2FA_OBLIGATORIO, hoy ninguno). Ver permisos.exige_2fa.
    exige_2fa: Mapped[bool | None] = mapped_column(Boolean)
    # Asistente de IA en esta cuenta: «si» (permitir siempre), «no» (denegar siempre) o None = según su rol
    # (Tenant.ajustes["ia_roles"]). Ver servicios/ia.puede_usar.
    ia: Mapped[str | None] = mapped_column(String(2))
    # Foto de perfil (solo personal, no clientes): la aceptada y la que espera aceptación. Ver servicios/fotos.py.
    foto_ruta: Mapped[str | None] = mapped_column(String(300))
    foto_pendiente_ruta: Mapped[str | None] = mapped_column(String(300))
    foto_pendiente_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Lo último que eligió en pantallas que lo recuerdan (p. ej. {"vista_tickets": "mios_sin"}): sigue igual al cerrar
    # sesión, en otra ventana o en otro equipo.
    preferencias: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    sesiones_validas_desde: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    intentos_fallidos: Mapped[int] = mapped_column(Integer, default=0)
    bloqueado_hasta: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ultimo_acceso: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    contacto_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("contactos.id", ondelete="SET NULL"))
    externa_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("empresas_externas.id", ondelete="SET NULL"))
    # Solo el rol it_interino: la empresa cliente de la que es el IT. Sin empresa no ve nada (permisos.filtro_tickets).
    empresa_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("empresas.id", ondelete="SET NULL"), index=True)
    # Horario de trabajo: {"dias": [0..6], "inicio": "08:00", "fin": "17:00"}. Desconexión digital (art. 88 LOPDGDD)
    # y «sin registrar» del día. Vacío = el de la empresa.
    horario: Mapped[dict] = mapped_column(JSON, default=dict)
    avisos_correo: Mapped[bool] = mapped_column(Boolean, default=True)
    ntfy_tema: Mapped[str] = mapped_column(String(80), default="")
    # Solo si la persona lo activa: avisos URGENTES también fuera de su horario.
    urgentes_fuera_horario: Mapped[bool] = mapped_column(Boolean, default=False)
    disponible: Mapped[bool] = mapped_column(Boolean, default=True)
    # Registro de jornada (art. 34.9 ET): lo hace el personal propio. Se desactiva para quien no es trabajador por
    # cuenta ajena (socios, autónomos).
    registra_jornada: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # Puede abrir la bóveda de contraseñas (IT interno, 0.24.0). El administrador, siempre. Lo da el administrador.
    acceso_boveda: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    ms_tid: Mapped[str | None] = mapped_column(String(64))
    ms_oid: Mapped[str | None] = mapped_column(String(64))
    creado: Mapped[datetime] = _creado()


class CodigoRecuperacion(Base):
    """Códigos de un solo uso por si se pierde el móvil del doble factor (solo el hash)."""
    __tablename__ = "codigos_recuperacion"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    usuario_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="CASCADE"), index=True)
    hash: Mapped[str] = mapped_column(String(64))
    usado: Mapped[bool] = mapped_column(Boolean, default=False)


class TokenAcceso(Base):
    """Invitación (poner contraseña) o recuperación de contraseña. Solo se guarda el hash; un uso; caduca."""
    __tablename__ = "tokens_acceso"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    usuario_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="CASCADE"), index=True)
    tipo: Mapped[str] = mapped_column(String(20))  # invitacion | recuperar
    hash: Mapped[str] = mapped_column(String(64), index=True)
    caduca: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    usado: Mapped[bool] = mapped_column(Boolean, default=False)
    creado: Mapped[datetime] = _creado()


class Grupo(Base):
    """Grupo o departamento (p. ej. «Sistemas», «Redes»): reparto y supervisión."""
    __tablename__ = "grupos"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    nombre: Mapped[str] = mapped_column(String(80))
    # Reparto automático al entrar un ticket en el grupo: manual | turnos | carga
    reparto: Mapped[str] = mapped_column(String(10), default="manual")
    ultimo_asignado_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    activo: Mapped[bool] = mapped_column(Boolean, default=True)


class GrupoMiembro(Base):
    __tablename__ = "grupo_miembros"
    __table_args__ = (UniqueConstraint("grupo_id", "usuario_id", name="uq_grupo_miembro"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    grupo_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("grupos.id", ondelete="CASCADE"), index=True)
    usuario_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="CASCADE"), index=True)
    # El supervisor de un grupo ve y reparte los tickets del grupo.
    supervisa: Mapped[bool] = mapped_column(Boolean, default=False)


# ================================================================ CLIENTES =======================================

class PoliticaSla(Base):
    """Plazos de respuesta y resolución por prioridad, en tiempo laborable."""
    __tablename__ = "politicas_sla"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    nombre: Mapped[str] = mapped_column(String(80))
    por_defecto: Mapped[bool] = mapped_column(Boolean, default=False)
    # {"urgente": {"respuesta": 30, "resolucion": 240}, "alta": {...}, "media": {...}, "baja": {...}} en minutos
    objetivos: Mapped[dict] = mapped_column(JSON, default=dict)
    # {"dias": [0,1,2,3,4], "inicio": "08:00", "fin": "18:00"}; veinticuatro_siete ignora el horario.
    horario: Mapped[dict] = mapped_column(JSON, default=dict)
    veinticuatro_siete: Mapped[bool] = mapped_column(Boolean, default=False)
    # Festivos, una fecha DD/MM/AAAA por línea.
    festivos: Mapped[str] = mapped_column(Text, default="")


class Sede(Base):
    """Sede (IT interno, opcional): agrupa departamentos, p. ej. cada hotel de una cadena. Migración 0028."""
    __tablename__ = "sedes"
    __table_args__ = (UniqueConstraint("tenant_id", "nombre", name="uq_sede_nombre"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    nombre: Mapped[str] = mapped_column(String(160))
    direccion: Mapped[str] = mapped_column(String(300), default="", server_default="")
    telefono: Mapped[str] = mapped_column(String(40), default="", server_default="")
    activa: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    creado: Mapped[datetime] = _creado()


class UsuarioSede(Base):
    """Sedes de una persona del equipo (IT interno, 0.23.0). Sin ninguna = todas. Quien tiene sedes solo ve lo de esas
    sedes (más lo que no tiene sede y lo que se le asigna a él); el administrador ve siempre todas. Ver servicios/sedes.py."""
    __tablename__ = "usuarios_sedes"
    __table_args__ = (UniqueConstraint("usuario_id", "sede_id", name="uq_usuario_sede"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    usuario_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="CASCADE"), index=True)
    sede_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("sedes.id", ondelete="CASCADE"), index=True)


class Empresa(Base):
    """Empresa cliente (soporte multicliente) o departamento (IT interno: Tenant.tipo == «it_interno»)."""
    __tablename__ = "empresas"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    nombre: Mapped[str] = mapped_column(String(160))
    nif: Mapped[str] = mapped_column(String(20), default="")
    # Dominios de correo (separados por coma): un correo de @dominio se asocia solo a esta empresa.
    dominios_correo: Mapped[str] = mapped_column(String(500), default="")
    direccion: Mapped[str] = mapped_column(String(300), default="")
    telefono: Mapped[str] = mapped_column(String(40), default="")
    notas: Mapped[str] = mapped_column(Text, default="")
    sla_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("politicas_sla.id", ondelete="SET NULL"))
    # Prioridad mínima de sus tickets (contrato preferente): "" | media | alta | urgente
    prioridad_minima: Mapped[str] = mapped_column(String(10), default="")
    # Sin cantidades económicas en MASupport (decisión del 18/10/2026): ni precios ni importes; solo tiempos.
    # Bolsa de horas contratada (minutos; 0 = sin bolsa) y periodo: mensual | anual | total
    bolsa_minutos: Mapped[int] = mapped_column(Integer, default=0)
    bolsa_periodo: Mapped[str] = mapped_column(String(10), default="mensual")
    bolsa_inicio: Mapped[date | None] = mapped_column(Date)
    # Tiempo mínimo facturable y redondeo (minutos; 0 = el de la empresa de soporte).
    minimo_facturable: Mapped[int] = mapped_column(Integer, default=0)
    redondeo_minutos: Mapped[int] = mapped_column(Integer, default=0)
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    # Referencia en el programa del que se importó («freshdesk:123»): evita duplicar al repetir una importación.
    ref_externa: Mapped[str] = mapped_column(String(120), default="", server_default="")
    creado: Mapped[datetime] = _creado()
    # Conexión con el Intune del cliente (Microsoft Graph, permiso de aplicación DeviceManagementManagedDevices.Read.All):
    # inquilino, aplicación y secreto, cifrados. Ver servicios/intune.py.
    intune_cifrado: Mapped[str] = mapped_column(Text, default="", server_default="")
    intune_sincronizado: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    intune_resultado: Mapped[str] = mapped_column(String(300), default="", server_default="")
    # IT interno con sedes activadas: la sede del departamento.
    sede_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("sedes.id", ondelete="SET NULL"), index=True)


class Contacto(Base):
    __tablename__ = "contactos"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    empresa_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("empresas.id", ondelete="SET NULL"), index=True)
    nombre: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(254), default="", index=True)
    telefono: Mapped[str] = mapped_column(String(40), default="")
    cargo: Mapped[str] = mapped_column(String(80), default="")
    # Ve en el portal todos los tickets de su empresa (si no, solo los suyos).
    ve_tickets_empresa: Mapped[bool] = mapped_column(Boolean, default=False)
    # usuario: solo abre y sigue tickets · autorizado: además pide material y acepta presupuestos (pedidos y equipos)
    # · directivo: como autorizado y sus mensajes se destacan al equipo.
    nivel: Mapped[str] = mapped_column(String(12), default="usuario", server_default="usuario")
    # Responsable del cliente: recibe los informes (mensual, de proyecto y de incidencias) de partida.
    recibe_informes: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    # Supresión (art. 32 LOPDGDD): bloqueado = oculto y sin tratar hasta destruirse al acabar el plazo.
    bloqueado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Referencia en el programa del que se importó («freshdesk:123»): evita duplicar al repetir una importación.
    ref_externa: Mapped[str] = mapped_column(String(120), default="", server_default="")
    creado: Mapped[datetime] = _creado()


# ================================================================ TICKETS ========================================

ESTADOS_TICKET = ("nuevo", "abierto", "pendiente", "tercero", "aparcado", "resuelto", "cerrado")
PRIORIDADES = ("baja", "media", "alta", "urgente")


class ContadorTicket(Base):
    __tablename__ = "contadores_ticket"
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    ultimo: Mapped[int] = mapped_column(Integer, default=0)


class Ticket(Base):
    __tablename__ = "tickets"
    __table_args__ = (
        UniqueConstraint("tenant_id", "numero", name="uq_ticket_numero"),
        UniqueConstraint("tenant_id", "codigo", name="uq_ticket_codigo"),
        Index("ix_ticket_numero_anterior", "tenant_id", "numero_anterior"),
        Index("ix_ticket_estado", "tenant_id", "estado"),
        Index("ix_ticket_asignado", "tenant_id", "asignado_id"),
    )
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    numero: Mapped[int] = mapped_column(Integer)
    # Lo que se ve («#12» o, con la numeración elegida por el administrador, «INC-001000»; servicios/numeracion.py).
    # Las rutas y la API siguen usando «numero»; «numero_anterior» es el que tenía antes de renumerar (enlaces y
    # correos antiguos). Migración 0021.
    codigo: Mapped[str] = mapped_column(String(24))
    numero_anterior: Mapped[int | None] = mapped_column(Integer)
    asunto: Mapped[str] = mapped_column(String(250))
    estado: Mapped[str] = mapped_column(String(12), default="nuevo")
    prioridad: Mapped[str] = mapped_column(String(10), default="media")
    origen: Mapped[str] = mapped_column(String(10), default="manual")  # portal | correo | telefono | manual | api
    tipo: Mapped[str] = mapped_column(String(12), default="incidencia")  # incidencia | peticion | consulta | notificacion
    # De qué trata (correo, servidores, hardware…): lista de cada empresa de soporte (tabla categorias).
    categoria_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("categorias.id", ondelete="SET NULL"), index=True)
    empresa_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("empresas.id", ondelete="SET NULL"), index=True)
    contacto_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("contactos.id", ondelete="SET NULL"), index=True)
    asignado_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    grupo_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("grupos.id", ondelete="SET NULL"))
    creado_por_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    creado: Mapped[datetime] = _creado()
    actualizado: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora)
    primera_respuesta_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resuelto_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cerrado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sla_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("politicas_sla.id", ondelete="SET NULL"))
    vence_respuesta: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    vence_resolucion: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # «Pendiente del cliente» detiene el plazo de resolución.
    sla_pausado_desde: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Cómo se resolvió: {"modo": encuesta | resumen | aviso | sin_cliente, "por", "por_id", "en", "minutos", "texto", "ia",
    # "desde": web | movil}. Lo consultan coordinación y administración en la ficha.
    cierre: Mapped[dict | None] = mapped_column(JSON)
    # Por qué espera («Esperando al cliente» o «a un tercero»); lo ve el cliente en el portal.
    motivo_espera: Mapped[str] = mapped_column(String(300), default="", server_default="")
    # Qué espera del equipo: «reabierto» (el cliente respondió a un ticket resuelto o cerrado) o «respuesta» (respondió
    # mientras seguía abierto). Se quita cuando el equipo le contesta o se resuelve. En la lista: rojo y azul.
    atencion: Mapped[str] = mapped_column(String(10), default="", server_default="")
    aviso_sla_enviado: Mapped[str] = mapped_column(String(20), default="")
    etiquetas: Mapped[str] = mapped_column(String(300), default="")
    satisfaccion: Mapped[int | None] = mapped_column(Integer)
    satisfaccion_comentario: Mapped[str] = mapped_column(Text, default="")
    buzon_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("buzones.id", ondelete="SET NULL"))
    # Message-ID del correo que abrió el ticket (hilo de respuestas).
    correo_hilo: Mapped[str] = mapped_column(String(300), default="")
    proyecto_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("proyectos.id", ondelete="SET NULL"), index=True)
    # Asistente: clasificación sugerida por la IA ({"tipo", "prioridad", "grupo_id", "categoria", "motivo", "estado":
    # pendiente|aceptada|descartada}) y marcas de proceso ({"kb": True} = ya se buscó en la base de conocimiento).
    ia: Mapped[dict | None] = mapped_column(JSON)
    # Referencia en el programa del que se importó («freshdesk:123»): evita duplicar al repetir una importación.
    ref_externa: Mapped[str] = mapped_column(String(120), default="", server_default="")
    # Fusionado en otro ticket (el principal): queda cerrado y enlazado; su conversación sigue aquí.
    fusionado_en_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("tickets.id", ondelete="SET NULL"))
    # IT interno con sedes (0.23.0): la del departamento al crearlo o cambiarlo de departamento (evento de abajo); el
    # equipo puede cambiarla a mano. Decide quién lo ve (técnicos de esa sede) y el selector de sede de la cabecera.
    sede_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("sedes.id", ondelete="SET NULL"), index=True)


class Mensaje(Base):
    __tablename__ = "mensajes"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    ticket_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tickets.id", ondelete="CASCADE"), index=True)
    autor_usuario_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    autor_contacto_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("contactos.id", ondelete="SET NULL"))
    autor_nombre: Mapped[str] = mapped_column(String(160), default="")
    # publico | interno | sistema | it (nota del IT interino del cliente: la ven el equipo y el IT interino)
    tipo: Mapped[str] = mapped_column(String(10), default="publico")
    cuerpo: Mapped[str] = mapped_column(Text, default="")
    # HTML de un correo, ya saneado (nh3). Si no hay, se muestra el texto.
    cuerpo_html: Mapped[str] = mapped_column(Text, default="")
    origen: Mapped[str] = mapped_column(String(10), default="web")  # web | correo | api
    correo_message_id: Mapped[str] = mapped_column(String(300), default="")
    creado: Mapped[datetime] = _creado()


class Adjunto(Base):
    __tablename__ = "adjuntos"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    ticket_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("tickets.id", ondelete="CASCADE"), index=True)
    mensaje_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("mensajes.id", ondelete="CASCADE"))
    asistencia_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("asistencias.id", ondelete="CASCADE"), index=True)
    correo_pendiente_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("correos_pendientes.id", ondelete="CASCADE"))
    proyecto_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("proyectos.id", ondelete="CASCADE"), index=True)
    nombre: Mapped[str] = mapped_column(String(200))
    tipo_mime: Mapped[str] = mapped_column(String(100))
    tamano: Mapped[int] = mapped_column(Integer)
    ruta: Mapped[str] = mapped_column(String(300))
    sha256: Mapped[str] = mapped_column(String(64))
    subido_por_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    # Solo visible para el personal (p. ej. adjunto de una nota interna).
    interno: Mapped[bool] = mapped_column(Boolean, default=False)
    creado: Mapped[datetime] = _creado()


class RespuestaPredefinida(Base):
    __tablename__ = "respuestas_predefinidas"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    titulo: Mapped[str] = mapped_column(String(120))
    cuerpo: Mapped[str] = mapped_column(Text)
    creado_por_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    compartida: Mapped[bool] = mapped_column(Boolean, default=True)


# ================================================================ TIEMPO Y AGENDA ================================

class Cronometro(Base):
    """Cronómetro de una persona en un ticket: en marcha o en pausa. Hasta MAX_EN_MARCHA en marcha a la vez por persona
    (p. ej. dos tickets con esperas entre ellos) y los que quiera en pausa. Cada tramo en marcha queda como un
    registro de tiempo al pausar o detener; «acumulado_seg» es lo que lleva sumado este cronómetro."""
    __tablename__ = "cronometros"
    __table_args__ = (UniqueConstraint("tenant_id", "usuario_id", "ticket_id", name="uq_cronometro_ticket"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    usuario_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="CASCADE"))
    ticket_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tickets.id", ondelete="CASCADE"))
    # Inicio del tramo en marcha (en pausa no cuenta).
    inicio: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    estado: Mapped[str] = mapped_column(String(10), default="en_marcha")  # en_marcha | pausado
    acumulado_seg: Mapped[int] = mapped_column(Integer, default=0)
    aviso_enviado: Mapped[bool] = mapped_column(Boolean, default=False)


class RegistroTiempo(Base):
    """Tiempo trabajado en un ticket. «pendiente» hasta que el técnico lo confirma (cierre del día); confirmado = cuenta
    para estadísticas, bolsa de horas y exportación. Lo confirmado solo lo cambia un admin (queda en auditoría)."""
    __tablename__ = "registros_tiempo"
    __table_args__ = (Index("ix_tiempo_usuario_inicio", "tenant_id", "usuario_id", "inicio"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    ticket_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tickets.id", ondelete="CASCADE"), index=True)
    usuario_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="CASCADE"))
    asistencia_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("asistencias.id", ondelete="SET NULL"))
    inicio: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    fin: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    minutos: Mapped[int] = mapped_column(Integer)
    facturable: Mapped[bool] = mapped_column(Boolean, default=True)
    nota: Mapped[str] = mapped_column(String(500), default="")
    origen: Mapped[str] = mapped_column(String(12), default="cronometro")  # cronometro | manual | asistencia
    estado: Mapped[str] = mapped_column(String(12), default="pendiente")  # pendiente | confirmado
    # Parado solo (olvidado): hay que revisarlo antes de confirmar.
    revisar: Mapped[bool] = mapped_column(Boolean, default=False)
    confirmado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    creado: Mapped[datetime] = _creado()


class Cita(Base):
    __tablename__ = "citas"
    __table_args__ = (Index("ix_cita_usuario_inicio", "tenant_id", "usuario_id", "inicio"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    usuario_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="CASCADE"))
    titulo: Mapped[str] = mapped_column(String(160))
    inicio: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    fin: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ticket_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("tickets.id", ondelete="SET NULL"))
    asistencia_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("asistencias.id", ondelete="CASCADE"))
    lugar: Mapped[str] = mapped_column(String(300), default="")
    notas: Mapped[str] = mapped_column(Text, default="")
    aviso_min: Mapped[int] = mapped_column(Integer, default=15)
    avisado: Mapped[bool] = mapped_column(Boolean, default=False)
    creado_por_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))


# ================================================================ ASISTENCIAS ====================================

class EmpresaExterna(Base):
    """Subcontrata: un autónomo (empresa de una persona) o una empresa con varios técnicos."""
    __tablename__ = "empresas_externas"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    nombre: Mapped[str] = mapped_column(String(160))
    tipo: Mapped[str] = mapped_column(String(10), default="empresa")  # autonomo | empresa
    nif: Mapped[str] = mapped_column(String(20), default="")
    email: Mapped[str] = mapped_column(String(254), default="")
    telefono: Mapped[str] = mapped_column(String(40), default="")
    zona: Mapped[str] = mapped_column(String(160), default="")
    notas: Mapped[str] = mapped_column(Text, default="")
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    creado: Mapped[datetime] = _creado()


ESTADOS_ASISTENCIA = ("propuesta", "aceptada", "rechazada", "en_curso", "terminada", "validada", "devuelta", "anulada")


class Asistencia(Base):
    """Intervención presencial o remota de un técnico (externo o propio) con parte firmado por el cliente."""
    __tablename__ = "asistencias"
    __table_args__ = (Index("ix_asistencia_externa", "tenant_id", "externa_id", "estado"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    numero: Mapped[int] = mapped_column(Integer)
    ticket_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tickets.id", ondelete="CASCADE"), index=True)
    externa_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("empresas_externas.id", ondelete="SET NULL"))
    # Quién la hace: técnico externo (de externa_id) o técnico propio. Vacío = la reparte el responsable externo.
    ejecutor_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    modalidad: Mapped[str] = mapped_column(String(12), default="presencial")  # presencial | remota
    estado: Mapped[str] = mapped_column(String(12), default="propuesta")
    fecha_prevista: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duracion_prevista_min: Mapped[int] = mapped_column(Integer, default=60)
    direccion: Mapped[str] = mapped_column(String(300), default="")
    persona_contacto: Mapped[str] = mapped_column(String(160), default="")
    telefono_contacto: Mapped[str] = mapped_column(String(40), default="")
    instrucciones: Mapped[str] = mapped_column(Text, default="")
    motivo_rechazo: Mapped[str] = mapped_column(String(500), default="")
    aceptada_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    llegada_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    salida_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    trabajo_realizado: Mapped[str] = mapped_column(Text, default="")
    materiales: Mapped[str] = mapped_column(Text, default="")
    minutos: Mapped[int] = mapped_column(Integer, default=0)
    desplazamiento: Mapped[bool] = mapped_column(Boolean, default=True)
    # Kilómetros del desplazamiento (ida y vuelta desde el punto de partida). Si la empresa los marca como facturables
    # (a favor del técnico), administración ve el kilometraje de cada técnico.
    km: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Firma electrónica simple (eIDAS art. 25.1): imagen, nombre, fecha y huella del parte firmado.
    firma_ruta: Mapped[str | None] = mapped_column(String(300))
    firmante_nombre: Mapped[str] = mapped_column(String(160), default="")
    firmado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    huella: Mapped[str] = mapped_column(String(64), default="")
    # Equipos entregados, retirados o revisados tal como constaban al firmar (forman parte de la huella).
    equipos_parte: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Quién registró el parte con su usuario (el técnico o el responsable de su externa): recuadro «Técnico» del PDF. 0031.
    parte_por_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    validada_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    validada_por_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    motivo_devolucion: Mapped[str] = mapped_column(String(500), default="")
    creado_por_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    creado: Mapped[datetime] = _creado()


class ContadorAsistencia(Base):
    __tablename__ = "contadores_asistencia"
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    ultimo: Mapped[int] = mapped_column(Integer, default=0)


# ================================================================ AVISOS Y CORREO ================================

class Notificacion(Base):
    __tablename__ = "notificaciones"
    __table_args__ = (Index("ix_notif_usuario", "tenant_id", "usuario_id", "leida"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    usuario_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="CASCADE"))
    titulo: Mapped[str] = mapped_column(String(160))
    texto: Mapped[str] = mapped_column(String(500), default="")
    enlace: Mapped[str] = mapped_column(String(300), default="")
    urgente: Mapped[bool] = mapped_column(Boolean, default=False)
    leida: Mapped[bool] = mapped_column(Boolean, default=False)
    # Desconexión digital: correo y NTFY no salen antes de esta hora (inicio del horario de la persona).
    enviar_desde: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora)
    enviada: Mapped[bool] = mapped_column(Boolean, default=False)
    creado: Mapped[datetime] = _creado()


class Buzon(Base):
    """Buzón de entrada de incidencias. Configuración (servidor, usuario, contraseña o secreto) cifrada."""
    __tablename__ = "buzones"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    nombre: Mapped[str] = mapped_column(String(80))
    direccion: Mapped[str] = mapped_column(String(254))
    tipo: Mapped[str] = mapped_column(String(10))  # imap | m365
    config_cifrada: Mapped[str] = mapped_column(Text, default="")
    grupo_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("grupos.id", ondelete="SET NULL"))
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    # También se usa para enviar los correos de la empresa (respuestas, invitaciones).
    para_envio: Mapped[bool] = mapped_column(Boolean, default=True)
    ultima_lectura: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ultimo_error: Mapped[str] = mapped_column(String(500), default="")


class CorreoPendiente(Base):
    """Bandeja «Por revisar»: correos de remitentes desconocidos y solicitudes de alta en el portal."""
    __tablename__ = "correos_pendientes"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    buzon_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("buzones.id", ondelete="SET NULL"))
    motivo: Mapped[str] = mapped_column(String(20), default="desconocido")  # desconocido | solicitud_alta
    remitente: Mapped[str] = mapped_column(String(254))
    nombre_remitente: Mapped[str] = mapped_column(String(160), default="")
    asunto: Mapped[str] = mapped_column(String(250), default="")
    cuerpo: Mapped[str] = mapped_column(Text, default="")
    cuerpo_html: Mapped[str] = mapped_column(Text, default="")
    message_id: Mapped[str] = mapped_column(String(300), default="")
    datos: Mapped[dict] = mapped_column(JSON, default=dict)
    estado: Mapped[str] = mapped_column(String(12), default="pendiente")  # pendiente | aceptado | descartado
    revisado_por_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    ticket_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("tickets.id", ondelete="SET NULL"))
    recibido: Mapped[datetime] = _creado()


class CorreoProcesado(Base):
    """Message-ID ya leídos (un correo no crea dos tickets aunque se lea dos veces)."""
    __tablename__ = "correos_procesados"
    __table_args__ = (UniqueConstraint("tenant_id", "message_id", name="uq_correo_procesado"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    message_id: Mapped[str] = mapped_column(String(300))
    creado: Mapped[datetime] = _creado()


class CorreoSaliente(Base):
    """Cola de correos a enviar (se reintenta si el servidor de correo falla)."""
    __tablename__ = "correos_salientes"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    para: Mapped[str] = mapped_column(String(254))
    asunto: Mapped[str] = mapped_column(String(300))
    cuerpo: Mapped[str] = mapped_column(Text)
    cabeceras: Mapped[dict] = mapped_column(JSON, default=dict)
    # Un PDF adjunto (los informes aprobados), guardado en el almacén.
    adjunto_ruta: Mapped[str] = mapped_column(String(300), default="", server_default="")
    adjunto_nombre: Mapped[str] = mapped_column(String(200), default="", server_default="")
    intentos: Mapped[int] = mapped_column(Integer, default=0)
    enviado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ultimo_error: Mapped[str] = mapped_column(String(500), default="")
    creado: Mapped[datetime] = _creado()


class ConfigSso(Base):
    """Inicio de sesión con Microsoft (Entra ID) de la empresa de soporte."""
    __tablename__ = "config_sso"
    __table_args__ = (UniqueConstraint("tenant_id", name="uq_config_sso"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    entra_tenant_id: Mapped[str] = mapped_column(String(64))
    client_id: Mapped[str] = mapped_column(String(64))
    secreto_cifrado: Mapped[str] = mapped_column(Text)
    activo: Mapped[bool] = mapped_column(Boolean, default=False)


# ================================================================ MÓVIL ==========================================

class TokenDispositivo(Base):
    __tablename__ = "tokens_dispositivo"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    usuario_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="CASCADE"), index=True)
    nombre: Mapped[str] = mapped_column(String(80))
    prefijo: Mapped[str] = mapped_column(String(16), index=True)
    hash: Mapped[str] = mapped_column(String(64))
    ultimo_uso: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revocado: Mapped[bool] = mapped_column(Boolean, default=False)
    creado: Mapped[datetime] = _creado()


class CodigoVinculacion(Base):
    __tablename__ = "codigos_vinculacion"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    usuario_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="CASCADE"))
    hash: Mapped[str] = mapped_column(String(64), index=True)
    caduca: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    usado: Mapped[bool] = mapped_column(Boolean, default=False)


class OperacionApi(Base):
    """Idempotencia de la APK: una operación repetida (reintento sin cobertura) no se aplica dos veces."""
    __tablename__ = "operaciones_api"
    __table_args__ = (UniqueConstraint("tenant_id", "usuario_id", "clave", name="uq_operacion_api"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    usuario_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="CASCADE"))
    clave: Mapped[str] = mapped_column(String(80))
    respuesta: Mapped[dict] = mapped_column(JSON, default=dict)
    creado: Mapped[datetime] = _creado()


# ================================================================ GESTIÓN IT =====================================
# Inventario de los equipos de cada cliente, pedidos (presupuesto y compra los lleva administración en sus programas:
# aquí solo números, fechas y estados, NUNCA importes), configuración por plantillas y cambios de equipo.

TIPOS_EQUIPO = {"portatil": "Portátil", "sobremesa": "Sobremesa", "monitor": "Monitor", "impresora": "Impresora",
                "movil": "Móvil", "tablet": "Tableta", "servidor": "Servidor", "red": "Red", "periferico": "Periférico",
                "otro": "Otro"}
ESTADOS_EQUIPO = {"por_preparar": "Por preparar", "preparando": "Preparando", "en_uso": "En uso",
                  "reparacion": "En reparación", "retirado": "Retirado"}


class Equipo(Base):
    """Equipo de un cliente. ``contacto_id`` = la persona que lo usa."""
    __tablename__ = "equipos"
    __table_args__ = (Index("ix_equipo_empresa", "tenant_id", "empresa_id", "estado"),
                      Index("ix_equipo_serie", "tenant_id", "numero_serie"))
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    empresa_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("empresas.id", ondelete="CASCADE"))
    tipo: Mapped[str] = mapped_column(String(12), default="portatil")
    marca: Mapped[str] = mapped_column(String(60), default="")
    modelo: Mapped[str] = mapped_column(String(120), default="")
    numero_serie: Mapped[str] = mapped_column(String(80), default="")
    # Número de inventario o etiqueta del cliente.
    etiqueta: Mapped[str] = mapped_column(String(40), default="")
    # Nombre en la red (hostname).
    nombre: Mapped[str] = mapped_column(String(80), default="")
    contacto_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("contactos.id", ondelete="SET NULL"), index=True)
    ubicacion: Mapped[str] = mapped_column(String(160), default="")
    estado: Mapped[str] = mapped_column(String(12), default="en_uso")
    proveedor: Mapped[str] = mapped_column(String(160), default="")
    fecha_compra: Mapped[date | None] = mapped_column(Date)
    garantia_hasta: Mapped[date | None] = mapped_column(Date)
    pedido_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("pedidos.id", ondelete="SET NULL"))
    # Sin contraseñas ni claves aquí: las claves de recuperación se quedan donde estén (Entra, Intune, gestor del cliente).
    notas: Mapped[str] = mapped_column(Text, default="")
    creado: Mapped[datetime] = _creado()
    actualizado: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora)
    # Importado de Intune: su identificador (evita duplicar) y los datos de gestión ({"so", "version", "cumplimiento",
    # "cifrado", "propietario", "ultima_sincronizacion", "usuario"}).
    intune_id: Mapped[str] = mapped_column(String(64), default="", server_default="")
    intune: Mapped[dict | None] = mapped_column(JSON)
    # IT interno con sedes (0.23.0): dónde está físicamente. De partida, la de su departamento (evento de abajo); se
    # cambia a mano (un portátil que va a otro hotel) y queda en su historial.
    sede_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("sedes.id", ondelete="SET NULL"), index=True)
    # Ciclo de vida (IT interno, 0.25.0): cuándo toca renovarlo, y qué día se avisó del fin de la garantía o de la
    # renovación (para no repetir el aviso; se vacía si se cambia la fecha).
    renovacion_prevista: Mapped[date | None] = mapped_column(Date)
    aviso_garantia_en: Mapped[date | None] = mapped_column(Date)
    aviso_renovacion_en: Mapped[date | None] = mapped_column(Date)


class EquipoEvento(Base):
    """Historial del equipo: alta, cambios de persona o estado, configuraciones, asistencias, cambios, borrado."""
    __tablename__ = "equipo_eventos"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    equipo_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("equipos.id", ondelete="CASCADE"), index=True)
    tipo: Mapped[str] = mapped_column(String(16))
    texto: Mapped[str] = mapped_column(String(500), default="")
    usuario_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    usuario_nombre: Mapped[str] = mapped_column(String(160), default="")
    ticket_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("tickets.id", ondelete="SET NULL"))
    asistencia_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("asistencias.id", ondelete="SET NULL"))
    creado: Mapped[datetime] = _creado()


class TicketEquipo(Base):
    __tablename__ = "ticket_equipos"
    __table_args__ = (UniqueConstraint("ticket_id", "equipo_id", name="uq_ticket_equipo"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    ticket_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tickets.id", ondelete="CASCADE"), index=True)
    equipo_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("equipos.id", ondelete="CASCADE"), index=True)


PAPELES_EQUIPO = {"afectado": "Revisado", "instalado": "Entregado", "retirado": "Retirado"}


class AsistenciaEquipo(Base):
    """Equipos de una asistencia. Con el parte firmado, «instalado» pasa a en uso y «retirado» a retirado."""
    __tablename__ = "asistencia_equipos"
    __table_args__ = (UniqueConstraint("asistencia_id", "equipo_id", name="uq_asistencia_equipo"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    asistencia_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("asistencias.id", ondelete="CASCADE"), index=True)
    equipo_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("equipos.id", ondelete="CASCADE"), index=True)
    papel: Mapped[str] = mapped_column(String(10), default="afectado")


from app.vocabulario import SegunTipo  # noqa: E402

ESTADOS_PEDIDO = SegunTipo({"solicitado": "En administración", "presupuestado": "Pendiente del cliente", "aceptado": "Aceptado",
                            "rechazado": "Rechazado", "pedido": "Pedido al proveedor", "parcial": "Recibido en parte",
                            "recibido": "Recibido", "cancelado": "Cancelado"},
                           {"presupuestado": "Pendiente de aprobación", "aceptado": "Aprobado"})
MOTIVOS_PEDIDO = {"equipo_nuevo": "Equipo nuevo", "sustitucion": "Cambio de equipo", "ampliacion": "Ampliación",
                  "material": "Material", "otro": "Otro"}


class ContadorPedido(Base):
    __tablename__ = "contadores_pedido"
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    ultimo: Mapped[int] = mapped_column(Integer, default=0)


class Pedido(Base):
    """Solicitud de material para un cliente: soporte la crea, administración registra presupuesto, aceptación y
    pedido al proveedor (en sus programas) y soporte recibe el material. Sin importes."""
    __tablename__ = "pedidos"
    __table_args__ = (UniqueConstraint("tenant_id", "numero", name="uq_pedido_numero"),
                      Index("ix_pedido_estado", "tenant_id", "estado"))
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    numero: Mapped[int] = mapped_column(Integer)
    empresa_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("empresas.id", ondelete="CASCADE"), index=True)
    # Para quién es (persona del cliente).
    contacto_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("contactos.id", ondelete="SET NULL"))
    ticket_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("tickets.id", ondelete="SET NULL"), index=True)
    motivo: Mapped[str] = mapped_column(String(12), default="material")
    descripcion: Mapped[str] = mapped_column(Text, default="")
    estado: Mapped[str] = mapped_column(String(16), default="solicitado")
    solicitado_por_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    numero_presupuesto: Mapped[str] = mapped_column(String(60), default="")
    presupuestado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    aceptado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Persona del cliente que dio el visto bueno.
    aceptado_por: Mapped[str] = mapped_column(String(160), default="")
    motivo_rechazo: Mapped[str] = mapped_column(String(500), default="")
    proveedor: Mapped[str] = mapped_column(String(160), default="")
    numero_pedido_proveedor: Mapped[str] = mapped_column(String(60), default="")
    pedido_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    entrega_prevista: Mapped[date | None] = mapped_column(Date)
    recibido_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    motivo_cancelacion: Mapped[str] = mapped_column(String(500), default="")
    creado: Mapped[datetime] = _creado()
    actualizado: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora)


class LineaPedido(Base):
    __tablename__ = "lineas_pedido"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    pedido_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("pedidos.id", ondelete="CASCADE"), index=True)
    orden: Mapped[int] = mapped_column(Integer, default=0)
    descripcion: Mapped[str] = mapped_column(String(300))
    cantidad: Mapped[int] = mapped_column(Integer, default=1)
    recibidas: Mapped[int] = mapped_column(Integer, default=0)
    # Tipo de equipo si cada unidad recibida entra en el inventario; vacío = material sin inventario.
    tipo_equipo: Mapped[str] = mapped_column(String(12), default="")


class AsistenciaPedido(Base):
    """Material que necesita una asistencia: mientras no llegue, no se puede empezar."""
    __tablename__ = "asistencia_pedidos"
    __table_args__ = (UniqueConstraint("asistencia_id", "pedido_id", name="uq_asistencia_pedido"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    asistencia_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("asistencias.id", ondelete="CASCADE"), index=True)
    pedido_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("pedidos.id", ondelete="CASCADE"), index=True)


class PlantillaConfig(Base):
    """Lista de pasos para preparar un equipo (por tipo y, si se quiere, solo para un cliente)."""
    __tablename__ = "plantillas_config"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    nombre: Mapped[str] = mapped_column(String(120))
    tipo_equipo: Mapped[str] = mapped_column(String(12), default="")
    empresa_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("empresas.id", ondelete="CASCADE"))
    pasos: Mapped[list] = mapped_column(JSON, default=list)
    activa: Mapped[bool] = mapped_column(Boolean, default=True)
    creado: Mapped[datetime] = _creado()


class ConfiguracionEquipo(Base):
    """Una configuración hecha (o en curso) sobre un equipo: copia de los pasos de la plantilla y quién hizo cada uno."""
    __tablename__ = "configuraciones_equipo"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    equipo_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("equipos.id", ondelete="CASCADE"), index=True)
    plantilla_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("plantillas_config.id", ondelete="SET NULL"))
    nombre: Mapped[str] = mapped_column(String(120))
    # [{"texto": str, "hecho": bool, "por": str, "en": iso, "nota": str}]
    pasos: Mapped[list] = mapped_column(JSON, default=list)
    estado: Mapped[str] = mapped_column(String(10), default="en_curso")  # en_curso | terminada
    asistencia_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("asistencias.id", ondelete="SET NULL"))
    tecnico_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    iniciada: Mapped[datetime] = _creado()
    terminada_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


METODOS_BORRADO = {"criptografico": "Borrado criptográfico (cifrado y borrado de la clave)",
                   "sobrescritura": "Sobrescritura completa del disco",
                   "fabrica": "Restablecimiento de fábrica (móvil o tableta)",
                   "destruccion": "Destrucción física del disco", "no_aplica": "No guarda datos"}
DESTINOS_EQUIPO = {"devolucion": "Devolución (proveedor o renting)", "reutilizacion": "Reutilización en el cliente",
                   "reciclaje": "Reciclaje (gestor de residuos)", "guardado": "Lo guarda el cliente"}


class CambioEquipo(Base):
    """Sustitución de un equipo por otro: copia de datos, entrega, borrado seguro del viejo y su destino."""
    __tablename__ = "cambios_equipo"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    empresa_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("empresas.id", ondelete="CASCADE"), index=True)
    contacto_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("contactos.id", ondelete="SET NULL"))
    equipo_sale_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("equipos.id", ondelete="SET NULL"))
    equipo_entra_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("equipos.id", ondelete="SET NULL"))
    asistencia_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("asistencias.id", ondelete="SET NULL"))
    ticket_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("tickets.id", ondelete="SET NULL"))
    estado: Mapped[str] = mapped_column(String(10), default="abierto")  # abierto | terminado | anulado
    datos_copiados_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    datos_copiados_por: Mapped[str] = mapped_column(String(160), default="")
    datos_nota: Mapped[str] = mapped_column(String(500), default="")
    entregado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    entregado_por: Mapped[str] = mapped_column(String(160), default="")
    # Borrado seguro del equipo que sale (RGPD art. 32): método, quién y cuándo; justificante en PDF.
    borrado_metodo: Mapped[str] = mapped_column(String(16), default="")
    borrado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    borrado_por: Mapped[str] = mapped_column(String(160), default="")
    borrado_nota: Mapped[str] = mapped_column(String(500), default="")
    destino: Mapped[str] = mapped_column(String(16), default="")
    creado_por_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    creado: Mapped[datetime] = _creado()
    terminado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ======================================================= BASE DE CONOCIMIENTO E IA =============================

ESTADOS_ARTICULO = {"borrador": "Borrador", "publicado": "Publicado", "archivado": "Archivado"}
ORIGENES_ARTICULO = {"semilla": "Base inicial", "ia": "Propuesto por la IA", "ticket": "Desde un ticket", "manual": "Escrito a mano",
                     "importado": "Importado"}


class ArticuloConocimiento(Base):
    """Error o consulta recurrente con su solución. De cada empresa de soporte (nunca se comparte entre empresas: sus
    tickets son datos de sus clientes, RGPD art. 28.3.a). Sin datos personales de clientes."""
    __tablename__ = "articulos_conocimiento"
    __table_args__ = (Index("ix_articulo_estado", "tenant_id", "estado"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    titulo: Mapped[str] = mapped_column(String(200))
    sintomas: Mapped[str] = mapped_column(Text, default="")
    causa: Mapped[str] = mapped_column(Text, default="")
    # Cada artículo tiene DOS soluciones (orden del usuario, 18/10/2026): la INTERNA (siempre el equipo; los contactos solo
    # si su nivel está en «niveles_ver») y la A MOSTRAR (la ven siempre los contactos en el portal). Migración 0028.
    solucion: Mapped[str] = mapped_column(Text, default="")
    solucion_mostrar: Mapped[str] = mapped_column(Text, default="", server_default="")
    categoria: Mapped[str] = mapped_column(String(60), default="")
    etiquetas: Mapped[str] = mapped_column(String(300), default="")
    # Programas, equipos o servicios a los que afecta (p. ej. «Outlook, Microsoft 365»).
    ambito: Mapped[str] = mapped_column(String(200), default="")
    estado: Mapped[str] = mapped_column(String(10), default="borrador")
    # Desde la 0.19.6 solo es un reflejo de «tiene solución a mostrar» (lo usan la exportación y la importación).
    publico: Mapped[bool] = mapped_column(Boolean, default=False)
    # Niveles de contacto que también ven la solución INTERNA, entre comas y con comas a los lados («,autorizado,»).
    niveles_ver: Mapped[str] = mapped_column(String(60), default="", server_default="")
    origen: Mapped[str] = mapped_column(String(10), default="manual")
    ticket_origen_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("tickets.id", ondelete="SET NULL"))
    creado_por_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    revisado_por_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    creado: Mapped[datetime] = _creado()
    actualizado: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora)
    # Uso real: veces que se ha aplicado a un ticket, cuántas sirvió y cuántas no, y la última.
    usos: Mapped[int] = mapped_column(Integer, default=0)
    aciertos: Mapped[int] = mapped_column(Integer, default=0)
    fallos: Mapped[int] = mapped_column(Integer, default=0)
    ultima_vez: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Referencia en el programa del que se importó («freshdesk:123»): evita duplicar al repetir una importación.
    ref_externa: Mapped[str] = mapped_column(String(120), default="", server_default="")


class TicketArticulo(Base):
    """Artículo relacionado con un ticket: automático (parecido) o marcado por el técnico, con si sirvió."""
    __tablename__ = "ticket_articulos"
    __table_args__ = (UniqueConstraint("ticket_id", "articulo_id", name="uq_ticket_articulo"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    ticket_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tickets.id", ondelete="CASCADE"), index=True)
    articulo_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("articulos_conocimiento.id", ondelete="CASCADE"), index=True)
    automatico: Mapped[bool] = mapped_column(Boolean, default=True)
    resultado: Mapped[str] = mapped_column(String(10), default="")  # "" | sirvio | no_sirvio
    por_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    creado: Mapped[datetime] = _creado()


class UsoIA(Base):
    """Cada llamada al proveedor de IA: para el límite mensual, el coste y la auditoría."""
    __tablename__ = "usos_ia"
    __table_args__ = (Index("ix_uso_ia_creado", "tenant_id", "creado"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    usuario_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    ticket_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("tickets.id", ondelete="SET NULL"))
    funcion: Mapped[str] = mapped_column(String(20))  # clasificar | analizar | borrador | resumen | articulo | prueba
    proveedor: Mapped[str] = mapped_column(String(20), default="")
    modelo: Mapped[str] = mapped_column(String(80), default="")
    tokens_entrada: Mapped[int] = mapped_column(Integer, default=0)
    tokens_salida: Mapped[int] = mapped_column(Integer, default=0)
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    error: Mapped[str] = mapped_column(String(300), default="")
    creado: Mapped[datetime] = _creado()


# ================================================================ PROYECTOS ======================================

ESTADOS_PROYECTO = {"propuesta": "Propuesta", "aprobado": "Aprobado", "en_curso": "En curso", "terminado": "Terminado",
                    "cancelado": "Cancelado"}


class Proyecto(Base):
    """Trabajo con presupuesto de horas que agrupa varios tickets (y sus asistencias y pedidos). Solo tiempos, nunca
    importes. Lo ve el equipo; al cliente se le envía un informe. El tiempo de sus tickets cuenta para el proyecto y no
    para la bolsa de horas del cliente."""
    __tablename__ = "proyectos"
    __table_args__ = (UniqueConstraint("tenant_id", "numero", name="uq_proyecto_numero"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    numero: Mapped[int] = mapped_column(Integer)
    nombre: Mapped[str] = mapped_column(String(160))
    empresa_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("empresas.id", ondelete="CASCADE"), index=True)
    descripcion: Mapped[str] = mapped_column(Text, default="")
    responsable_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    estado: Mapped[str] = mapped_column(String(10), default="propuesta")
    minutos_presupuestados: Mapped[int] = mapped_column(Integer, default=0)
    fecha_inicio: Mapped[date | None] = mapped_column(Date)
    fecha_fin: Mapped[date | None] = mapped_column(Date)
    referencia: Mapped[str] = mapped_column(String(80), default="")  # nº de presupuesto o de pedido del cliente
    aviso_nivel: Mapped[int] = mapped_column(Integer, default=0)  # 0, 80 o 100: aviso de consumo ya enviado
    creado_por_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    creado: Mapped[datetime] = _creado()
    cerrado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Información para el equipo del proyecto (no sale en el informe del cliente): accesos, contactos, decisiones…
    notas_equipo: Mapped[str] = mapped_column(Text, default="", server_default="")


class ProyectoTecnico(Base):
    """Técnicos asignados a un proyecto: ven su ficha (datos, notas del equipo, archivos y tickets) aunque no tengan
    tickets suyos en él."""
    __tablename__ = "proyecto_tecnicos"
    __table_args__ = (UniqueConstraint("proyecto_id", "usuario_id", name="uq_proyecto_tecnico"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    proyecto_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("proyectos.id", ondelete="CASCADE"), index=True)
    usuario_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="CASCADE"), index=True)


class DiagnosticoEquipo(Base):
    """Datos técnicos del equipo de un cliente, enviados por la herramienta de diagnóstico que descarga desde el portal
    (código de un solo uso, 2 horas). Solo datos técnicos; el cliente ve antes qué se recoge."""
    __tablename__ = "diagnosticos_equipo"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    usuario_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    caduca: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    recibido_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    datos: Mapped[dict | None] = mapped_column(JSON)
    ticket_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("tickets.id", ondelete="SET NULL"))
    creado: Mapped[datetime] = _creado()


# ================================================================ AUDITORÍA ======================================

class Auditoria(Base):
    __tablename__ = "auditoria"
    __table_args__ = (Index("ix_auditoria_creado", "tenant_id", "creado"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    usuario_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    usuario_nombre: Mapped[str] = mapped_column(String(160), default="")
    accion: Mapped[str] = mapped_column(String(60))
    objeto: Mapped[str] = mapped_column(String(40), default="")
    objeto_id: Mapped[str] = mapped_column(String(40), default="")
    detalle: Mapped[dict] = mapped_column(JSON, default=dict)
    ip: Mapped[str | None] = mapped_column(String(45))
    creado: Mapped[datetime] = _creado()



TIPOS_FICHAJE = {"entrada": "Entrada", "pausa": "Inicio de pausa", "reanudar": "Fin de pausa", "salida": "Salida",
                 "anulacion": "Anulación"}


class Fichaje(Base):
    """Registro diario de jornada (art. 34.9 del Estatuto de los Trabajadores). Cada fila es un evento y NO se modifica
    ni se borra (lo impide la base de datos): un error se arregla con una corrección aprobada, que añade un evento
    nuevo o anula uno anterior, y queda todo a la vista. Cada evento lleva la huella del anterior de la misma persona,
    así se nota si alguien altera la cadena. Se conserva 4 años. Sin ubicación ni datos biométricos."""
    __tablename__ = "fichajes"
    __table_args__ = (Index("ix_fichaje_usuario_momento", "tenant_id", "usuario_id", "momento"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    usuario_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="RESTRICT"))
    usuario_nombre: Mapped[str] = mapped_column(String(120), default="")
    tipo: Mapped[str] = mapped_column(String(10))  # entrada | pausa | reanudar | salida | anulacion
    momento: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # hora del hecho
    registrado: Mapped[datetime] = _creado()  # hora en que llegó al servidor
    origen: Mapped[str] = mapped_column(String(12), default="web")  # web | app | correccion
    ip: Mapped[str | None] = mapped_column(String(45))
    motivo: Mapped[str] = mapped_column(String(300), default="")
    anula_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("fichajes.id"))
    correccion_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    anterior: Mapped[str] = mapped_column(String(64), default="")
    huella: Mapped[str] = mapped_column(String(64), default="")


class CorreccionFichaje(Base):
    """Petición de corrección del registro de jornada. La pide la persona (la aprueba coordinación) o coordinación
    (la acepta la persona). Nunca cambia lo registrado: al aprobarse añade o anula un evento."""
    __tablename__ = "correcciones_fichaje"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    usuario_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="RESTRICT"), index=True)
    solicitado_por_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    accion: Mapped[str] = mapped_column(String(8))  # anadir | anular
    tipo: Mapped[str] = mapped_column(String(10), default="")  # el evento que se añade
    momento: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fichaje_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("fichajes.id"))  # el que se anula
    motivo: Mapped[str] = mapped_column(String(500))
    estado: Mapped[str] = mapped_column(String(10), default="pendiente")  # pendiente | aprobada | rechazada
    revisado_por_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    revisado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    respuesta: Mapped[str] = mapped_column(String(500), default="")
    creado: Mapped[datetime] = _creado()



NIVELES_CONTACTO = {"usuario": "Usuario", "autorizado": "Autorizado", "directivo": "Directivo"}


class TicketCopia(Base):
    """Personas en copia de un ticket: contactos (de la misma empresa: pueden verlo en el portal) o correos externos.
    Reciben por correo los mensajes públicos; nunca las notas internas."""
    __tablename__ = "ticket_copias"
    __table_args__ = (UniqueConstraint("ticket_id", "email", name="uq_ticket_copia"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    ticket_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tickets.id", ondelete="CASCADE"), index=True)
    contacto_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("contactos.id", ondelete="CASCADE"), index=True)
    email: Mapped[str] = mapped_column(String(254))
    nombre: Mapped[str] = mapped_column(String(160), default="")
    puesto_por: Mapped[str] = mapped_column(String(160), default="")
    creado: Mapped[datetime] = _creado()


class Categoria(Base):
    """Categoría de ticket (de qué trata). Lista de cada empresa de soporte; desactivada = no sale en los desplegables."""
    __tablename__ = "categorias"
    __table_args__ = (UniqueConstraint("tenant_id", "nombre", name="uq_categoria_nombre"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    nombre: Mapped[str] = mapped_column(String(60))
    orden: Mapped[int] = mapped_column(Integer, default=0)
    activa: Mapped[bool] = mapped_column(Boolean, default=True)
    creado: Mapped[datetime] = _creado()


class Importacion(Base):
    """Importación de datos desde otro programa (archivo o conexión directa). La conexión directa la procesa el proceso
    «trabajos» por tramos (se puede retomar); la clave de la API va cifrada y se borra al terminar."""
    __tablename__ = "importaciones"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    creado_por_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    # archivo | freshdesk | zendesk
    via: Mapped[str] = mapped_column(String(12))
    # Programa de origen detectado o elegido (freshdesk, zendesk, jira, glpi, …, masupport, generico)
    programa: Mapped[str] = mapped_column(String(20), default="generico")
    nombre: Mapped[str] = mapped_column(String(200), default="")
    # revision (archivo subido, falta confirmar) | pendiente | en_curso | terminada | error | cancelada
    estado: Mapped[str] = mapped_column(String(10), default="revision")
    # Qué traer en la conexión directa: ["empresas", "contactos", "tickets", "conocimiento"]
    que: Mapped[list] = mapped_column(JSON, default=list)
    # Conjuntos leídos del archivo con su asignación de columnas: [{"tipo", "hoja", "columnas", "asignacion"}]
    conjuntos: Mapped[list] = mapped_column(JSON, default=list)
    # Contadores ({"tickets": {"nuevos": n, "ya": n}, ...}), cursor para retomar y errores de filas sueltas.
    progreso: Mapped[dict] = mapped_column(JSON, default=dict)
    registro: Mapped[str] = mapped_column(Text, default="")
    credenciales: Mapped[str] = mapped_column(Text, default="")  # cifradas; se vacían al terminar
    archivo: Mapped[str] = mapped_column(String(300), default="")  # ruta relativa en el almacén; se borra al terminar
    creado: Mapped[datetime] = _creado()
    terminado: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Documento(Base):
    """Documentación que administración envía al personal (nóminas, vacaciones, avisos, información administrativa).
    El archivo va cifrado en el almacén; un envío no se borra: se retira y queda constancia."""
    __tablename__ = "documentos"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    tipo: Mapped[str] = mapped_column(String(15))  # nomina | vacaciones | aviso | informacion | otro
    titulo: Mapped[str] = mapped_column(String(200))
    texto: Mapped[str] = mapped_column(Text, default="")
    # Además de «He leído», pedir «Acepto / Recibí conforme» (o «No conforme» con motivo).
    pide_aceptacion: Mapped[bool] = mapped_column(Boolean, default=False)
    archivo_nombre: Mapped[str] = mapped_column(String(200), default="")
    archivo_mime: Mapped[str] = mapped_column(String(100), default="")
    archivo_tamano: Mapped[int] = mapped_column(Integer, default=0)
    archivo_ruta: Mapped[str] = mapped_column(String(300), default="")
    archivo_sha256: Mapped[str] = mapped_column(String(64), default="")  # del archivo original, sin cifrar
    enviado_por_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    retirado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retirado_por_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    creado: Mapped[datetime] = _creado()


class DocumentoDestinatario(Base):
    """Cada persona que recibe un documento, con la fecha y hora de cada paso (abrir, leer, aceptar) y desde qué IP."""
    __tablename__ = "documento_destinatarios"
    __table_args__ = (UniqueConstraint("documento_id", "usuario_id", name="uq_documento_destinatario"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    documento_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("documentos.id", ondelete="CASCADE"), index=True)
    usuario_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="CASCADE"), index=True)
    abierto_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    leido_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    leido_ip: Mapped[str] = mapped_column(String(45), default="")
    respuesta: Mapped[str] = mapped_column(String(12), default="")  # acepto | no_conforme
    respuesta_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    respuesta_ip: Mapped[str] = mapped_column(String(45), default="")
    comentario: Mapped[str] = mapped_column(Text, default="")
    # Cuándo se avisó a administración de que seguía sin leer (una sola vez).
    aviso_sin_leer_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Escalado(Base):
    """Escalado de un ticket a coordinación (apoyo técnico, administración, soporte externo, conflicto u otros), con su
    motivo. Uno abierto como mucho por ticket; queda el historial. Los de «administración» los ve también ese rol."""
    __tablename__ = "escalados"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    ticket_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tickets.id", ondelete="CASCADE"), index=True)
    tipo: Mapped[str] = mapped_column(String(15))  # apoyo | administracion | externo | conflicto | otros
    motivo: Mapped[str] = mapped_column(Text)
    por_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    creado: Mapped[datetime] = _creado()
    atendido_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    atendido_por_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    respuesta: Mapped[str] = mapped_column(Text, default="")


class AvisoConflicto(Base):
    """Aviso PERMANENTE para el administrador de un escalado por «Situación de conflicto» (orden del usuario, 18/10/2026).

    No desaparece aunque coordinación atienda el escalado, se resuelva el ticket o se borre el escalado o el ticket: guarda
    los datos del ticket al escalar y, si el ticket se borra, una CAPTURA de todo lo que tenía en ese momento (como la
    auditoría). Mientras el ticket exista, se enlaza al ticket normal. Solo lo ve el administrador."""
    __tablename__ = "avisos_conflicto"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    ticket_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("tickets.id", ondelete="SET NULL"), index=True)
    escalado_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("escalados.id", ondelete="SET NULL"))
    ticket_codigo: Mapped[str] = mapped_column(String(24), default="")
    ticket_asunto: Mapped[str] = mapped_column(String(250), default="")
    empresa_nombre: Mapped[str] = mapped_column(String(200), default="")
    tecnico_nombre: Mapped[str] = mapped_column(String(160), default="")
    por_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    por_nombre: Mapped[str] = mapped_column(String(160), default="")
    motivo: Mapped[str] = mapped_column(Text, default="")
    creado: Mapped[datetime] = _creado()
    # Captura al borrarse el ticket: {"ticket": {...}, "mensajes": [...], "escalados": [...], "tiempo": [...]}.
    captura: Mapped[dict | None] = mapped_column(JSON)
    capturado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # El administrador lo marca como revisado (sigue en la lista, en el apartado de revisados).
    revisado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revisado_por_nombre: Mapped[str] = mapped_column(String(160), default="")
    # Supresión de contactos cuyos datos están en la captura: el administrador decide anonimizar o conservar (servicios/conflictos).
    rgpd: Mapped[list | None] = mapped_column(JSON)


class TicketMarca(Base):
    """Marca personal de una persona en un ticket: «destacado» (con sus observaciones) o «seguimiento» (admin y
    coordinación: se le avisa de cualquier cambio en una sección propia). Se puede archivar o quitar."""
    __tablename__ = "ticket_marcas"
    __table_args__ = (UniqueConstraint("usuario_id", "ticket_id", "tipo", name="uq_ticket_marca"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    usuario_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="CASCADE"), index=True)
    ticket_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tickets.id", ondelete="CASCADE"), index=True)
    tipo: Mapped[str] = mapped_column(String(12))  # destacado | seguimiento
    nota: Mapped[str] = mapped_column(Text, default="")
    archivado: Mapped[bool] = mapped_column(Boolean, default=False)
    creado: Mapped[datetime] = _creado()


class TicketNovedad(Base):
    """Cambio en un ticket en seguimiento, para quien lo sigue (sección «Seguimiento», aparte de los avisos)."""
    __tablename__ = "ticket_novedades"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    usuario_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="CASCADE"), index=True)
    ticket_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tickets.id", ondelete="CASCADE"), index=True)
    texto: Mapped[str] = mapped_column(String(300))
    leida: Mapped[bool] = mapped_column(Boolean, default=False)
    creado: Mapped[datetime] = _creado()


class Informe(Base):
    """Informe en PDF para un cliente: mensual de una empresa, de un proyecto o de un ticket. Lo prepara administración
    (o coordinación) y no sale sin la aprobación de un coordinador o administrador. Al pedirla, el PDF queda guardado con
    su huella: lo aprobado es exactamente lo que se envía. Ver servicios/informes.py."""
    __tablename__ = "informes"
    __table_args__ = (UniqueConstraint("tenant_id", "numero", name="uq_informe_numero"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    numero: Mapped[int] = mapped_column(Integer)
    tipo: Mapped[str] = mapped_column(String(10))  # mensual | proyecto | ticket
    # Un departamento/empresa; o, en IT interno con sedes, vacío y la sede entera en «sede_id» (solo mensual). 0028.
    empresa_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("empresas.id", ondelete="CASCADE"), index=True)
    sede_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("sedes.id", ondelete="CASCADE"), index=True)
    proyecto_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("proyectos.id", ondelete="CASCADE"))
    ticket_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("tickets.id", ondelete="CASCADE"))
    desde: Mapped[date | None] = mapped_column(Date)
    hasta: Mapped[date | None] = mapped_column(Date)
    nota: Mapped[str] = mapped_column(Text, default="")
    destinatarios: Mapped[list] = mapped_column(JSON, default=list)
    estado: Mapped[str] = mapped_column(String(10), default="borrador")  # borrador | pendiente | enviado
    creado_por_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    creado: Mapped[datetime] = _creado()
    solicitado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revisado_por_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    revisado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    motivo_rechazo: Mapped[str] = mapped_column(Text, default="")
    enviado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pdf_ruta: Mapped[str | None] = mapped_column(String(300))
    pdf_sha256: Mapped[str] = mapped_column(String(64), default="")


# ================================================================ CUENTAS Y BÓVEDA (IT interno, 0.24.0) ===========

TIPOS_CUENTA = {"microsoft365": "Microsoft 365", "correo": "Correo", "dominio": "Dominio / Windows", "aplicacion": "Aplicación",
                "vpn": "VPN", "wifi": "Wifi", "otro": "Otro"}
ESTADOS_CUENTA = {"activa": "Activa", "bloqueada": "Bloqueada", "baja": "De baja"}


class Cuenta(Base):
    """Cuenta de acceso de un empleado (Microsoft 365, correo, dominio, ERP, VPN…) o compartida de un departamento o sede
    (wifi, cuenta de servicio). SIN contraseña: las claves van cifradas en la bóveda (Credencial), que el servidor no puede
    leer. Las de Microsoft 365 se pueden importar de Entra ID (origen «entra»; licencias, doble factor y último acceso si
    Microsoft los da)."""
    __tablename__ = "cuentas"
    __table_args__ = (Index("ix_cuenta_contacto", "tenant_id", "contacto_id"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    contacto_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("contactos.id", ondelete="SET NULL"))
    empresa_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("empresas.id", ondelete="SET NULL"), index=True)
    sede_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("sedes.id", ondelete="SET NULL"), index=True)
    tipo: Mapped[str] = mapped_column(String(14), default="otro")
    servicio: Mapped[str] = mapped_column(String(120), default="")
    usuario: Mapped[str] = mapped_column(String(254), default="")
    correo: Mapped[str] = mapped_column(String(254), default="")
    licencias: Mapped[str] = mapped_column(String(500), default="")
    # Doble factor: "si", "no" o "" (no se sabe).
    mfa: Mapped[str] = mapped_column(String(2), default="")
    estado: Mapped[str] = mapped_column(String(10), default="activa")
    ultimo_acceso: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    origen: Mapped[str] = mapped_column(String(8), default="manual")
    ref_externa: Mapped[str] = mapped_column(String(120), default="", server_default="")
    notas: Mapped[str] = mapped_column(Text, default="")
    creado: Mapped[datetime] = _creado()
    actualizado: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora)


class Boveda(Base):
    """Bóveda de contraseñas de la empresa (0.24.0). Se cifra y descifra EN EL NAVEGADOR (WebCrypto): la frase de la bóveda
    nunca llega al servidor. Aquí solo se guarda la sal y la clave de datos envuelta (AES-GCM) con la clave que sale de la
    frase (PBKDF2-SHA256). Sin la frase no se puede abrir nada, tampoco desde el servidor o una copia de seguridad."""
    __tablename__ = "bovedas"
    __table_args__ = (UniqueConstraint("tenant_id", name="uq_boveda_empresa"),)
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    sal: Mapped[str] = mapped_column(String(64))
    iteraciones: Mapped[int] = mapped_column(Integer)
    clave_envuelta: Mapped[str] = mapped_column(Text)
    creada_por_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    creado: Mapped[datetime] = _creado()
    frase_cambiada: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Credencial(Base):
    """Entrada de la bóveda: título y a qué va unida en claro (para buscar y ordenar); usuario, contraseña, dirección y
    notas, cifrados en el navegador («cifrado»: base64 de iv + texto cifrado AES-GCM de un JSON). Abrir una = auditado."""
    __tablename__ = "credenciales"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    titulo: Mapped[str] = mapped_column(String(160))
    cuenta_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("cuentas.id", ondelete="SET NULL"), index=True)
    equipo_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("equipos.id", ondelete="SET NULL"), index=True)
    contacto_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("contactos.id", ondelete="SET NULL"), index=True)
    sede_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("sedes.id", ondelete="SET NULL"), index=True)
    cifrado: Mapped[str] = mapped_column(Text)
    creado_por_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    creado: Mapped[datetime] = _creado()
    actualizado: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=ahora)
    actualizado_por_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))


# ================================================================ CICLO DE VIDA (IT interno, 0.25.0) ===============

TIPOS_LICENCIA = {"suscripcion": "Suscripción", "perpetua": "Perpetua", "volumen": "Por volumen", "oem": "OEM (con el equipo)"}


class Licencia(Base):
    """Licencia de software: cuántos puestos hay, a quién o a qué equipo está asignada y cuándo caduca (con aviso). Sin
    importes ni claves: la clave de producto, si se guarda, va en la bóveda."""
    __tablename__ = "licencias"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    producto: Mapped[str] = mapped_column(String(160))
    proveedor: Mapped[str] = mapped_column(String(160), default="")
    tipo: Mapped[str] = mapped_column(String(12), default="suscripcion")
    puestos: Mapped[int] = mapped_column(Integer, default=1)
    caduca: Mapped[date | None] = mapped_column(Date)
    aviso_dias: Mapped[int] = mapped_column(Integer, default=30)
    avisado_en: Mapped[date | None] = mapped_column(Date)
    sede_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("sedes.id", ondelete="SET NULL"), index=True)
    notas: Mapped[str] = mapped_column(Text, default="")
    activa: Mapped[bool] = mapped_column(Boolean, default=True)
    creado: Mapped[datetime] = _creado()


class LicenciaAsignacion(Base):
    """Un puesto de una licencia: en un equipo o para un empleado."""
    __tablename__ = "licencias_asignaciones"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    licencia_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("licencias.id", ondelete="CASCADE"), index=True)
    equipo_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("equipos.id", ondelete="CASCADE"), index=True)
    contacto_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("contactos.id", ondelete="CASCADE"), index=True)
    creado: Mapped[datetime] = _creado()


class ActaEntrega(Base):
    """Acta de entrega (o devolución) de un equipo a un empleado, firmada en pantalla (web o móvil). PDF guardado con su
    huella SHA-256: lo que se firmó no cambia aunque después cambie el equipo."""
    __tablename__ = "actas_entrega"
    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID] = _tenant()
    numero: Mapped[int] = mapped_column(Integer)
    equipo_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("equipos.id", ondelete="SET NULL"), index=True)
    contacto_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("contactos.id", ondelete="SET NULL"), index=True)
    tipo: Mapped[str] = mapped_column(String(10), default="entrega")  # entrega | devolucion
    accesorios: Mapped[str] = mapped_column(String(500), default="")
    estado_equipo: Mapped[str] = mapped_column(String(300), default="")
    observaciones: Mapped[str] = mapped_column(Text, default="")
    firmante_nombre: Mapped[str] = mapped_column(String(160), default="")
    firma_ruta: Mapped[str | None] = mapped_column(String(300))
    pdf_ruta: Mapped[str | None] = mapped_column(String(300))
    pdf_sha256: Mapped[str] = mapped_column(String(64), default="")
    creado_por_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("usuarios.id", ondelete="SET NULL"))
    creado: Mapped[datetime] = _creado()


# Tablas con datos de una empresa: RLS en la migración inicial (y en cada migración que añada una).
TABLAS_EMPRESA = (
    "usuarios", "codigos_recuperacion", "tokens_acceso", "grupos", "grupo_miembros", "politicas_sla", "empresas",
    "contactos", "contadores_ticket", "tickets", "mensajes", "adjuntos", "respuestas_predefinidas", "cronometros",
    "registros_tiempo", "citas", "empresas_externas", "asistencias", "contadores_asistencia", "notificaciones",
    "buzones", "correos_pendientes", "correos_procesados", "correos_salientes", "config_sso", "tokens_dispositivo",
    "codigos_vinculacion", "operaciones_api", "auditoria",
    # Gestión IT (migración 0002)
    "equipos", "equipo_eventos", "ticket_equipos", "asistencia_equipos", "contadores_pedido", "pedidos", "lineas_pedido",
    "asistencia_pedidos", "plantillas_config", "configuraciones_equipo", "cambios_equipo",
    # Base de conocimiento e IA (migración 0003)
    "articulos_conocimiento", "ticket_articulos", "usos_ia",
    # Proyectos y diagnóstico de equipos (migración 0004)
    "proyectos", "diagnosticos_equipo",
    # Control horario (migración 0005)
    "fichajes", "correcciones_fichaje",
    # Niveles de contacto y copias (migración 0006)
    "ticket_copias",
    # Importaciones (migración 0007)
    "importaciones",
    # Categorías (migración 0009)
    "categorias",
    # Documentación al personal (migración 0011)
    "documentos", "documento_destinatarios",
    # Escalado, destacados, seguimiento y técnicos de proyecto (migración 0013)
    "escalados", "ticket_marcas", "ticket_novedades", "proyecto_tecnicos",
    # Informes para clientes (migración 0018)
    "informes",
    # Sedes de IT interno (migración 0028)
    "sedes",
    # Sedes de cada persona del equipo (migración 0032)
    "usuarios_sedes",
)


@event.listens_for(Ticket, "before_insert")
def _codigo_por_defecto(mapper, conexion, t: Ticket) -> None:
    """Red de seguridad: lo normal es que servicios/tickets.py ponga el código con el formato de la empresa."""
    if not t.codigo:
        t.codigo = f"#{t.numero}"


@event.listens_for(Session, "before_flush")
def _sede_del_departamento(sesion, _contexto, _instancias) -> None:
    """0.23.0: un ticket o un equipo nuevo sin sede, o que cambia de departamento sin que se elija a la vez su sede, toma
    la sede de su departamento. Aquí y no en cada ruta: tickets y equipos se crean en muchos sitios (web, portal, correo,
    API del móvil, importaciones, Intune, demo) y ninguno puede olvidarla."""
    from sqlalchemy import inspect as _inspeccionar
    for obj in list(sesion.new) + list(sesion.dirty):
        if not isinstance(obj, (Ticket, Equipo)):
            continue
        estado = _inspeccionar(obj)
        if obj in sesion.new:
            if obj.sede_id is not None or obj.empresa_id is None:
                continue
        else:
            cambia_dep = estado.attrs.empresa_id.history.has_changes()
            if not cambia_dep or estado.attrs.sede_id.history.has_changes():
                continue
        if obj.empresa_id is None:
            continue
        with sesion.no_autoflush:
            dep = sesion.get(Empresa, obj.empresa_id)
        if dep is not None and (dep.sede_id is not None or obj not in sesion.new):
            obj.sede_id = dep.sede_id

