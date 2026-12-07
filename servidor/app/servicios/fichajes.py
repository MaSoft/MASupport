"""Control horario: registro diario de jornada del personal propio (art. 34.9 del Estatuto de los Trabajadores).

- Cada fichaje es un evento (entrada, inicio de pausa, fin de pausa, salida) con la hora del servidor; desde la
  aplicación móvil sin cobertura vale la hora del móvil dentro de un margen y queda anotado cuándo llegó.
- No se modifica ni se borra nada (lo impide la base de datos). Un error se arregla con una corrección que pide la
  persona y aprueba coordinación o Administración (que lo gestiona y lo facilita a la gestoría), o al revés; al aprobarse añade un evento o anula uno, y todo queda a la vista.
- Cadena de huellas por persona: cada evento incluye la huella del anterior; si alguien toca la base de datos, se nota.
- Las pausas NO cuentan como tiempo de trabajo (decisión de la empresa; art. 34.4 ET permite lo contrario por convenio
  o contrato).
- Sin fichar solo se avisa: nunca se bloquea el trabajo. Una jornada abierta nunca se cierra sola con una hora
  inventada: se avisa y se corrige.
- Se conserva 4 años y después se destruye.
- Sin ubicación ni datos biométricos (minimización, art. 5.1.c RGPD).
"""

from __future__ import annotations

import hashlib
import io
import uuid
from datetime import date, datetime, time, timedelta, timezone

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.ajustes_empresa import ajuste
from app.config import ajustes
from app.modelos import TIPOS_FICHAJE, CorreccionFichaje, Fichaje, Tenant, Usuario
from app.permisos import ROL_ADMINISTRACION, ROLES_EQUIPO, ROLES_JORNADA
from app.servicios import avisos

CONSERVAR_DIAS = 4 * 365 + 1
MARGEN_APP = timedelta(hours=24)  # hora del móvil aceptada si la operación se guardó sin cobertura
CONTINUO_MAX = timedelta(hours=6)  # art. 34.4 ET: con más de 6 h seguidas hay derecho a un descanso
ESTADOS = {"fuera": "Sin fichar", "trabajando": "Trabajando", "en_pausa": "En pausa"}
ACCIONES = {"entrada": ("fuera",), "pausa": ("trabajando",), "reanudar": ("en_pausa",), "salida": ("trabajando", "en_pausa")}


class ErrorFichaje(ValueError):
    """Operación no permitida, con el mensaje para la persona."""


def ahora() -> datetime:
    return datetime.now(timezone.utc)


def _zona(tenant: Tenant):
    from app.servicios.tiempo import zona
    return zona(tenant)


def gestores(db: Session, tenant: Tenant) -> list[Usuario]:
    """Quien gestiona el control horario de todos: administradores, coordinación y Administración."""
    lista = avisos.coordinadores(db, tenant.id)
    return lista + list(db.execute(select(Usuario).where(Usuario.tenant_id == tenant.id, Usuario.activo.is_(True),
                                                         Usuario.rol == ROL_ADMINISTRACION)).scalars())


def aplica(tenant: Tenant, usuario: Usuario | None) -> bool:
    return bool(usuario and ajuste(tenant, "control_horario") and usuario.rol in ROLES_EQUIPO and usuario.registra_jornada)


# ---- Eventos ------------------------------------------------------------------------------------------------

def _anulados(db: Session, tenant_id, usuario_id) -> set:
    return set(db.execute(select(Fichaje.anula_id).where(Fichaje.tenant_id == tenant_id, Fichaje.usuario_id == usuario_id,
                                                         Fichaje.tipo == "anulacion")).scalars())


def eventos(db: Session, tenant_id, usuario_id, desde: datetime | None = None, hasta: datetime | None = None) -> list[Fichaje]:
    """Eventos válidos (sin anulaciones ni anulados), por hora."""
    cond = [Fichaje.tenant_id == tenant_id, Fichaje.usuario_id == usuario_id, Fichaje.tipo != "anulacion"]
    if desde:
        cond.append(Fichaje.momento >= desde)
    if hasta:
        cond.append(Fichaje.momento < hasta)
    anulados = _anulados(db, tenant_id, usuario_id)
    lista = db.execute(select(Fichaje).where(*cond).order_by(Fichaje.momento, Fichaje.registrado)).scalars().all()
    return [f for f in lista if f.id not in anulados]


