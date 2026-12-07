"""Ciclo de vida de los equipos de IT interno (0.25.0; sugerencias aceptadas por el usuario el 20/10/2026):

- Etiquetas con código QR para pegar en cada equipo (PDF de hojas A4 de 3 × 8, 70 × 37 mm, el formato de etiqueta adhesiva
  más común). El QR lleva la dirección de su ficha: con la cámara del móvil abre la web y con la APK, su ficha en la APK.
- Acta de entrega o devolución firmada en pantalla (web o móvil) con su PDF y su huella SHA-256.
- Licencias de software con puestos asignados y aviso de caducidad.
- Avisos diarios: fin de garantía (30 días antes), renovación prevista (30 días antes) y licencias (los días que diga cada una).
Sin importes en ningún sitio.
"""

from __future__ import annotations

import hashlib
import io
import uuid
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import ajustes
from app.modelos import ActaEntrega, Contacto, Empresa, Equipo, Licencia, LicenciaAsignacion, Sede, Tenant, Usuario
from app.servicios import avisos

DIAS_GARANTIA = 30
DIAS_RENOVACION = 30


class ErrorCiclo(ValueError):
    pass


# ---- Etiquetas con QR ------------------------------------------------------------------------------------------------

def enlace_equipo(base: str, e: Equipo) -> str:
    return f"{base}/equipos/{e.id}"


