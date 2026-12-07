"""Tipos de empresa de la plataforma y el vocabulario de cada uno (decisión del usuario, 18/10/2026).

- «soporte»: empresa de soporte multicliente (lo de siempre): empresas cliente, contactos, IT interino del cliente,
  bolsas de horas, informes para el cliente.
- «it_interno»: departamento de IT de una sola empresa: las mismas tablas, pero «empresas» son DEPARTAMENTOS (con SEDES
  opcionales, p. ej. cada hotel de una cadena) y «contactos» son EMPLEADOS. Sin bolsas de horas ni rol IT interino; los
  informes son internos (por departamento o por sede) y Intune es una sola conexión para toda la empresa.

Las plantillas reciben ``V`` (vocabulario del tipo de la empresa; en mayúscula porque «v» ya se usa como variable de
bucle) y ``es_it``: «{{ V.empresas }}» → «Empresas» o
«Departamentos»; las claves con artículo («la_empresa» → «la empresa» / «el departamento») mantienen la concordancia.
tests/test_020.py comprueba que toda clave que usa una plantilla existe en los dos tipos.
"""

from __future__ import annotations

TIPOS_EMPRESA = {"soporte": "Soporte multicliente", "it_interno": "IT interno"}

_SOPORTE = {
    "empresa": "Empresa", "empresas": "Empresas", "empresa_m": "empresa", "empresas_m": "empresas",
    "la_empresa": "la empresa", "una_empresa": "una empresa", "su_empresa": "su empresa", "de_la_empresa": "de la empresa",
    "esta_empresa": "esta empresa", "nueva_empresa": "Nueva empresa", "sin_empresa": "Sin empresa",
    "empresa_cliente": "Empresa cliente", "empresas_cliente": "Empresas cliente", "todas_empresas": "Todas las empresas",
    "cliente": "Cliente", "clientes": "Clientes", "cliente_m": "cliente", "clientes_m": "clientes",
    "el_cliente": "el cliente", "al_cliente": "al cliente", "del_cliente": "del cliente", "El_cliente": "El cliente",
    "contacto": "Contacto", "contactos": "Contactos", "contacto_m": "contacto", "contactos_m": "contactos",
    "un_contacto": "un contacto", "nuevo_contacto": "Nuevo contacto", "el_contacto": "el contacto",
    "seccion": "Clientes", "particular": "Particular (sin empresa)", "particular_corto": "Particular",
    "buscar": "Buscar tickets, empresas, contactos…",
    "informe_mensual": "Informe mensual del cliente",
    "empresa_creada": "Empresa creada", "empresa_no_encontrada": "Empresa no encontrada", "empresa_activa": "Empresa activa",
    "contacto_creado": "Contacto creado", "contacto_no_encontrado": "Contacto no encontrado", "activa": "Activa",
    "limite_plan": "Se ha llegado al número de empresas del plan",
    "col_cliente": "Cliente", "seccion_ticket": "Cliente", "empresa_nueva": "Empresa nueva",
    "nombre_empresa_nueva": "Nombre de la empresa nueva", "contacto_nuevo": "Contacto nuevo",
    "elige_empresa": "— Elige primero la empresa —", "sin_empresa_part": "— Sin empresa (particular) —",
    "reabierto": "Reabierto por el cliente", "respondido": "El cliente ha respondido",
    "valoraciones": "Valoraciones de los clientes", "tiempo_por": "Tiempo por cliente", "por_empresa": "Por empresa cliente",
    "ficha_empresa": "Ficha de la empresa", "de_que": "¿De qué cliente es?", "cambiar_de": "Cambiar de cliente",
    "solo_para": "Solo para el cliente", "conforme": "Conforme del cliente",
}