def _ultimo(db: Session, tenant_id, usuario_id) -> Fichaje | None:
    lista = eventos(db, tenant_id, usuario_id, desde=ahora() - timedelta(days=7))
    return lista[-1] if lista else None


def _estado_tras(f: Fichaje | None) -> str:
    if f is None or f.tipo == "salida":
        return "fuera"
    return "en_pausa" if f.tipo == "pausa" else "trabajando"


def _huella(anterior: str, f: Fichaje) -> str:
    datos = "|".join([anterior, str(f.id), str(f.usuario_id), f.tipo, f.momento.astimezone(timezone.utc).isoformat(),
                      f.origen, str(f.anula_id or ""), str(f.correccion_id or ""), f.motivo or ""])
    return hashlib.sha256(datos.encode()).hexdigest()


def _insertar(db: Session, tenant: Tenant, usuario: Usuario, tipo: str, momento: datetime, origen: str, ip: str | None = None,
              motivo: str = "", anula_id=None, correccion_id=None) -> Fichaje:
    # Un evento por persona cada vez: así la cadena de huellas no se bifurca con dos peticiones a la vez.
    db.execute(text("select pg_advisory_xact_lock(hashtext(:k))"), {"k": f"fichaje:{usuario.id}"})
    previa = db.execute(select(Fichaje.huella).where(Fichaje.tenant_id == tenant.id, Fichaje.usuario_id == usuario.id)
                        .order_by(Fichaje.registrado.desc(), Fichaje.id.desc()).limit(1)).scalar_one_or_none() or ""
    f = Fichaje(id=uuid.uuid4(), tenant_id=tenant.id, usuario_id=usuario.id, usuario_nombre=usuario.nombre, tipo=tipo, momento=momento,
                registrado=ahora(), origen=origen, ip=ip, motivo=(motivo or "")[:300], anula_id=anula_id, correccion_id=correccion_id,
                anterior=previa)
    f.huella = _huella(previa, f)
    db.add(f)
    db.flush()
    return f


def registrar(db: Session, tenant: Tenant, usuario: Usuario, accion: str, *, origen: str = "web", ip: str | None = None,
              motivo: str = "", momento: datetime | None = None) -> Fichaje:
    if not aplica(tenant, usuario):
        raise ErrorFichaje("El control horario no está activo para ti")
    if accion not in ACCIONES:
        raise ErrorFichaje("Acción no válida")
    ultimo = _ultimo(db, tenant.id, usuario.id)
    estado = _estado_tras(ultimo)
    if estado not in ACCIONES[accion]:
        textos = {"entrada": "Ya tienes la jornada iniciada", "pausa": "Solo puedes pausar con la jornada en marcha",
                  "reanudar": "No tienes ninguna pausa en curso", "salida": "No tienes ninguna jornada iniciada"}
        raise ErrorFichaje(textos[accion])
    cuando = ahora()
    if momento is not None and origen == "app":
        # Operación guardada en el móvil sin cobertura: vale su hora si es razonable (ni futura ni de hace más de 24 h, ni
        # anterior al último fichaje). Queda anotado cuándo llegó («registrado»).
        m = momento.astimezone(timezone.utc)
        if m <= cuando + timedelta(minutes=2) and m >= cuando - MARGEN_APP and (ultimo is None or m >= ultimo.momento):
            cuando = min(m, cuando)
    return _insertar(db, tenant, usuario, accion, cuando, origen, ip, motivo)


