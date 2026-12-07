"""Ajustes de cada empresa de soporte (``Tenant.ajustes``) con sus valores por defecto."""

from __future__ import annotations

from typing import Any

POR_DEFECTO: dict[str, Any] = {
    # Prioridad inicial según por dónde entra (decisión del usuario: el portal de clientes registrados, mayor).
    "prioridad_portal": "media",
    "prioridad_correo": "baja",
    "prioridad_telefono": "media",
    # En el portal el cliente elige cuánto le afecta y sube la prioridad.
    "impacto_portal": {"puedo_trabajar": "media", "me_limita": "alta", "no_puedo_trabajar": "urgente"},
    # Resuelto -> cerrado a los N días si el cliente no responde (0 = nunca).
    "cierre_auto_dias": 3,
    # Horario por defecto del personal: desconexión digital (art. 88 LOPDGDD) y «sin registrar» del día.
    "horario": {"dias": [0, 1, 2, 3, 4], "inicio": "08:00", "fin": "17:00"},
    "minimo_facturable": 15,
    "redondeo_minutos": 15,
    "tecnicos_ven_cola": False,
    # Alta libre en el portal: la solicitud va a «Por revisar» (nadie entra sin aprobación).
    "registro_portal": False,
    "aviso_cronometro_horas": 2,
    "cronometro_max_horas": 10,
    # Encuesta de satisfacción al resolver.
    "encuesta_satisfaccion": True,
    # Años que un contacto suprimido queda bloqueado (art. 32 LOPDGDD) antes de destruirse.
    "bloqueo_anios": 5,
    # Borrado de tickets cerrados con más de N años (0 = no se borran solos).
    "retencion_tickets_anios": 0,
    "ntfy_servidor": "https://ntfy.sh",
    # Asistente de IA (lo activa y elige la empresa: el proveedor es su subencargado, RGPD art. 28.2 y 28.4).
    "ia_activa": False,
    "ia_proveedor": "anthropic",
    "ia_modelo": "",
    "ia_endpoint": "",
    "ia_clave_cifrada": "",
    "ia_limite_mensual": 500,
    "ia_clasificar_auto": True,
    "ia_anonimizar": True,
    # Quién puede usar el asistente (decisión del usuario, 19/10/2026): por rol, con excepciones en cada cuenta
    # (Usuario.ia). De partida, todo el personal que trabaja tickets (como antes).
    "ia_roles": ["admin", "coordinador", "supervisor", "tecnico"],
    # Cierre de la sesión por inactividad (decisión del usuario, 19/10/2026): sin ninguna interacción con la página
    # durante N minutos se cierra; se avisa M minutos antes. Personal y clientes por separado. 0 = no se cierra.
    "inactividad_minutos": 30,
    "inactividad_aviso_minutos": 1,
    "inactividad_clientes_minutos": 30,
    "inactividad_clientes_aviso_minutos": 1,
    "ntfy_token_cifrado": "",
    # Control horario (registro diario de jornada, art. 34.9 ET). Sin fichar solo se avisa, no se bloquea el trabajo.
    "control_horario": True,
    # Doble factor: días que se puede «confiar en este dispositivo» sin pedir el código (0 = siempre se pide).
    "confiar_dispositivo_dias": 30,
    # Aviso a la persona (y a coordinación) si una jornada sigue abierta tras N horas: nunca se cierra sola.
    "fichaje_aviso_horas": 10,
    # Documentación al personal: quién la recibe (administración y el administrador la envían) y a los cuántos días se
    # avisa a administración de lo que sigue sin leer.
    "documentacion_activa": True,
    "documentacion_grupos": ["tecnicos", "coordinacion", "administracion", "subcontratas"],
    "documentacion_aviso_dias": 7,
    # Informes mensuales: el día 1 se preparan solos los borradores del mes anterior (siguen necesitando aprobación).
    "informes_mensuales_auto": False,
}


def ajuste(tenant, clave: str) -> Any:
    valor = (tenant.ajustes or {}).get(clave)
    return POR_DEFECTO.get(clave) if valor is None else valor


def todos(tenant) -> dict[str, Any]:
    return {**POR_DEFECTO, **(tenant.ajustes or {})}


def inactividad(tenant, rol: str) -> tuple[int, int]:
    """(segundos sin interacción hasta cerrar la sesión, segundos de aviso antes) para ese rol; (0, 0) = no se cierra.
    Los clientes (y el IT interino de un cliente) tienen su propio tiempo, aparte del personal."""
    sufijo = "_clientes" if rol in ("cliente", "it_interino") else ""
    try:
        minutos = max(0, int(ajuste(tenant, f"inactividad{sufijo}_minutos")))
        aviso = max(0, int(ajuste(tenant, f"inactividad{sufijo}_aviso_minutos")))
    except (TypeError, ValueError):
        minutos, aviso = POR_DEFECTO["inactividad_minutos"], POR_DEFECTO["inactividad_aviso_minutos"]
    return minutos * 60, min(aviso, minutos // 2) * 60