def etiquetas_pdf(db: Session, tenant: Tenant, equipos: list[Equipo], base: str) -> bytes:
    """Hoja(s) A4 con etiquetas de 70 × 37 mm (3 columnas × 8 filas): QR a la izquierda; a la derecha la empresa, el
    equipo, su etiqueta o nº de inventario y el número de serie."""
    import qrcode
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    from app.modelos import TIPOS_EQUIPO
    ancho, alto = A4
    col, fil = 3, 8
    w, h = 70 * mm, 37 * mm
    x0, y0 = (ancho - col * w) / 2, (alto - fil * h) / 2
    salida = io.BytesIO()
    c = canvas.Canvas(salida, pagesize=A4)
    c.setTitle(f"Etiquetas de equipos · {tenant.nombre}")
    deps = {d.id: d.nombre for d in db.execute(select(Empresa).where(Empresa.tenant_id == tenant.id)).scalars()}
    for n, e in enumerate(equipos):
        if n and n % (col * fil) == 0:
            c.showPage()
        i = n % (col * fil)
        x = x0 + (i % col) * w
        y = alto - y0 - (i // col + 1) * h
        img = qrcode.make(enlace_equipo(base, e), box_size=6, border=1)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        buf.seek(0)
        lado = h - 6 * mm
        c.drawImage(ImageReader(buf), x + 3 * mm, y + 3 * mm, lado, lado)
        tx = x + lado + 5 * mm
        c.setFont("Helvetica-Bold", 7)
        c.drawString(tx, y + h - 7 * mm, tenant.nombre[:28])
        c.setFont("Helvetica-Bold", 8.5)
        c.drawString(tx, y + h - 12.5 * mm, (e.etiqueta or e.nombre or TIPOS_EQUIPO.get(e.tipo, e.tipo))[:20])
        c.setFont("Helvetica", 7)
        modelo = f"{e.marca} {e.modelo}".strip() or TIPOS_EQUIPO.get(e.tipo, e.tipo)
        c.drawString(tx, y + h - 17 * mm, modelo[:28])
        if e.numero_serie:
            c.drawString(tx, y + h - 21 * mm, f"S/N {e.numero_serie}"[:28])
        c.setFont("Helvetica", 6.5)
        c.drawString(tx, y + 4.5 * mm, (deps.get(e.empresa_id) or "")[:30])
    c.save()
    return salida.getvalue()


# ---- Actas de entrega ------------------------------------------------------------------------------------------------

TIPOS_ACTA = {"entrega": "Acta de entrega", "devolucion": "Acta de devolución"}


def _siguiente_acta(db: Session, tenant_id) -> int:
    return (db.execute(select(func.max(ActaEntrega.numero)).where(ActaEntrega.tenant_id == tenant_id)).scalar() or 0) + 1


def crear_acta(db: Session, tenant: Tenant, e: Equipo, contacto: Contacto | None, tipo: str, datos: dict, firma_png: bytes | None,
               autor: Usuario) -> ActaEntrega:
    """Guarda la firma y el PDF (con su huella) y lo apunta en el historial del equipo. Sin firma solo si se indica quién
    no firma y por qué (queda escrito en el acta)."""
    from app.servicios import it
    if tipo not in TIPOS_ACTA:
        raise ErrorCiclo("Tipo de acta no válido")
    firmante = str(datos.get("firmante", "")).strip()[:160] or (contacto.nombre if contacto else "")
    if not firmante:
        raise ErrorCiclo("Escribe el nombre de quien firma")
    sin_firma = str(datos.get("motivo_sin_firma", "")).strip()[:300]
    if firma_png is None and not sin_firma:
        raise ErrorCiclo("Falta la firma (o el motivo de por qué no se firma)")
    a = ActaEntrega(tenant_id=tenant.id, numero=_siguiente_acta(db, tenant.id), equipo_id=e.id, contacto_id=contacto.id if contacto else None,
                    tipo=tipo, accesorios=str(datos.get("accesorios", "")).strip()[:500], estado_equipo=str(datos.get("estado_equipo", "")).strip()[:300],
                    observaciones=(str(datos.get("observaciones", "")).strip()[:4000] + (f"\nSin firma: {sin_firma}" if firma_png is None else "")).strip(),
                    firmante_nombre=firmante, creado_por_id=autor.id)
    db.add(a)
    db.flush()
    raiz = ajustes().almacen_ruta / str(tenant.id) / "actas"
    raiz.mkdir(parents=True, exist_ok=True)
    if firma_png is not None:
        a.firma_ruta = f"{tenant.id}/actas/firma_{a.id.hex}.png"
        (ajustes().almacen_ruta / a.firma_ruta).write_bytes(firma_png)
    pdf = pdf_acta(db, tenant, a, e, contacto, autor)
    a.pdf_ruta = f"{tenant.id}/actas/acta_{a.numero}_{a.id.hex[:8]}.pdf"
    (ajustes().almacen_ruta / a.pdf_ruta).write_bytes(pdf)
    a.pdf_sha256 = hashlib.sha256(pdf).hexdigest()
    it.evento(db, e, "acta", f"{TIPOS_ACTA[tipo]} nº {a.numero} firmada por {firmante}" if firma_png else
              f"{TIPOS_ACTA[tipo]} nº {a.numero} sin firma ({sin_firma})", autor)
    return a


def pdf_acta(db: Session, tenant: Tenant, a: ActaEntrega, e: Equipo, contacto: Contacto | None, autor: Usuario) -> bytes:
    from zoneinfo import ZoneInfo

    from app.modelos import TIPOS_EQUIPO
    from app.servicios import informes_pdf as pdf
    zona = ZoneInfo(tenant.zona_horaria or "Europe/Madrid")
    fecha = a.creado.astimezone(zona).strftime("%d/%m/%Y %H:%M")
    dep = db.get(Empresa, e.empresa_id)
    sede = db.get(Sede, e.sede_id) if e.sede_id else None
    est = pdf.estilos(tenant)
    filas = [("Empleado", contacto.nombre if contacto else a.firmante_nombre), ("Departamento", dep.nombre if dep else "—")]
    if sede is not None:
        filas.append(("Sede", sede.nombre))
    filas += [("Equipo", f"{TIPOS_EQUIPO.get(e.tipo, e.tipo)} {e.marca} {e.modelo}".strip()), ("Nº de serie", e.numero_serie or "—"),
              ("Etiqueta", e.etiqueta or "—"), ("Nombre en la red", e.nombre or "—"), ("Fecha", fecha)]
    h: list = [pdf.ficha(filas, est, ancho_et=32 * pdf.mm)]
    if a.accesorios:
        h += pdf.seccion("Accesorios", est) + [pdf.p(a.accesorios, est["normal"])]
    if a.estado_equipo:
        h += pdf.seccion("Estado del equipo", est) + [pdf.p(a.estado_equipo, est["normal"])]
    if a.observaciones:
        h += pdf.seccion("Observaciones", est) + [pdf.p(a.observaciones.replace("\n", "<br/>"), est["normal"])]
    h += pdf.seccion("Declaración", est)
    if a.tipo == "entrega":
        texto = ("El empleado recibe el equipo indicado, en el estado descrito, como herramienta de trabajo. Se compromete a "
                 "usarlo para su trabajo, cuidarlo y devolverlo cuando se le pida o al terminar su relación con la empresa, y a "
                 "avisar al departamento de IT de cualquier avería, pérdida o robo.")
    else:
        texto = "El empleado devuelve el equipo indicado, con los accesorios y en el estado descritos."
    h.append(pdf.p(texto, est["normal"]))
    firma = str(ajustes().almacen_ruta / a.firma_ruta) if a.firma_ruta else None
    h += pdf.seccion("Firmas", est)
    h.append(pdf.juntos(pdf.firmas([("Entrega" if a.tipo == "entrega" else "Recibe", None, autor.nombre, fecha,
                                     f"Registrado con su usuario de MASupport ({autor.nombre})"),
                                    ("Recibí conforme" if a.tipo == "entrega" else "Entrega", firma, a.firmante_nombre, fecha)], est)))
    h += pdf.nota_legal("Firmado en pantalla. El sistema guarda la firma y la huella SHA-256 de este documento.", est)
    return pdf.documento(tenant, TIPOS_ACTA[a.tipo], f"Nº {a.numero} · {fecha}", f"Acta {a.numero}", h,
                         destinatario=contacto.nombre if contacto else "")


# ---- Licencias -------------------------------------------------------------------------------------------------------

def usados(db: Session, licencia_ids) -> dict:
    if not licencia_ids:
        return {}
    return dict(db.execute(select(LicenciaAsignacion.licencia_id, func.count()).where(LicenciaAsignacion.licencia_id.in_(list(licencia_ids)))
                           .group_by(LicenciaAsignacion.licencia_id)).all())


def asignar(db: Session, lic: Licencia, equipo: Equipo | None, contacto: Contacto | None) -> None:
    if equipo is None and contacto is None:
        raise ErrorCiclo("Elige un equipo o un empleado")
    cond = [LicenciaAsignacion.licencia_id == lic.id]
    cond.append(LicenciaAsignacion.equipo_id == equipo.id if equipo else LicenciaAsignacion.contacto_id == contacto.id)
    if db.execute(select(LicenciaAsignacion.id).where(*cond)).first():
        raise ErrorCiclo("Ya la tiene asignada")
    if usados(db, [lic.id]).get(lic.id, 0) >= lic.puestos:
        raise ErrorCiclo(f"No quedan puestos libres ({lic.puestos} en total): amplía la licencia o quita una asignación")
    db.add(LicenciaAsignacion(tenant_id=lic.tenant_id, licencia_id=lic.id, equipo_id=equipo.id if equipo else None,
                              contacto_id=contacto.id if contacto else None))


# ---- Avisos diarios --------------------------------------------------------------------------------------------------

def avisos_diarios(db: Session, tenant: Tenant, hoy: date | None = None) -> dict:
    """Una vez por aviso: garantías y renovaciones a 30 días y licencias a sus días. A coordinación (de esa sede)."""
    from app import vocabulario
    if not vocabulario.es_it(tenant):
        return {}
    from app.servicios import tiempo
    hoy = hoy or tiempo.hoy_local(tenant)
    r = {"garantias": 0, "renovaciones": 0, "licencias": 0}
    for e in db.execute(select(Equipo).where(Equipo.tenant_id == tenant.id, Equipo.estado != "retirado", Equipo.garantia_hasta.is_not(None),
                                             Equipo.garantia_hasta >= hoy, Equipo.garantia_hasta <= hoy + timedelta(days=DIAS_GARANTIA),
                                             Equipo.aviso_garantia_en.is_(None))).scalars().all():
        avisos.notificar_varios(db, tenant, avisos.coordinadores(db, tenant.id, e.sede_id), f"La garantía de {_nombre(e)} acaba el {e.garantia_hasta:%d/%m/%Y}",
                                "Revisa si hay que ampliarla o planificar el cambio.", f"/equipos/{e.id}")
        e.aviso_garantia_en = hoy
        r["garantias"] += 1
    for e in db.execute(select(Equipo).where(Equipo.tenant_id == tenant.id, Equipo.estado != "retirado", Equipo.renovacion_prevista.is_not(None),
                                             Equipo.renovacion_prevista <= hoy + timedelta(days=DIAS_RENOVACION),
                                             Equipo.aviso_renovacion_en.is_(None))).scalars().all():
        avisos.notificar_varios(db, tenant, avisos.coordinadores(db, tenant.id, e.sede_id), f"Toca renovar {_nombre(e)} ({e.renovacion_prevista:%d/%m/%Y})",
                                "Renovación prevista en su ciclo de vida.", f"/equipos/{e.id}")
        e.aviso_renovacion_en = hoy
        r["renovaciones"] += 1
    for lic in db.execute(select(Licencia).where(Licencia.tenant_id == tenant.id, Licencia.activa.is_(True), Licencia.caduca.is_not(None),
                                                 Licencia.avisado_en.is_(None))).scalars().all():
        if lic.caduca - timedelta(days=max(0, lic.aviso_dias)) > hoy:
            continue
        caducada = lic.caduca < hoy
        avisos.notificar_varios(db, tenant, avisos.coordinadores(db, tenant.id, lic.sede_id),
                                f"La licencia {lic.producto} {'caducó' if caducada else 'caduca'} el {lic.caduca:%d/%m/%Y}",
                                f"{lic.puestos} {'puesto' if lic.puestos == 1 else 'puestos'}" + (f" · {lic.proveedor}" if lic.proveedor else ""),
                                f"/licencias#lic-{lic.id}", urgente=caducada)
        lic.avisado_en = hoy
        r["licencias"] += 1
    return r


def _nombre(e: Equipo) -> str:
    from app.servicios import it
    return it.nombre_equipo(e)


def _uuid(v):
    try:
        return uuid.UUID(str(v)) if v else None
    except ValueError:
        return None