def estado(db: Session, tenant: Tenant, usuario: Usuario) -> dict:
    """Lo que necesita la barra de arriba y la aplicación: estado, desde cuándo y lo trabajado hoy."""
    if not aplica(tenant, usuario):
        return {"aplica": False}
    hoy = date_local(tenant)
    js = jornadas(db, tenant, usuario.id, hoy - timedelta(days=1), hoy)
    ultimo = _ultimo(db, tenant.id, usuario.id)
    est = _estado_tras(ultimo)
    abierta = next((j for j in reversed(js) if j["abierta"]), None) if est != "fuera" else None
    hoy_min = sum(j["trabajado_seg"] for j in js if j["dia"] == hoy) // 60
    return {"aplica": True, "estado": est, "nombre": ESTADOS[est], "desde": ultimo.momento if est != "fuera" else None,
            "entrada": abierta["entrada"] if abierta else None, "trabajado_seg": abierta["trabajado_seg"] if abierta else 0,
            "hoy_min": hoy_min, "fichado_hoy": any(j["dia"] == hoy for j in js) or est != "fuera"}


def sin_fichar(db: Session, tenant: Tenant, usuario: Usuario) -> str | None:
    """Texto del aviso si la persona trabaja sin la jornada en marcha (solo avisa, no bloquea)."""
    if not aplica(tenant, usuario):
        return None
    e = _estado_tras(_ultimo(db, tenant.id, usuario.id))
    if e == "fuera":
        return "Usuario sin fichar: ficha la entrada en la barra de arriba."
    if e == "en_pausa":
        return "Tienes el fichaje en pausa: reanúdalo en la barra de arriba si estás trabajando."
    return None


def date_local(tenant: Tenant, cuando: datetime | None = None) -> date:
    return (cuando or ahora()).astimezone(_zona(tenant)).date()


def _limites(tenant: Tenant, desde: date, hasta: date) -> tuple[datetime, datetime]:
    z = _zona(tenant)
    return (datetime.combine(desde, time(0), z).astimezone(timezone.utc),
            datetime.combine(hasta + timedelta(days=1), time(0), z).astimezone(timezone.utc))


def jornadas(db: Session, tenant: Tenant, usuario_id, desde: date, hasta: date) -> list[dict]:
    """Jornadas con su día (el de la entrada), entrada, salida, pausas, tiempo trabajado (sin las pausas) e incidencias."""
    a, b = _limites(tenant, desde - timedelta(days=1), hasta + timedelta(days=1))
    evs = eventos(db, tenant.id, usuario_id, a, b)
    ya = ahora()
    res: list[dict] = []
    j = None

    def cerrar(final: datetime | None, abierta: bool):
        nonlocal j
        if j is None:
            return
        if j["_tramo"] is not None:
            fin = final or ya
            j["tramos"].append((j["_tramo"], fin))
        if j["_pausa"] is not None:
            j["pausas"].append((j["_pausa"], final or ya))
            j["pausa_abierta"] = abierta
        j["abierta"] = abierta
        j["trabajado_seg"] = int(sum((f - i).total_seconds() for i, f in j["tramos"]))
        j["pausa_seg"] = int(sum((f - i).total_seconds() for i, f in j["pausas"]))
        if abierta and (j["dia"] < date_local(tenant) or ya - j["entrada"] > timedelta(hours=16)):
            j["incidencias"].append("Sin salida registrada")
        if any(f - i > CONTINUO_MAX for i, f in j["tramos"]):
            j["incidencias"].append("Más de 6 h seguidas sin pausa")
        del j["_tramo"], j["_pausa"]
        res.append(j)
        j = None

    for e in evs:
        if e.tipo == "entrada":
            if j is not None:
                # Jornada sin salida: solo cuenta hasta su último fichaje conocido (nunca se inventa la hora).
                cerrar(j["eventos"][-1].momento, True)
            j = {"dia": date_local(tenant, e.momento), "entrada": e.momento, "salida": None, "pausas": [], "tramos": [], "eventos": [e],
                 "incidencias": [], "_tramo": e.momento, "_pausa": None, "abierta": True, "pausa_abierta": False}
            continue
        if j is None:
            # Evento sin entrada previa (p. ej. una corrección a medias): se muestra como incidencia en su día.
            res.append({"dia": date_local(tenant, e.momento), "entrada": None, "salida": e.momento if e.tipo == "salida" else None,
                        "pausas": [], "tramos": [], "eventos": [e], "incidencias": ["Fichaje sin entrada"], "abierta": False,
                        "trabajado_seg": 0, "pausa_seg": 0})
            continue
        j["eventos"].append(e)
        if e.tipo == "pausa" and j["_tramo"] is not None:
            j["tramos"].append((j["_tramo"], e.momento))
            j["_tramo"], j["_pausa"] = None, e.momento
        elif e.tipo == "reanudar" and j["_pausa"] is not None:
            j["pausas"].append((j["_pausa"], e.momento))
            j["_pausa"], j["_tramo"] = None, e.momento
        elif e.tipo == "salida":
            if j["_tramo"] is not None:
                j["tramos"].append((j["_tramo"], e.momento))
                j["_tramo"] = None
            if j["_pausa"] is not None:
                j["pausas"].append((j["_pausa"], e.momento))
                j["_pausa"] = None
            j["salida"] = e.momento
            cerrar(e.momento, False)
    if j is not None:
        # La última jornada abierta cuenta hasta ahora, salvo que lleve más de 16 h: entonces es un olvido y solo
        # cuenta hasta su último fichaje (no se inventa la hora; se corrige).
        olvidada = ya - j["entrada"] > timedelta(hours=16)
        cerrar(j["eventos"][-1].momento if olvidada else None, True)
    return [x for x in res if desde <= x["dia"] <= hasta]


