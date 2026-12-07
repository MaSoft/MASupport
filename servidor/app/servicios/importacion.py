"""Importación de datos desde otros programas de soporte: archivo (CSV, Excel, JSON o ZIP) con reconocimiento de
columnas de Freshdesk, Freshservice, Zendesk, Jira Service Management, GLPI, osTicket, Zoho Desk, HubSpot y MASupport,
o conexión directa con Freshdesk y Zendesk (servicios/conectores.py).

Reglas:
- Nada se duplica al repetir: cada empresa, contacto, ticket y artículo guarda su referencia de origen
  («freshdesk:123»); si no la trae, se reconoce la empresa por el nombre, el contacto por el correo y el artículo por
  el título. Lo que ya estaba solo se completa (nunca se pisa lo escrito en MASupport).
- No se envía ningún correo ni aviso, no se crean accesos al portal y los artículos llegan sin publicar en el portal.
- Los tickets abiertos calculan sus plazos desde el día de la importación (si no, todos saldrían vencidos).
- Proceso por tramos con tiempo máximo: se puede retomar donde se quedó (lo hace el proceso «trabajos»).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import re
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import ajustes
from app.modelos import (
    NIVELES_CONTACTO,
    ArticuloConocimiento,
    Contacto,
    Empresa,
    Grupo,
    Importacion,
    Mensaje,
    Tenant,
    Ticket,
    Usuario,
)
from app.permisos import ROLES_STAFF
from app.servicios import numeracion
from app.servicios import tickets as tsvc
from app.servicios import tiempo
from app.servicios.correo_entrante import html_a_texto
from app.servicios.datos import CAMPOS, NOMBRES_CONJUNTO, ORDEN_IMPORTACION, normalizar

log = logging.getLogger("masupport.importacion")

PROGRAMAS = {"freshdesk": "Freshdesk", "freshservice": "Freshservice", "zendesk": "Zendesk", "jira": "Jira Service Management",
             "glpi": "GLPI", "osticket": "osTicket", "zoho": "Zoho Desk", "hubspot": "HubSpot", "masupport": "MASupport",
             "generico": "Otro programa"}
EXTENSIONES = ("csv", "txt", "xlsx", "xlsm", "json", "ndjson", "jsonl", "zip")
MAX_ARCHIVO = 50 * 1024 * 1024
MAX_DESCOMPRIMIDO = 300 * 1024 * 1024
MAX_FILAS = 500_000
MAX_TEXTO = 100_000
INMEDIATA = 2_000  # hasta tantas filas se importa al momento; más, en segundo plano
csv.field_size_limit(10 * 1024 * 1024)


class ErrorImportacion(ValueError):
    pass


def ahora() -> datetime:
    return datetime.now(UTC)


# ---- Lectura de archivos ---------------------------------------------------------------------------------------

@dataclass
class Tabla:
    hoja: str
    columnas: list[str]
    filas: list[list] = field(default_factory=list)


def _decodificar(datos: bytes) -> str:
    for cod in ("utf-8-sig", "cp1252"):
        try:
            return datos.decode(cod)
        except UnicodeDecodeError:
            continue
    return datos.decode("latin-1")


def _csv(nombre: str, datos: bytes) -> list[Tabla]:
    texto = _decodificar(datos)
    try:
        dialecto = csv.Sniffer().sniff(texto[:20000], delimiters=",;\t|")
        sep = dialecto.delimiter
    except csv.Error:
        sep = ";" if texto[:2000].count(";") > texto[:2000].count(",") else ","
    lector = csv.reader(io.StringIO(texto), delimiter=sep)
    filas = [f for f in lector if any(str(c).strip() for c in f)]
    if not filas:
        return []
    return [Tabla(nombre, [str(c).strip() for c in filas[0]], filas[1:MAX_FILAS + 1])]


def _xlsx(nombre: str, datos: bytes) -> list[Tabla]:
    from openpyxl import load_workbook
    try:
        wb = load_workbook(io.BytesIO(datos), read_only=True, data_only=True)
    except Exception as e:
        raise ErrorImportacion(f"{nombre}: no se puede leer como Excel ({type(e).__name__})") from e
    tablas = []
    for ws in wb.worksheets:
        filas = []
        for f in ws.iter_rows(values_only=True):
            if any(c not in (None, "") for c in f):
                filas.append(list(f))
            if len(filas) > MAX_FILAS:
                break
        if filas:
            tablas.append(Tabla(f"{nombre} · {ws.title}", [str(c or "").strip() for c in filas[0]], filas[1:]))
    wb.close()
    return tablas


def _aplanar(obj: dict, prefijo: str = "") -> dict:
    """{"requester": {"email": x}} → {"requester email": x}; listas de valores → «a, b»."""
    salida = {}
    for k, v in obj.items():
        clave = f"{prefijo} {k}".strip()
        if isinstance(v, dict):
            salida |= _aplanar(v, clave)
        elif isinstance(v, list):
            if all(not isinstance(x, (dict, list)) for x in v):
                salida[clave] = ", ".join(str(x) for x in v if x not in (None, ""))
        else:
            salida[clave] = v
    return salida


def _tabla_de_objetos(nombre: str, objetos: list) -> Tabla | None:
    planos = [_aplanar(o) for o in objetos[:MAX_FILAS] if isinstance(o, dict)]
    if not planos:
        return None
    columnas: list[str] = []
    for p in planos:
        for k in p:
            if k not in columnas:
                columnas.append(k)
    return Tabla(nombre, columnas, [[p.get(c) for c in columnas] for p in planos])


def _json(nombre: str, datos: bytes) -> list[Tabla]:
    texto = _decodificar(datos).strip()
    try:
        doc = json.loads(texto)
    except ValueError:
        # NDJSON (exportación completa de Zendesk): un objeto por línea.
        try:
            doc = [json.loads(linea) for linea in texto.splitlines() if linea.strip()]
        except ValueError as e:
            raise ErrorImportacion(f"{nombre}: no es un JSON válido") from e
    if isinstance(doc, list):
        t = _tabla_de_objetos(nombre, doc)
        return [t] if t else []
    if isinstance(doc, dict):
        tablas = []
        for k, v in doc.items():
            if isinstance(v, list) and v and isinstance(v[0], dict):
                t = _tabla_de_objetos(f"{nombre} · {k}", v)
                if t:
                    t.hoja = k if doc.get("formato") == "masupport" else t.hoja
                    tablas.append(t)
        if not tablas:
            t = _tabla_de_objetos(nombre, [doc])
            tablas = [t] if t else []
        return tablas
    return []


def leer(nombre: str, datos: bytes) -> list[Tabla]:
    if len(datos) > MAX_ARCHIVO:
        raise ErrorImportacion(f"El archivo supera {MAX_ARCHIVO // (1024 * 1024)} MB: divídelo o usa la conexión directa")
    ext = nombre.rsplit(".", 1)[-1].lower() if "." in nombre else ""
    if ext not in EXTENSIONES:
        raise ErrorImportacion("Formatos admitidos: CSV, Excel (.xlsx), JSON o ZIP con ellos")
    if ext in ("csv", "txt"):
        return _csv(nombre, datos)
    if ext in ("xlsx", "xlsm"):
        return _xlsx(nombre, datos)
    if ext in ("json", "ndjson", "jsonl"):
        return _json(nombre, datos)
    try:
        z = zipfile.ZipFile(io.BytesIO(datos))
    except zipfile.BadZipFile as e:
        raise ErrorImportacion("El ZIP está dañado") from e
    miembros = [i for i in z.infolist() if not i.is_dir() and not Path(i.filename).name.startswith(".")
                and Path(i.filename).suffix.lower().lstrip(".") in EXTENSIONES and not i.filename.lower().endswith(".zip")]
    if len(miembros) > 30 or sum(i.file_size for i in miembros) > MAX_DESCOMPRIMIDO:
        raise ErrorImportacion("El ZIP tiene demasiados archivos o es demasiado grande al descomprimirlo")
    tablas = []
    for i in miembros:
        with z.open(i) as f:
            contenido = f.read(MAX_ARCHIVO + 1)
        tablas += leer(Path(i.filename).name, contenido)
    return tablas


# ---- Reconocimiento de columnas y del programa -----------------------------------------------------------------

_PISTAS_HOJA = {"tickets": ("ticket", "incidenc", "issue", "request", "solicitud", "caso", "case"),
                "mensajes": ("mensaje", "comment", "conversation", "conversacion", "nota", "notes", "reply", "respuesta"),
                "contactos": ("contact", "user", "usuario", "requester", "customer", "persona"),
                "empresas": ("compan", "organi", "empresa", "account", "cliente", "entit"),
                "conocimiento": ("article", "articulo", "solution", "conocimiento", "knowledge", "faq", "kb")}

_FIRMAS = [("masupport", ("referencia", "asunto", "correo del contacto")), ("masupport", ("referencia", "correo", "nivel")),
           ("masupport", ("referencia", "titulo", "solucion")), ("masupport", ("referencia", "dominios de correo")),
           ("masupport", ("ticket", "correo del autor")),
           ("freshdesk", ("ticket id", "created time", "agent")), ("freshdesk", ("ticket id", "full name", "status")),
           ("freshservice", ("ticket id", "requester name", "category")),
           ("zendesk", ("id", "requester", "solved at")), ("zendesk", ("requester email", "assignee", "via")),
           ("zendesk", ("via channel", "requester id")),
           ("jira", ("issue key", "summary")), ("jira", ("issue id", "issue type")),
           ("glpi", ("opening date", "entity")), ("glpi", ("title", "entity", "status")),
           ("osticket", ("ticket number", "help topic")), ("osticket", ("ticket number", "from email")),
           ("zoho", ("ticket owner", "account name")), ("zoho", ("request id", "account name")),
           ("hubspot", ("ticket name", "pipeline")), ("hubspot", ("ticket id", "ticket status", "pipeline"))]

# Sinónimos propios de un programa que no conviene aplicar a todos.
_EXTRA = {"hubspot": {"tickets": {"ticket name": "asunto", "ticket status": "estado", "create date": "creado"}},
          "glpi": {"tickets": {"title": "asunto", "opening date": "creado", "assigned to technician": "tecnico"}},
          "jira": {"tickets": {"summary": "asunto", "reporter": "contacto", "issue key": "ref"}}}


def _indice(tipo: str) -> dict[str, str]:
    idx = {}
    for clave, cab, sinonimos in CAMPOS[tipo]:
        for s in (cab, clave, *sinonimos):
            idx.setdefault(normalizar(s), clave)
    # La cabecera propia gana a un sinónimo de otro campo (p. ej. «Correo» en contactos).
    for clave, cab, _ in CAMPOS[tipo]:
        idx[normalizar(cab)] = clave
    return idx


def asignar(tipo: str, columnas: list[str], programa: str = "generico") -> dict[str, str]:
    """{índice de columna (texto): clave}. Cada clave se asigna una sola vez (gana la coincidencia exacta)."""
    idx = _indice(tipo) | (_EXTRA.get(programa, {}).get(tipo, {}))
    asignacion: dict[str, str] = {}
    usadas: set[str] = set()
    for i, col in enumerate(columnas):
        clave = idx.get(normalizar(col))
        if clave and clave not in usadas:
            asignacion[str(i)] = clave
            usadas.add(clave)
    return asignacion


def detectar_programa(columnas: list[str]) -> str:
    norm = {normalizar(c) for c in columnas}
    for programa, firma in _FIRMAS:
        if all(f in norm for f in firma):
            return programa
    return "generico"


def detectar_tipo(t: Tabla, programa: str) -> str | None:
    hoja = normalizar(t.hoja)
    for tipo in ORDEN_IMPORTACION:
        if hoja == tipo or hoja.endswith(" " + tipo):
            return tipo
    puntos = {}
    for tipo in ORDEN_IMPORTACION:
        a = asignar(tipo, t.columnas, programa)
        puntos[tipo] = len(a) + (3 if any(p in hoja for p in _PISTAS_HOJA[tipo]) else 0)
        claves = set(a.values())
        # Lo que define a cada conjunto: sin eso no es ese conjunto.
        if tipo == "tickets" and "asunto" not in claves:
            puntos[tipo] = 0
        if tipo == "mensajes" and not {"ticket_ref", "texto"} <= claves:
            puntos[tipo] = 0
        if tipo == "conocimiento" and not ({"titulo", "solucion"} <= claves):
            puntos[tipo] = 0
        if tipo == "contactos" and not ({"email"} & claves and "nombre" in claves):
            puntos[tipo] = 0
        if tipo == "empresas" and "nombre" not in claves:
            puntos[tipo] = 0
    mejor = max(puntos, key=lambda k: puntos[k])
    return mejor if puntos[mejor] >= 2 else None


def analizar(tablas: list[Tabla], programa: str = "") -> tuple[str, list[dict]]:
    """Devuelve (programa, conjuntos) con lo reconocido de cada tabla, para revisarlo antes de importar."""
    if not programa or programa not in PROGRAMAS:
        programa = next((p for p in (detectar_programa(t.columnas) for t in tablas) if p != "generico"), "generico")
    conjuntos = []
    for n, t in enumerate(tablas):
        tipo = detectar_tipo(t, programa)
        conjuntos.append({"n": n, "hoja": t.hoja, "tipo": tipo or "", "columnas": t.columnas[:200], "filas": len(t.filas),
                          "asignacion": asignar(tipo, t.columnas, programa) if tipo else {},
                          "muestra": [[_corto(v) for v in f[:len(t.columnas)]] for f in t.filas[:5]]})
    return programa, conjuntos


def _corto(v) -> str:
    if isinstance(v, datetime):
        return v.strftime("%d/%m/%Y %H:%M")
    return str(v if v is not None else "")[:120]


# ---- Valores ---------------------------------------------------------------------------------------------------

_SI = {"si", "s", "yes", "y", "true", "1", "x", "verdadero", "activo", "activa", "active", "public", "publico", "published", "publicado"}
_ESTADOS = {
    "nuevo": "nuevo", "new": "nuevo", "abierto": "abierto", "open": "abierto", "opened": "abierto", "en curso": "abierto",
    "in progress": "abierto", "assigned": "abierto", "asignado": "abierto", "to do": "abierto", "processing": "abierto",
    "processing assigned": "abierto", "processing planned": "abierto", "waiting for support": "abierto", "reopened": "abierto",
    "pendiente": "pendiente", "pending": "pendiente", "hold": "tercero", "on hold": "tercero", "en espera": "pendiente",
    "waiting on customer": "pendiente", "waiting for customer": "pendiente", "waiting on third party": "tercero",
    "esperando a un tercero": "tercero", "pendiente de un tercero": "tercero", "waiting on vendor": "tercero", "aparcado": "aparcado",
    "awaiting customer reply": "pendiente", "esperando": "pendiente", "esperando al cliente": "pendiente",
    "pendiente del cliente": "pendiente", "on hold awaiting": "pendiente",
    "resuelto": "resuelto", "resolved": "resuelto", "solved": "resuelto", "solucionado": "resuelto", "done": "resuelto",
    "cerrado": "cerrado", "closed": "cerrado", "cancelled": "cerrado", "canceled": "cerrado", "cancelado": "cerrado",
    "archived": "cerrado", "deleted": "cerrado",
}
# Códigos numéricos de Freshdesk/Freshservice (2 abierto, 3 pendiente, 4 resuelto, 5 cerrado) y de GLPI (1 nuevo,
# 2 y 3 en curso, 4 pendiente, 5 resuelto, 6 cerrado).
_ESTADO_NUM = {"freshdesk": {"2": "abierto", "3": "pendiente", "4": "resuelto", "5": "cerrado"},
               "glpi": {"1": "nuevo", "2": "abierto", "3": "abierto", "4": "pendiente", "5": "resuelto", "6": "cerrado"}}
_ESTADO_NUM["freshservice"] = _ESTADO_NUM["freshdesk"]
_PRIORIDADES = {"baja": "baja", "low": "baja", "lowest": "baja", "very low": "baja", "minor": "baja", "trivial": "baja",
                "1": "baja", "media": "media", "medium": "media", "normal": "media", "moderate": "media", "2": "media",
                "alta": "alta", "high": "alta", "major": "alta", "3": "alta", "urgente": "urgente", "urgent": "urgente",
                "critical": "urgente", "critica": "urgente", "highest": "urgente", "blocker": "urgente", "very high": "urgente",
                "4": "urgente"}
_TIPOS = {"incidencia": "incidencia", "incident": "incidencia", "problem": "incidencia", "problema": "incidencia",
          "bug": "incidencia", "fallo": "incidencia", "averia": "incidencia",
          "peticion": "peticion", "request": "peticion", "service request": "peticion", "task": "peticion", "tarea": "peticion",
          "feature request": "peticion", "solicitud": "peticion", "change": "peticion", "cambio": "peticion",
          "consulta": "consulta", "question": "consulta", "pregunta": "consulta", "duda": "consulta",
          "notificacion": "notificacion", "notification": "notificacion", "aviso": "notificacion", "alert": "notificacion",
          "alerta": "notificacion", "event": "notificacion", "evento": "notificacion"}
_ORIGENES = {"correo": "correo", "email": "correo", "e mail": "correo", "mail": "correo", "1": "correo", "outbound email": "correo",
             "10": "correo", "portal": "portal", "web": "portal", "web form": "portal", "2": "portal", "help center": "portal",
             "feedback widget": "portal", "widget": "portal", "9": "portal", "telefono": "telefono", "phone": "telefono",
             "voice": "telefono", "3": "telefono", "llamada": "telefono", "chat": "manual", "7": "manual", "api": "api", "movil": "api"}


def texto(v, maximo: int = MAX_TEXTO) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = str(v).strip()
    if "<" in s and re.search(r"</?(p|div|br|span|b|strong|ul|li|table|a|img)\b", s, re.IGNORECASE):
        s = html_a_texto(s)
    return s[:maximo]


def booleano(v, por_defecto: bool) -> bool:
    if v in (None, ""):
        return por_defecto
    return normalizar(str(v)) in _SI


_FORMATOS_FECHA = ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%Y", "%d-%m-%Y %H:%M:%S", "%d-%m-%Y %H:%M", "%d-%m-%Y",
                   "%Y-%m-%d %H:%M:%S %z", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M", "%Y/%m/%d", "%d/%b/%y %I:%M %p",
                   "%d/%b/%Y %I:%M %p", "%d.%m.%Y %H:%M", "%d.%m.%Y")


def fecha(v, zona) -> datetime | None:
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        d = v
    else:
        s = str(v).strip()
        if re.fullmatch(r"\d{10}(\.\d+)?", s):  # segundos desde 1970
            return datetime.fromtimestamp(float(s), UTC)
        d = None
        try:
            d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            for f in _FORMATOS_FECHA:
                try:
                    d = datetime.strptime(s, f)
                    break
                except ValueError:
                    continue
        if d is None:
            return None
    return d.replace(tzinfo=zona) if d.tzinfo is None else d


def estado(v, programa: str) -> str | None:
    s = normalizar(str(v or ""))
    if not s:
        return None
    if s.isdigit():
        return _ESTADO_NUM.get(programa, _ESTADO_NUM["freshdesk"]).get(s)
    return _ESTADOS.get(s)


# ---- Guardado --------------------------------------------------------------------------------------------------

@dataclass
class Ctx:
    db: Session
    tenant: Tenant
    imp: Importacion
    programa: str
    zona: object = None
    personal: dict = field(default_factory=dict)
    grupos: dict = field(default_factory=dict)
    cuentas: dict = field(default_factory=dict)
    errores: list = field(default_factory=list)

    @classmethod
    def de(cls, db: Session, tenant: Tenant, imp: Importacion) -> Ctx:
        c = cls(db, tenant, imp, imp.programa, tiempo.zona(tenant))
        for u in db.execute(select(Usuario).where(Usuario.tenant_id == tenant.id, Usuario.rol.in_(ROLES_STAFF))).scalars():
            c.personal[u.email.lower()] = u
            c.personal.setdefault(normalizar(u.nombre), u)
        c.grupos = {normalizar(g.nombre): g for g in db.execute(select(Grupo).where(Grupo.tenant_id == tenant.id)).scalars()}
        c.cuentas = dict(imp.progreso.get("cuentas") or {})
        return c

    def contar(self, tipo: str, que: str) -> None:
        self.cuentas.setdefault(tipo, {}).setdefault(que, 0)
        self.cuentas[tipo][que] += 1

    def ref(self, valor) -> str:
        v = texto(valor, 100)
        if not v:
            return ""
        return v if re.match(r"^[a-z]+:", v) else f"{self.programa}:{v}"


def _por_ref(ctx: Ctx, modelo, ref: str):
    if not ref:
        return None
    if ref.startswith("masupport:"):
        try:
            obj = ctx.db.get(modelo, uuid.UUID(ref.split(":", 1)[1]))
        except ValueError:
            obj = None
        if obj is not None and obj.tenant_id == ctx.tenant.id:
            return obj
    return ctx.db.execute(select(modelo).where(modelo.tenant_id == ctx.tenant.id, modelo.ref_externa == ref)).scalars().first()


def _completar(obj, **valores) -> None:
    for k, v in valores.items():
        if v and not getattr(obj, k):
            setattr(obj, k, v)


def _cabe_empresa(ctx: Ctx) -> bool:
    """Límite de empresas del plan: las que no caben no se crean (se cuentan como errores con el motivo, una vez)."""
    from app.servicios import plan
    try:
        plan.comprobar_empresas(ctx.db, ctx.tenant)
        return True
    except plan.LimitePlan as e:
        ctx.contar("empresas", "errores")
        if not any("plan" in str(x) for x in ctx.errores):
            ctx.errores.append(f"{e}: las empresas que no caben no se han creado")
        return False


def empresa_por_nombre(ctx: Ctx, nombre: str, crear: bool = True) -> Empresa | None:
    nombre = texto(nombre, 160)
    if not nombre:
        return None
    e = ctx.db.execute(select(Empresa).where(Empresa.tenant_id == ctx.tenant.id, func.lower(Empresa.nombre) == nombre.lower())).scalars().first()
    if e is None and crear:
        if not _cabe_empresa(ctx):
            return None
        e = Empresa(tenant_id=ctx.tenant.id, nombre=nombre)
        ctx.db.add(e)
        ctx.db.flush()
        ctx.contar("empresas", "nuevos")
    return e


def guardar_empresa(ctx: Ctx, f: dict) -> Empresa | None:
    nombre = texto(f.get("nombre"), 160)
    ref = ctx.ref(f.get("ref"))
    e = _por_ref(ctx, Empresa, ref) or (empresa_por_nombre(ctx, nombre, crear=False) if nombre else None)
    dominios = ",".join(d.strip().lower().lstrip("@") for d in re.split(r"[,;\s]+", texto(f.get("dominios"), 500)) if "." in d)[:500]
    datos = {"nif": texto(f.get("nif"), 20), "dominios_correo": dominios, "direccion": texto(f.get("direccion"), 300),
                 "telefono": texto(f.get("telefono"), 40), "notas": texto(f.get("notas"), 20000)}
    if e is not None:
        _completar(e, ref_externa=ref, **datos)
        ctx.contar("empresas", "ya")
        return e
    if not nombre:
        ctx.contar("empresas", "omitidos")
        return None
    if not _cabe_empresa(ctx):
        return None
    e = Empresa(tenant_id=ctx.tenant.id, nombre=nombre, activo=booleano(f.get("activo"), True),
                ref_externa=ref, **datos)
    ctx.db.add(e)
    ctx.db.flush()
    ctx.contar("empresas", "nuevos")
    return e


def _email(v) -> str:
    s = texto(v, 254).lower()
    m = re.search(r"[^\s<>\"',;]+@[^\s<>\"',;]+\.[a-z]{2,}", s)
    return m.group(0) if m else ""


def contacto_por_email(ctx: Ctx, email: str) -> Contacto | None:
    if not email:
        return None
    return ctx.db.execute(select(Contacto).where(Contacto.tenant_id == ctx.tenant.id, func.lower(Contacto.email) == email)).scalars().first()


def guardar_contacto(ctx: Ctx, f: dict) -> Contacto | None:
    if normalizar(str(f.get("_rol") or "")) in ("agent", "admin", "agente"):
        return None  # Zendesk mezcla clientes y agentes en «usuarios»: los agentes no son contactos
    email = _email(f.get("email"))
    nombre = texto(f.get("nombre"), 120) or (email.split("@")[0] if email else "")
    ref = ctx.ref(f.get("ref"))
    c = _por_ref(ctx, Contacto, ref) or contacto_por_email(ctx, email)
    empresa = _por_ref(ctx, Empresa, ctx.ref(f.get("empresa_ref"))) if f.get("empresa_ref") else None
    empresa = empresa or empresa_por_nombre(ctx, f.get("empresa"))
    if c is None and not email and nombre:
        # Sin correo: el mismo nombre en la misma empresa es la misma persona (si no, se repetiría en cada ticket).
        misma = Contacto.empresa_id == empresa.id if empresa else Contacto.empresa_id.is_(None)
        c = ctx.db.execute(select(Contacto).where(Contacto.tenant_id == ctx.tenant.id, func.lower(Contacto.nombre) == nombre.lower(),
                                                  misma)).scalars().first()
    if c is not None:
        if c.bloqueado_en is not None:
            ctx.contar("contactos", "omitidos")  # suprimido (art. 32 LOPDGDD): no se reactiva importándolo
            return None
        _completar(c, ref_externa=ref, telefono=texto(f.get("telefono"), 40),
                   cargo=texto(f.get("cargo"), 80), email=email, empresa_id=empresa.id if empresa else None)
        ctx.contar("contactos", "ya")
        return c
    if not nombre:
        ctx.contar("contactos", "omitidos")
        return None
    nivel = normalizar(str(f.get("nivel") or ""))
    c = Contacto(tenant_id=ctx.tenant.id, nombre=nombre, email=email, telefono=texto(f.get("telefono"), 40),
                 cargo=texto(f.get("cargo"), 80), empresa_id=empresa.id if empresa else None,
                 nivel=nivel if nivel in NIVELES_CONTACTO else "usuario", activo=booleano(f.get("activo"), True),
                 ref_externa=ref)
    ctx.db.add(c)
    ctx.db.flush()
    ctx.contar("contactos", "nuevos")
    return c


def guardar_articulo(ctx: Ctx, f: dict) -> ArticuloConocimiento | None:
    titulo = texto(f.get("titulo"), 200)
    solucion = texto(f.get("solucion"))
    ref = ctx.ref(f.get("ref"))
    a = _por_ref(ctx, ArticuloConocimiento, ref) or (ctx.db.execute(select(ArticuloConocimiento).where(
        ArticuloConocimiento.tenant_id == ctx.tenant.id, func.lower(ArticuloConocimiento.titulo) == titulo.lower())).scalars().first()
        if titulo else None)
    if a is not None:
        ctx.contar("conocimiento", "ya")
        return a
    if not titulo or not solucion:
        ctx.contar("conocimiento", "omitidos")
        return None
    est = normalizar(str(f.get("estado") or ""))
    estado_a = ("borrador" if est in ("draft", "borrador", "1", "true") else "archivado" if est in ("archived", "archivado")
                else "publicado")
    a = ArticuloConocimiento(tenant_id=ctx.tenant.id, titulo=titulo, sintomas=texto(f.get("sintomas")), causa=texto(f.get("causa")),
                             solucion=solucion, categoria=texto(f.get("categoria"), 60), etiquetas=texto(f.get("etiquetas"), 300),
                             ambito=texto(f.get("ambito"), 200), estado=estado_a,
                             # Nada llega publicado en el portal sin que alguien lo revise (salvo la copia de MASupport).
                             publico=booleano(f.get("publico"), False) if ctx.programa == "masupport" else False,
                             origen="importado", creado_por_id=ctx.imp.creado_por_id,
                             ref_externa=ref, actualizado=ahora())
    ctx.db.add(a)
    ctx.db.flush()
    ctx.contar("conocimiento", "nuevos")
    return a


def _hash_ref(ctx: Ctx, *partes) -> str:
    return f"{ctx.programa}:h{hashlib.sha256('|'.join(str(p) for p in partes).encode()).hexdigest()[:20]}"


def _tecnico(ctx: Ctx, valor) -> Usuario | None:
    s = texto(valor, 254)
    return ctx.personal.get(_email(s)) or ctx.personal.get(normalizar(s)) if s else None


def guardar_ticket(ctx: Ctx, f: dict) -> Ticket | None:
    asunto = texto(f.get("asunto"), 250)
    descripcion = texto(f.get("descripcion"))
    if not asunto and not descripcion:
        ctx.contar("tickets", "omitidos")
        return None
    creado = fecha(f.get("creado"), ctx.zona) or ahora()
    email = _email(f.get("email"))
    ref = ctx.ref(f.get("ref")) or _hash_ref(ctx, asunto, creado.isoformat(), email)
    if _por_ref(ctx, Ticket, ref) is not None:
        ctx.contar("tickets", "ya")
        return None
    contacto = f.get("_contacto")
    if contacto is None and (email or texto(f.get("contacto"))):
        contacto = contacto_por_email(ctx, email) if email else None
        if contacto is None:
            contacto = guardar_contacto(ctx, {"nombre": f.get("contacto"), "email": email, "empresa": f.get("empresa")})
    if contacto is not None and contacto.bloqueado_en is not None:
        contacto = None
    empresa = f.get("_empresa") or empresa_por_nombre(ctx, f.get("empresa"))
    if empresa is None and contacto is not None and contacto.empresa_id:
        empresa = ctx.db.get(Empresa, contacto.empresa_id)
    actualizado = fecha(f.get("actualizado"), ctx.zona) or creado
    resuelto = fecha(f.get("resuelto"), ctx.zona)
    cerrado = fecha(f.get("cerrado"), ctx.zona)
    est = estado(f.get("estado"), ctx.programa) or ("cerrado" if cerrado else "resuelto" if resuelto else "abierto")
    if est == "cerrado":
        cerrado = cerrado or actualizado
        resuelto = resuelto or cerrado
    elif est == "resuelto":
        resuelto = resuelto or actualizado
        cerrado = None
    else:
        resuelto = cerrado = None
    tecnico = _tecnico(ctx, f.get("tecnico"))
    grupo = ctx.grupos.get(normalizar(texto(f.get("grupo"), 120)))
    tipo = _TIPOS.get(normalizar(str(f.get("tipo") or "")), "incidencia")
    from app.servicios import categorias as cats
    categoria = cats.por_nombre(ctx.db, ctx.tenant, texto(f.get("categoria"), 60), crear=True) if f.get("categoria") else None
    origen = _ORIGENES.get(normalizar(str(f.get("origen") or "")), "manual")
    etiquetas = [e.strip() for e in re.split(r"[,;]", texto(f.get("etiquetas"), 600)) if e.strip()]
    marca = f"importado-{ctx.programa}"
    if marca not in etiquetas and ctx.programa != "masupport":
        etiquetas.append(marca)
    sat = texto(f.get("satisfaccion"), 3)
    numero = tsvc.siguiente_numero(ctx.db, ctx.tenant.id)
    t = Ticket(tenant_id=ctx.tenant.id, numero=numero, codigo=numeracion.codigo(ctx.tenant, numero), asunto=asunto or descripcion[:120],
               estado=est, prioridad=_PRIORIDADES.get(normalizar(str(f.get("prioridad") or "")), "media"), origen=origen, tipo=tipo,
               empresa_id=empresa.id if empresa else None, contacto_id=contacto.id if contacto else None,
               asignado_id=tecnico.id if tecnico else None, grupo_id=grupo.id if grupo else None,
               categoria_id=categoria.id if categoria else None,
               creado=creado, actualizado=actualizado, resuelto_en=resuelto, cerrado_en=cerrado,
               etiquetas=", ".join(etiquetas)[:300], satisfaccion=int(sat) if sat.isdigit() and 1 <= int(sat) <= 5 else None,
               ref_externa=ref, ia={"kb": True})
    ctx.db.add(t)
    ctx.db.flush()
    if est in tsvc.ABIERTOS:
        tsvc.aplicar_sla(ctx.db, ctx.tenant, t, desde=ahora())
    if est in tsvc.PAUSADOS:
        t.sla_pausado_desde = ahora()
    if est in tsvc.ESPERAS:
        t.motivo_espera = f"Importado de {PROGRAMAS.get(ctx.programa, ctx.programa)}"[:300]
    if descripcion:
        ctx.db.add(Mensaje(tenant_id=ctx.tenant.id, ticket_id=t.id, tipo="publico", cuerpo=descripcion,
                           autor_contacto_id=contacto.id if contacto else None,
                           autor_nombre=(contacto.nombre if contacto else texto(f.get("contacto"), 160) or email)[:160],
                           origen="web", creado=creado))
    nota = f"Importado de {PROGRAMAS.get(ctx.programa, ctx.programa)}"
    if ref and not ref.startswith(("masupport:", f"{ctx.programa}:h")):
        nota += f" (n.º {ref.split(':', 1)[1]})"
    if f.get("tecnico") and tecnico is None:
        nota += f" · técnico en el origen: {texto(f.get('tecnico'), 120)}"
    ctx.db.add(Mensaje(tenant_id=ctx.tenant.id, ticket_id=t.id, tipo="sistema", cuerpo=nota, autor_nombre="MASupport",
                       creado=creado + timedelta(seconds=1)))
    ctx.contar("tickets", "nuevos")
    return t


def guardar_mensaje(ctx: Ctx, f: dict, ticket: Ticket | None = None) -> Mensaje | None:
    cuerpo = texto(f.get("texto"))
    if ticket is None:
        ticket = _por_ref(ctx, Ticket, ctx.ref(f.get("ticket_ref")))
    if ticket is None or not cuerpo:
        ctx.contar("mensajes", "omitidos")
        return None
    cuando = fecha(f.get("fecha"), ctx.zona) or ticket.creado
    # El mismo texto en el mismo minuto ya está (repetición, o la descripción que Zendesk repite como 1.er comentario).
    ya = ctx.db.execute(select(Mensaje.id).where(Mensaje.ticket_id == ticket.id, Mensaje.cuerpo == cuerpo,
                                                 Mensaje.creado.between(cuando - timedelta(seconds=90), cuando + timedelta(seconds=90)))).first()
    if ya:
        ctx.contar("mensajes", "ya")
        return None
    tipo = normalizar(str(f.get("tipo") or "publico"))
    tipo = "interno" if tipo in ("interno", "internal", "private", "privado", "nota", "note") else "sistema" if tipo == "sistema" else "publico"
    email = _email(f.get("autor_email"))
    u = ctx.personal.get(email) if email else None
    u = u or f.get("_usuario")
    c = None if u else (f.get("_contacto") or contacto_por_email(ctx, email))
    if c is not None and c.bloqueado_en is not None:
        c = None
    autor = u.nombre if u else (c.nombre if c else texto(f.get("autor"), 160) or email)
    m = Mensaje(tenant_id=ctx.tenant.id, ticket_id=ticket.id, tipo=tipo, cuerpo=cuerpo, autor_nombre=autor[:160],
                autor_usuario_id=u.id if u else None, autor_contacto_id=c.id if c else None, origen="web", creado=cuando)
    ctx.db.add(m)
    if u is not None and tipo == "publico" and (ticket.primera_respuesta_en is None or cuando < ticket.primera_respuesta_en):
        ticket.primera_respuesta_en = cuando
    ctx.contar("mensajes", "nuevos")
    return m


GUARDAR = {"empresas": guardar_empresa, "contactos": guardar_contacto, "conocimiento": guardar_articulo,
           "tickets": guardar_ticket, "mensajes": guardar_mensaje}


# ---- Importación de un archivo ---------------------------------------------------------------------------------

def _dir() -> Path:
    return ajustes().almacen_ruta / "importaciones"


def guardar_archivo(tenant: Tenant, nombre: str, datos: bytes) -> str:
    relativa = Path(str(tenant.id)) / f"{uuid.uuid4().hex}.{nombre.rsplit('.', 1)[-1].lower()}"
    ruta = _dir() / relativa
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_bytes(datos)
    return relativa.as_posix()


def borrar_archivo(imp: Importacion) -> None:
    if imp.archivo:
        ruta = (_dir() / imp.archivo).resolve()
        if _dir().resolve() in ruta.parents:
            ruta.unlink(missing_ok=True)
        imp.archivo = ""


def preparar(db: Session, tenant: Tenant, usuario: Usuario, nombre: str, datos: bytes, programa: str = "") -> Importacion:
    tablas = leer(nombre, datos)
    if not tablas:
        raise ErrorImportacion("No se ha encontrado ninguna tabla con datos en el archivo")
    programa, conjuntos = analizar(tablas, programa)
    imp = Importacion(tenant_id=tenant.id, creado_por_id=usuario.id, via="archivo", programa=programa, nombre=nombre[:200],
                      estado="revision", conjuntos=conjuntos, progreso={}, archivo=guardar_archivo(tenant, nombre, datos))
    db.add(imp)
    db.flush()
    return imp


def _fila(conj: dict, valores: list) -> dict:
    f = {}
    for i, clave in conj["asignacion"].items():
        i = int(i)
        if i < len(valores) and clave:
            v = valores[i]
            if clave == "tipo" and conj["tipo"] == "mensajes":
                col = normalizar(conj["columnas"][i])
                if col in ("public", "publico"):
                    v = "publico" if booleano(v, True) else "interno"
                elif col in ("private", "internal", "privado"):
                    v = "interno" if booleano(v, False) else "publico"
            if clave == "nombre" and f.get("nombre"):  # nombre y apellidos en dos columnas
                v = f"{f['nombre']} {texto(v)}".strip()
            f[clave] = v
    for i, col in enumerate(conj["columnas"]):
        if normalizar(col) in ("role", "rol") and i < len(valores):
            f["_rol"] = valores[i]
    return f


def procesar_archivo(db: Session, tenant: Tenant, imp: Importacion, presupuesto: float = 1e9) -> bool:
    """Importa por tramos. Devuelve True si ha terminado."""
    ctx = Ctx.de(db, tenant, imp)
    ruta = _dir() / imp.archivo
    if not imp.archivo or not ruta.exists():
        raise ErrorImportacion("El archivo de la importación ya no está: súbelo de nuevo")
    tablas = leer(imp.nombre, ruta.read_bytes())
    cursor = dict(imp.progreso.get("cursor") or {"orden": 0, "fila": 0})
    inicio = time.monotonic()
    orden = [c for tipo in ORDEN_IMPORTACION for c in imp.conjuntos if c.get("tipo") == tipo]
    while cursor["orden"] < len(orden):
        conj = orden[cursor["orden"]]
        tabla = tablas[conj["n"]] if conj["n"] < len(tablas) else Tabla("", [])
        while cursor["fila"] < len(tabla.filas):
            n = cursor["fila"]
            try:
                with db.begin_nested():
                    GUARDAR[conj["tipo"]](ctx, _fila(conj, tabla.filas[n]))
            except Exception as e:  # noqa: BLE001 - una fila mala no para la importación
                ctx.contar(conj["tipo"], "errores")
                if len(ctx.errores) < 50:
                    ctx.errores.append(f"{NOMBRES_CONJUNTO[conj['tipo']]}, fila {n + 2}: {str(e)[:160]}")
            cursor["fila"] += 1
            if cursor["fila"] % 200 == 0:
                _guardar_progreso(db, imp, ctx, cursor)
                if time.monotonic() - inicio > presupuesto:
                    return False
        cursor = {"orden": cursor["orden"] + 1, "fila": 0}
    _guardar_progreso(db, imp, ctx, cursor)
    return True


def _guardar_progreso(db: Session, imp: Importacion, ctx: Ctx, cursor: dict) -> None:
    imp.progreso = {**imp.progreso, "cuentas": ctx.cuentas, "cursor": cursor}
    if ctx.errores:
        imp.registro = (imp.registro + "\n" + "\n".join(ctx.errores)).strip()[-20000:]
        ctx.errores = []
    db.commit()


def total_filas(imp: Importacion) -> int:
    return sum(c.get("filas", 0) for c in imp.conjuntos if c.get("tipo"))


def terminar(db: Session, imp: Importacion, estado_final: str = "terminada", motivo: str = "") -> None:
    imp.estado = estado_final
    imp.terminado = ahora()
    imp.credenciales = ""
    borrar_archivo(imp)
    if motivo:
        imp.registro = (imp.registro + "\n" + motivo).strip()[-20000:]
    db.commit()


def procesar(db: Session, tenant: Tenant, imp: Importacion, presupuesto: float = 40.0) -> None:
    """Un tramo de una importación pendiente o en curso (archivo o conexión directa)."""
    from app.servicios import conectores
    imp.estado = "en_curso"
    db.commit()
    try:
        hecho = (procesar_archivo(db, tenant, imp, presupuesto) if imp.via == "archivo"
                 else conectores.procesar(db, tenant, imp, presupuesto))
    except (ErrorImportacion, conectores.ErrorConexion) as e:
        db.rollback()
        terminar(db, imp, "error", str(e))
        return
    except Exception:
        db.rollback()
        log.exception("Importación %s", imp.id)
        terminar(db, imp, "error", "Error inesperado: revisa el registro del servidor")
        return
    if hecho:
        terminar(db, imp)


def procesar_pendientes(db: Session, tenant: Tenant, presupuesto: float = 40.0) -> int:
    """Proceso «trabajos»: un tramo de cada importación pendiente. Las pequeñas se importan al momento desde la web y
    nunca pasan por aquí; las grandes y las conexiones directas, solo aquí (un único proceso)."""
    hechas = 0
    for imp in db.execute(select(Importacion).where(Importacion.tenant_id == tenant.id, Importacion.estado.in_(("pendiente", "en_curso")))
                          .order_by(Importacion.creado)).scalars().all():
        procesar(db, tenant, imp, presupuesto)
        hechas += 1
    return hechas