_IT_INTERNO = {
    "empresa": "Departamento", "empresas": "Departamentos", "empresa_m": "departamento", "empresas_m": "departamentos",
    "la_empresa": "el departamento", "una_empresa": "un departamento", "su_empresa": "su departamento",
    "de_la_empresa": "del departamento", "esta_empresa": "este departamento", "nueva_empresa": "Nuevo departamento",
    "sin_empresa": "Sin departamento", "empresa_cliente": "Departamento", "empresas_cliente": "Departamentos",
    "todas_empresas": "Todos los departamentos",
    "cliente": "Empleado", "clientes": "Empleados", "cliente_m": "empleado", "clientes_m": "empleados",
    "el_cliente": "el empleado", "al_cliente": "al empleado", "del_cliente": "del empleado", "El_cliente": "El empleado",
    "contacto": "Empleado", "contactos": "Empleados", "contacto_m": "empleado", "contactos_m": "empleados",
    "un_contacto": "un empleado", "nuevo_contacto": "Nuevo empleado", "el_contacto": "el empleado",
    "seccion": "Organización", "particular": "Sin departamento", "particular_corto": "Sin departamento",
    "buscar": "Buscar tickets, departamentos, empleados…",
    "informe_mensual": "Informe interno mensual",
    "empresa_creada": "Departamento creado", "empresa_no_encontrada": "Departamento no encontrado",
    "empresa_activa": "Departamento activo", "contacto_creado": "Empleado creado", "contacto_no_encontrado": "Empleado no encontrado",
    "activa": "Activo", "limite_plan": "Se ha llegado al número de departamentos del plan",
    "col_cliente": "Departamento", "seccion_ticket": "Solicitante", "empresa_nueva": "Departamento nuevo",
    "nombre_empresa_nueva": "Nombre del departamento nuevo", "contacto_nuevo": "Empleado nuevo",
    "elige_empresa": "— Elige primero el departamento —", "sin_empresa_part": "— Sin departamento —",
    "reabierto": "Reabierto por el empleado", "respondido": "El empleado ha respondido",
    "valoraciones": "Valoraciones de los empleados", "tiempo_por": "Tiempo por departamento", "por_empresa": "Por departamento",
    "ficha_empresa": "Ficha del departamento", "de_que": "¿De qué departamento es?", "cambiar_de": "Cambiar de departamento",
    "solo_para": "Solo para el departamento", "conforme": "Conforme del empleado",
}

VOCABULARIO = {"soporte": _SOPORTE, "it_interno": _IT_INTERNO}

# Niveles de contacto (modelos.NIVELES_CONTACTO) con el nombre de cada tipo: mismas claves, distinto texto.
NIVELES = {"soporte": {"usuario": "Usuario", "autorizado": "Autorizado", "directivo": "Directivo"},
           "it_interno": {"usuario": "Empleado", "autorizado": "Responsable", "directivo": "Dirección"}}


class Vocabulario(dict):
    """Diccionario que también se lee con punto («v.empresas»). Una clave que no existe da error (no texto vacío)."""

    def __getattr__(self, clave: str) -> str:
        try:
            return self[clave]
        except KeyError:
            raise AttributeError(clave) from None


def tipo_de(tenant) -> str:
    tipo = getattr(tenant, "tipo", None) or "soporte"
    return tipo if tipo in VOCABULARIO else "soporte"


def es_it(tenant) -> bool:
    return tipo_de(tenant) == "it_interno"


def de(tenant) -> Vocabulario:
    return Vocabulario(VOCABULARIO[tipo_de(tenant)])


def niveles(tenant) -> dict[str, str]:
    return NIVELES[tipo_de(tenant)]


def sedes_activas(tenant) -> bool:
    """Las sedes son opcionales y solo para IT interno (Administración › Ajustes)."""
    return es_it(tenant) and bool((getattr(tenant, "ajustes", None) or {}).get("sedes_activas"))


# ---- Nombres fijos (estados, roles) según el tipo de la página que se está pintando -----------------------------
# Las plantillas leen NOMBRES_ESTADO, ESTADOS_PEDIDO o NOMBRES_ROL como globales: estos diccionarios devuelven el texto de
# IT interno SOLO mientras web.respuesta pinta una página de una empresa de IT interno (variable de contexto). Fuera de
# ahí (correos, PDF, API del móvil, pruebas) son exactamente los de siempre.
from contextvars import ContextVar  # noqa: E402

TIPO_PINTANDO: ContextVar[str] = ContextVar("tipo_pintando", default="soporte")


class SegunTipo(dict):
    def __init__(self, base: dict, it_interno: dict):
        super().__init__(base)
        self._it = it_interno

    def _cambios(self) -> dict:
        return self._it if TIPO_PINTANDO.get() == "it_interno" else {}

    def __getitem__(self, clave):
        return self._cambios().get(clave) or super().__getitem__(clave)

    def get(self, clave, defecto=None):
        return self._cambios().get(clave) or super().get(clave, defecto)

    def items(self):
        cambios = self._cambios()
        return [(k, cambios.get(k) or v) for k, v in super().items()]

    def values(self):
        return [v for _, v in self.items()]


class como:
    """Bloque «with como(tenant):» en el que NOMBRES_ESTADO y compañía dan los textos del tipo de esa empresa. Para los
    textos que se GUARDAN (mensajes del historial del ticket): se leen después en pantalla tal cual se escribieron."""

    def __init__(self, tenant):
        self._tipo, self._marca = tipo_de(tenant), None

    def __enter__(self):
        self._marca = TIPO_PINTANDO.set(self._tipo)
        return self

    def __exit__(self, *_):
        TIPO_PINTANDO.reset(self._marca)


# Para macros (no ven las variables de la página): textos sueltos que cambian con el tipo. Global «TEXTOS» de Jinja.
TEXTOS = SegunTipo({"al_cliente": "al cliente"}, {"al_cliente": "al empleado"})