def resumen(js: list[dict]) -> dict:
    return {"dias": len({j["dia"] for j in js}), "trabajado_min": sum(j["trabajado_seg"] for j in js) // 60,
            "pausa_min": sum(j["pausa_seg"] for j in js) // 60, "incidencias": sum(len(j["incidencias"]) for j in js)}


def verificar_cadena(db: Session, tenant_id, usuario_id) -> bool:
    anterior = ""
    for f in db.execute(select(Fichaje).where(Fichaje.tenant_id == tenant_id, Fichaje.usuario_id == usuario_id)
                        .order_by(Fichaje.registrado, Fichaje.id)).scalars():
        if f.anterior != anterior or f.huella != _huella(anterior, f):
            # La purga de 4 años corta la cadena por el principio: se acepta un primer «anterior» desconocido.
            if anterior == "" and f.huella == _huella(f.anterior, f):
                anterior = f.huella
                continue
            return False
        anterior = f.huella
    return True


# ---- Correcciones -------------------------------------------------------------------------------------------

def solicitar(db: Session, tenant: Tenant, solicitante: Usuario, persona: Usuario, accion: str, motivo: str,
              tipo: str = "", momento: datetime | None = None, fichaje_id=None) -> CorreccionFichaje:
    motivo = (motivo or "").strip()
    if len(motivo) < 5:
        raise ErrorFichaje("Explica el motivo de la corrección")
    if solicitante.id != persona.id and solicitante.rol not in ROLES_JORNADA:
        raise ErrorFichaje("Solo coordinación o Administración pueden pedir correcciones de otra persona")
    if accion == "anadir":
        if tipo not in ("entrada", "pausa", "reanudar", "salida") or momento is None:
            raise ErrorFichaje("Indica qué fichaje falta y su hora")
        if momento > ahora():
            raise ErrorFichaje("La hora no puede ser futura")
    elif accion == "anular":
        f = db.get(Fichaje, fichaje_id) if fichaje_id else None
        if f is None or f.tenant_id != tenant.id or f.usuario_id != persona.id or f.tipo == "anulacion" or f.id in _anulados(db, tenant.id, persona.id):
            raise ErrorFichaje("Ese fichaje no se puede anular")
    else:
        raise ErrorFichaje("Corrección no válida")
    c = CorreccionFichaje(tenant_id=tenant.id, usuario_id=persona.id, solicitado_por_id=solicitante.id, accion=accion, tipo=tipo,
                          momento=momento, fichaje_id=fichaje_id, motivo=motivo[:500])
    db.add(c)
    db.flush()
    if solicitante.id == persona.id:
        avisos.notificar_varios(db, tenant, gestores(db, tenant), f"{persona.nombre} pide corregir su fichaje",
                                motivo[:120], "/control-horario/equipo", excepto=persona.id)
    else:
        avisos.notificar(db, tenant, persona, f"{solicitante.nombre} propone corregir tu fichaje", motivo[:120], "/control-horario")
    return c


def puede_resolver(c: CorreccionFichaje, revisor: Usuario) -> bool:
    """La pide la persona: la resuelve otra persona de coordinación o Administración (nunca ella misma). La pide
    coordinación o Administración: la acepta la persona."""
    if c.estado != "pendiente":
        return False
    if c.solicitado_por_id == c.usuario_id:
        return revisor.rol in ROLES_JORNADA and revisor.id != c.usuario_id
    return revisor.id == c.usuario_id


def resolver(db: Session, tenant: Tenant, c: CorreccionFichaje, revisor: Usuario, aprobar: bool, respuesta: str = "") -> Fichaje | None:
    if not puede_resolver(c, revisor):
        raise ErrorFichaje("No puedes resolver esta corrección")
    persona = db.get(Usuario, c.usuario_id)
    c.estado = "aprobada" if aprobar else "rechazada"
    c.revisado_por_id, c.revisado_en, c.respuesta = revisor.id, ahora(), (respuesta or "").strip()[:500]
    f = None
    if aprobar:
        texto = f"Corrección aprobada por {revisor.nombre}: {c.motivo}"
        if c.accion == "anadir":
            f = _insertar(db, tenant, persona, c.tipo, c.momento, "correccion", motivo=texto, correccion_id=c.id)
        else:
            f = _insertar(db, tenant, persona, "anulacion", ahora(), "correccion", motivo=texto, anula_id=c.fichaje_id, correccion_id=c.id)
    otro = db.get(Usuario, c.solicitado_por_id) if c.solicitado_por_id else None
    if otro and otro.id != revisor.id:
        avisos.notificar(db, tenant, otro, f"Corrección de fichaje {'aprobada' if aprobar else 'rechazada'}", c.respuesta or c.motivo[:120],
                         "/control-horario" if otro.id == c.usuario_id else "/control-horario/equipo")
    return f


def describir(c: CorreccionFichaje, db: Session, tenant: Tenant) -> str:
    z = _zona(tenant)
    if c.accion == "anadir":
        return f"Añadir «{TIPOS_FICHAJE.get(c.tipo, c.tipo)}» el {c.momento.astimezone(z).strftime('%d/%m/%Y a las %H:%M')}"
    f = db.get(Fichaje, c.fichaje_id)
    return f"Anular «{TIPOS_FICHAJE.get(f.tipo, f.tipo)}» del {f.momento.astimezone(z).strftime('%d/%m/%Y a las %H:%M')}" if f else "Anular un fichaje"


# ---- Trabajos periódicos ------------------------------------------------------------------------------------

def revisar_abiertas(db: Session, tenant: Tenant) -> int:
    """Jornada abierta más de N horas: aviso a la persona y a coordinación, una vez por jornada. No se cierra sola."""
    if not ajuste(tenant, "control_horario"):
        return 0
    horas = float(ajuste(tenant, "fichaje_aviso_horas") or 10)
    marcados = dict((tenant.ajustes or {}).get("fichaje_avisos") or {})
    n = 0
    for u in db.execute(select(Usuario).where(Usuario.tenant_id == tenant.id, Usuario.activo.is_(True), Usuario.rol.in_(ROLES_EQUIPO),
                                              Usuario.registra_jornada.is_(True))).scalars().all():
        ultimo = _ultimo(db, tenant.id, u.id)
        if _estado_tras(ultimo) == "fuera":
            continue
        entrada = next((e for e in reversed(eventos(db, tenant.id, u.id, desde=ahora() - timedelta(days=7))) if e.tipo == "entrada"), None)
        if entrada is None or ahora() - entrada.momento < timedelta(hours=horas) or marcados.get(str(u.id)) == str(entrada.id):
            continue
        marcados[str(u.id)] = str(entrada.id)
        avisos.notificar(db, tenant, u, "¿Sigues trabajando?", f"Tu jornada lleva abierta más de {horas:g} h. Si terminaste, ficha la salida "
                         "o pide una corrección con la hora real.", "/control-horario")
        avisos.notificar_varios(db, tenant, gestores(db, tenant), f"Jornada de {u.nombre} abierta más de {horas:g} h",
                                "Puede que olvidara fichar la salida.", "/control-horario/equipo", excepto=u.id)
        n += 1
    tenant.ajustes = {**(tenant.ajustes or {}), "fichaje_avisos": marcados}
    return n


def purgar(db: Session) -> int:
    """Destruye lo que tenga más de 4 años (función de la base de datos; la empresa es la fijada en la sesión)."""
    return int(db.execute(text("select purgar_fichajes(:l)"), {"l": ahora() - timedelta(days=CONSERVAR_DIAS)}).scalar() or 0)


# ---- Personas, informes y acceso de la Inspección -----------------------------------------------------------

def personas(db: Session, tenant: Tenant, incluir_inactivos: bool = False) -> list[Usuario]:
    cond = [Usuario.tenant_id == tenant.id, Usuario.rol.in_(ROLES_EQUIPO)]
    if not incluir_inactivos:
        cond += [Usuario.activo.is_(True), Usuario.registra_jornada.is_(True)]
    else:
        con_fichajes = select(Fichaje.usuario_id).where(Fichaje.tenant_id == tenant.id).distinct()
        cond.append((Usuario.registra_jornada.is_(True) & Usuario.activo.is_(True)) | Usuario.id.in_(con_fichajes))
    return list(db.execute(select(Usuario).where(*cond).order_by(Usuario.nombre)).scalars())


def hm(seg_o_min: int, minutos: bool = False) -> str:
    m = int(seg_o_min if minutos else seg_o_min // 60)
    return f"{m // 60}:{m % 60:02d}"


def _hora(tenant: Tenant, d: datetime | None) -> str:
    return d.astimezone(_zona(tenant)).strftime("%H:%M") if d else "—"


def pdf_mes(db: Session, tenant: Tenant, persona: Usuario, anio: int, mes: int) -> bytes:
    """Resumen mensual del registro de jornada de una persona (se le puede entregar y firmar), con la maqueta de los
    informes (informes_pdf)."""
    from app.servicios import informes_pdf as pdf
    from app.servicios.informes import MESES

    desde = date(anio, mes, 1)
    hasta = (date(anio + (mes == 12), mes % 12 + 1, 1)) - timedelta(days=1)
    js = jornadas(db, tenant, persona.id, desde, hasta)
    r = resumen(js)
    est = pdf.estilos(tenant)
    periodo = f"{MESES[mes - 1]} de {anio}"
    h: list = [pdf.ficha([("Persona trabajadora", persona.nombre), ("Empresa", (tenant.datos_legales or {}).get("razon_social") or tenant.nombre),
                          ("Periodo", f"del {desde:%d/%m/%Y} al {hasta:%d/%m/%Y}"), ("NIF de la empresa", (tenant.datos_legales or {}).get("nif") or "—")], est,
                         ancho_et=36 * pdf.mm),
               pdf.Spacer(1, 4 * pdf.mm),
               pdf.cifras([(f"{hm(r['trabajado_min'], True)} h", "Tiempo trabajado"), (str(r["dias"]), "Días con jornada"),
                           (f"{hm(r['pausa_min'], True)} h", "Pausas (no computan)"), (str(r["incidencias"]), "Incidencias")], tenant, est)]
    h += pdf.seccion("Jornadas", est)
    if js:
        filas = []
        for j in js:
            pausas = ", ".join(f"{_hora(tenant, i)}-{_hora(tenant, f)}" for i, f in j["pausas"]) or "—"
            # Abierta sin «Sin salida registrada»: es la de hoy, aún sin terminar (sus horas son las que lleva hasta ahora).
            en_curso = (["Jornada en curso (horas hasta ahora)"] if j["abierta"] and "Sin salida registrada" not in j["incidencias"]
                        else [])
            filas.append([j["dia"].strftime("%d/%m/%Y"), _hora(tenant, j["entrada"]), pausas, _hora(tenant, j["salida"]),
                          hm(j["trabajado_seg"]), "; ".join(en_curso + j["incidencias"]) or ""])
        h.append(pdf.tabla(["Día", "Entrada", "Pausas", "Salida", "Horas", "Incidencias"], filas,
                           [24 * pdf.mm, 18 * pdf.mm, 42 * pdf.mm, 18 * pdf.mm, 18 * pdf.mm, pdf.UTIL - 120 * pdf.mm], tenant, est, derecha=(4,)))
    else:
        h.append(pdf.vacio("Sin jornadas registradas en el mes.", est))
    h += pdf.seccion("Firmas", est)
    h.append(pdf.juntos(pdf.firmas([("Persona trabajadora", None, persona.nombre, ""), ("Por la empresa", None, tenant.nombre, "")], est)))
    h += pdf.nota_legal("Registro diario de jornada conforme al art. 34.9 del Estatuto de los Trabajadores. Los registros se conservan "
                        "4 años y están a disposición de la persona trabajadora, de su representación legal y de la Inspección de Trabajo.", est)
    return pdf.documento(tenant, "Registro diario de jornada", f"{persona.nombre} · {periodo}", f"{mes:02d}/{anio}", h, persona.nombre)


def excel(db: Session, tenant: Tenant, gente: list[Usuario], desde: date, hasta: date) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "Jornadas"
    ws.append(["Persona", "Día", "Entrada", "Salida", "Pausas", "Trabajado (h:mm)", "Trabajado (min)", "Pausa (min)", "Incidencias"])
    for c in ws[1]:
        c.font = Font(bold=True)
    for u in gente:
        for j in jornadas(db, tenant, u.id, desde, hasta):
            ws.append([u.nombre, j["dia"].strftime("%d/%m/%Y"), _hora(tenant, j["entrada"]), _hora(tenant, j["salida"]),
                       ", ".join(f"{_hora(tenant, i)}-{_hora(tenant, f)}" for i, f in j["pausas"]), hm(j["trabajado_seg"]),
                       j["trabajado_seg"] // 60, j["pausa_seg"] // 60, "; ".join(j["incidencias"])])
    ev = wb.create_sheet("Fichajes")
    ev.append(["Persona", "Tipo", "Fecha", "Hora", "Registrado", "Origen", "Motivo", "Anula a", "Huella"])
    for c in ev[1]:
        c.font = Font(bold=True)
    a, b = _limites(tenant, desde, hasta)
    z = _zona(tenant)
    ids = [u.id for u in gente]
    for f in db.execute(select(Fichaje).where(Fichaje.tenant_id == tenant.id, Fichaje.usuario_id.in_(ids), Fichaje.momento >= a,
                                              Fichaje.momento < b).order_by(Fichaje.usuario_nombre, Fichaje.momento)).scalars():
        ev.append([f.usuario_nombre, TIPOS_FICHAJE.get(f.tipo, f.tipo), f.momento.astimezone(z).strftime("%d/%m/%Y"),
                   f.momento.astimezone(z).strftime("%H:%M:%S"), f.registrado.astimezone(z).strftime("%d/%m/%Y %H:%M:%S"), f.origen,
                   f.motivo, str(f.anula_id or ""), f.huella])
    for hoja in (ws, ev):
        for col in hoja.columns:
            hoja.column_dimensions[col[0].column_letter].width = min(60, max(10, max(len(str(c.value or "")) for c in col) + 2))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _serializador() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(ajustes().app_secret_key, salt="masupport-inspeccion-jornada")


def token_inspeccion(tenant: Tenant, desde: date, hasta: date) -> str:
    return _serializador().dumps({"t": str(tenant.id), "d": desde.isoformat(), "h": hasta.isoformat()})


def leer_token_inspeccion(token: str, dias: int = 30) -> tuple[uuid.UUID, date, date] | None:
    try:
        d = _serializador().loads(token, max_age=dias * 86400)
        return uuid.UUID(d["t"]), date.fromisoformat(d["d"]), date.fromisoformat(d["h"])
    except (BadSignature, SignatureExpired, KeyError, ValueError, TypeError):
        return None


