"""Asistencias técnicas (externas o propias) y su parte firmado.

Flujo: propuesta → aceptada (o rechazada) → en curso (llegada) → terminada (parte firmado) → validada (o devuelta).
Firma en pantalla = firma electrónica simple (eIDAS art. 3.10 y 25.1): se guarda la imagen, el nombre del firmante, la
fecha y la HUELLA SHA-256 del contenido del parte en ese momento. El parte firmado ya no se modifica; si se devuelve
para corregirlo, la firma anterior queda en la auditoría y hay que volver a firmar.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import math
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import ajustes
from app.modelos import Asistencia, Cita, Empresa, EmpresaExterna, RegistroTiempo, Tenant, Ticket, Usuario
from app.servicios import avisos, correo_saliente
from app.servicios.tickets import mensaje_sistema, siguiente_asistencia, url_base

NOMBRES_ESTADO = {"propuesta": "Pendiente de aceptar", "aceptada": "Aceptada", "rechazada": "Rechazada",
                  "en_curso": "En curso", "terminada": "Parte por validar", "validada": "Validada",
                  "devuelta": "Devuelta para corregir", "anulada": "Anulada"}
MAX_FIRMA = 600 * 1024


def ahora() -> datetime:
    return datetime.now(timezone.utc)


def responsables_externa(db: Session, tenant_id, externa_id) -> list[Usuario]:
    return list(db.execute(select(Usuario).where(Usuario.tenant_id == tenant_id, Usuario.externa_id == externa_id,
                                                 Usuario.rol == "externo_responsable", Usuario.activo.is_(True))).scalars())


def crear(db: Session, tenant: Tenant, ticket: Ticket, creador: Usuario, *, externa: EmpresaExterna | None,
          ejecutor: Usuario | None, modalidad: str, fecha: datetime | None, duracion: int, direccion: str,
          persona: str, telefono: str, instrucciones: str) -> Asistencia:
    a = Asistencia(tenant_id=tenant.id, numero=siguiente_asistencia(db, tenant.id), ticket_id=ticket.id,
                   externa_id=externa.id if externa else None, ejecutor_id=ejecutor.id if ejecutor else None,
                   modalidad=modalidad if modalidad in ("presencial", "remota") else "presencial", estado="propuesta",
                   fecha_prevista=fecha, duracion_prevista_min=max(15, min(duracion, 24 * 60)), direccion=direccion[:300],
                   persona_contacto=persona[:160], telefono_contacto=telefono[:40], instrucciones=instrucciones[:5000],
                   creado_por_id=creador.id)
    # Técnico propio: queda aceptada directamente (no hay subcontrata que deba aceptar).
    if externa is None and ejecutor is not None:
        a.estado = "aceptada"
        a.aceptada_en = ahora()
    db.add(a)
    db.flush()
    quien = externa.nombre if externa else (ejecutor.nombre if ejecutor else "—")
    mensaje_sistema(db, ticket, f"Asistencia {a.numero} pedida a {quien}")
    sincronizar_cita(db, a, ticket)
    base = url_base(db, tenant)
    destinatarios = [ejecutor] if ejecutor else []
    if externa is not None:
        destinatarios += responsables_externa(db, tenant.id, externa.id)
        if externa.email:
            correo_saliente.encolar(db, tenant.id, externa.email, f"Nueva asistencia {a.numero} · {tenant.nombre}",
                                    f"Tiene una nueva asistencia de {tenant.nombre}.\nVéala y acéptela en {base}/asistencias/{a.numero}\n")
    avisos.notificar_varios(db, tenant, destinatarios, f"Asistencia {a.numero} nueva", ticket.asunto, f"/asistencias/{a.numero}",
                            excepto=creador.id)
    return a


def sincronizar_cita(db: Session, a: Asistencia, ticket: Ticket) -> None:
    """La asistencia con fecha y ejecutor aparece en su agenda (y se mueve con ella)."""
    cita = db.execute(select(Cita).where(Cita.asistencia_id == a.id)).scalar_one_or_none()
    if a.fecha_prevista is None or a.ejecutor_id is None or a.estado in ("rechazada", "anulada"):
        if cita is not None:
            db.delete(cita)
        return
    if cita is None:
        cita = Cita(tenant_id=a.tenant_id, asistencia_id=a.id, ticket_id=ticket.id, usuario_id=a.ejecutor_id, titulo="", inicio=a.fecha_prevista,
                    fin=a.fecha_prevista)
        db.add(cita)
    cita.usuario_id = a.ejecutor_id
    cita.titulo = f"Asistencia {a.numero}: {ticket.asunto}"[:160]
    cita.inicio = a.fecha_prevista
    cita.fin = a.fecha_prevista + timedelta(minutes=a.duracion_prevista_min)
    cita.lugar = a.direccion if a.modalidad == "presencial" else "Remota"
    cita.avisado = False


def contenido_parte(a: Asistencia, ticket: Ticket) -> dict:
    # Los kilómetros entran en la huella solo si los hay: así los partes firmados antes (sin kilómetros) siguen cuadrando.
    return {"asistencia": a.numero, "ticket": ticket.numero, "asunto": ticket.asunto, "modalidad": a.modalidad,
            "llegada": a.llegada_en.isoformat() if a.llegada_en else None, "salida": a.salida_en.isoformat() if a.salida_en else None,
            "minutos": a.minutos, "trabajo": a.trabajo_realizado, "materiales": a.materiales, "firmante": a.firmante_nombre,
            "firmado_en": a.firmado_en.isoformat() if a.firmado_en else None} | ({"equipos": a.equipos_parte} if a.equipos_parte else {}) \
        | ({"km": a.km} if a.km else {})


MAX_KM = 5000


def leer_km(valor) -> int:
    """Kilómetros de ida y vuelta escritos en el parte (enteros, 0 a 5.000)."""
    try:
        return max(0, min(MAX_KM, round(float(str(valor or "0").replace(",", ".")))))
    except ValueError:
        return 0


def preparar_parte(db: Session, a: Asistencia) -> None:
    """Fija los equipos del parte tal como están al firmar (entran en la huella)."""
    from app.servicios.it import texto_equipos_parte
    a.equipos_parte = texto_equipos_parte(db, a)


def huella_parte(a: Asistencia, ticket: Ticket, firma_sha: str) -> str:
    datos = contenido_parte(a, ticket) | {"firma_sha256": firma_sha}
    return hashlib.sha256(json.dumps(datos, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def leer_firma(data_url: str) -> bytes:
    """data:image/png;base64,... → bytes PNG comprobados (imagen real, tamaño limitado)."""
    if not data_url.startswith("data:image/png;base64,"):
        raise ValueError("Falta la firma")
    datos = base64.b64decode(data_url.split(",", 1)[1], validate=True)
    if len(datos) > MAX_FIRMA or len(datos) < 200:
        raise ValueError("La firma no es válida")
    from PIL import Image
    with Image.open(io.BytesIO(datos)) as im:
        im.verify()
        if im.format != "PNG":
            raise ValueError("La firma no es válida")
    return datos


def firmar(db: Session, tenant: Tenant, a: Asistencia, ticket: Ticket, firma_png: bytes, firmante: str) -> None:
    rel = f"{tenant.id}/firmas/{uuid.uuid4().hex}.png"
    ruta = ajustes().almacen_ruta / rel
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_bytes(firma_png)
    a.firma_ruta = rel
    a.firmante_nombre = firmante.strip()[:160]
    a.firmado_en = ahora()
    preparar_parte(db, a)
    a.huella = huella_parte(a, ticket, hashlib.sha256(firma_png).hexdigest())
    a.estado = "terminada"


def minutos_entre(a: Asistencia) -> int:
    if a.llegada_en and a.salida_en and a.salida_en > a.llegada_en:
        return max(1, math.ceil((a.salida_en - a.llegada_en).total_seconds() / 60))
    return 0


def validar(db: Session, tenant: Tenant, a: Asistencia, ticket: Ticket, coordinador: Usuario) -> None:
    a.estado = "validada"
    a.validada_en = ahora()
    a.validada_por_id = coordinador.id
    mensaje_sistema(db, ticket, f"Parte de la asistencia {a.numero} validado ({coordinador.nombre})")
    # Técnico propio: el tiempo de la asistencia pasa a su registro (pendiente de confirmar por él).
    if a.externa_id is None and a.ejecutor_id and a.minutos and a.llegada_en:
        ya = db.execute(select(RegistroTiempo).where(RegistroTiempo.asistencia_id == a.id)).scalar_one_or_none()
        if ya is None:
            db.add(RegistroTiempo(tenant_id=tenant.id, ticket_id=ticket.id, usuario_id=a.ejecutor_id, asistencia_id=a.id,
                                  inicio=a.llegada_en, fin=a.llegada_en + timedelta(minutes=a.minutos), minutos=a.minutos,
                                  origen="asistencia", nota=f"Asistencia {a.numero}"))
    if a.ejecutor_id:
        avisos.notificar(db, tenant, db.get(Usuario, a.ejecutor_id), f"Parte de la asistencia {a.numero} validado", ticket.asunto,
                         f"/asistencias/{a.numero}")


def pdf_parte(db: Session, tenant: Tenant, a: Asistencia, ticket: Ticket) -> bytes:
    """Parte de asistencia técnica con la maqueta de los informes (informes_pdf): cabecera con logotipo y color de la
    empresa, datos en rejilla, cifras, trabajo realizado, recuadros de firma y huella de verificación."""
    from zoneinfo import ZoneInfo

    from app.servicios import informes_pdf as pdf
    from app.vocabulario import es_it

    zona = ZoneInfo(tenant.zona_horaria or "Europe/Madrid")

    def f(d, hora=True):
        return d.astimezone(zona).strftime("%d/%m/%Y %H:%M" if hora else "%d/%m/%Y") if d else "—"

    empresa = db.get(Empresa, ticket.empresa_id) if ticket.empresa_id else None
    ext = db.get(EmpresaExterna, a.externa_id) if a.externa_id else None
    ejecutor = db.get(Usuario, a.ejecutor_id) if a.ejecutor_id else None
    it_interno = es_it(tenant)
    est = pdf.estilos(tenant)
    pares = [("Departamento" if it_interno else "Cliente", empresa.nombre if empresa else "—"), ("Ticket", f"{ticket.codigo} · {ticket.asunto}"),
             ("Persona de contacto", a.persona_contacto or "—"), ("Teléfono", a.telefono_contacto or "—"),
             ("Técnico", ejecutor.nombre if ejecutor else "—"), ("Empresa del técnico", ext.nombre if ext else tenant.nombre),
             ("Modalidad", a.modalidad.capitalize()), ("Fecha", f(a.llegada_en or a.fecha_prevista, False))]
    if a.modalidad == "presencial":
        pares.append(("Dirección", a.direccion or "—"))
    h: list = [pdf.ficha(pares, est, ancho_et=34 * pdf.mm), pdf.Spacer(1, 4 * pdf.mm)]
    cifras = [(f(a.llegada_en).split(" ")[-1] if a.llegada_en else "—", "Llegada"), (f(a.salida_en).split(" ")[-1] if a.salida_en else "—", "Salida"),
              (pdf.hm(a.minutos), "Tiempo de trabajo")]
    if a.modalidad == "presencial":
        cifras.append((f"{a.km} km" if a.km else "—", "Desplazamiento (ida y vuelta)"))
    h.append(pdf.cifras(cifras, tenant, est))
    if a.instrucciones:
        h += pdf.seccion("Motivo de la asistencia", est) + [pdf.p(a.instrucciones, est["normal"])]
    h += pdf.seccion("Trabajo realizado", est) + [pdf.p(a.trabajo_realizado or "—", est["normal"])]
    if a.materiales:
        h += pdf.seccion("Materiales", est) + [pdf.p(a.materiales, est["normal"])]
    if a.equipos_parte:
        h += pdf.seccion("Equipos", est) + [pdf.p(a.equipos_parte, est["normal"])]
    firma = None
    if a.firma_ruta:
        ruta = ajustes().almacen_ruta / a.firma_ruta
        firma = str(ruta) if ruta.exists() else None
    conforme = "Conforme del empleado" if it_interno else "Conforme del cliente"
    # Técnico: no firma en pantalla; el parte lo registra con su usuario (él o el responsable de su externa: parte_por_id).
    registrado = ""
    if a.firmado_en:
        quien = db.get(Usuario, a.parte_por_id) if a.parte_por_id else ejecutor
        registrado = ("Parte registrado por el técnico con su usuario de MASupport" if quien is None or quien is ejecutor
                      else f"Parte registrado por {quien.nombre} con su usuario de MASupport")
    h += pdf.seccion("Conformidad", est)
    h.append(pdf.juntos(pdf.firmas([(conforme, firma, a.firmante_nombre or "", f(a.firmado_en) if a.firmado_en else ""),
                                    ("Técnico", None, (ejecutor.nombre if ejecutor else "") + (f" ({ext.nombre})" if ext else ""),
                                     f(a.firmado_en or a.salida_en) if (a.firmado_en or a.salida_en) else "", registrado)], est)))
    h += pdf.nota_legal(f"Huella del parte (SHA-256): {a.huella or '—'}. Firma electrónica simple realizada en pantalla "
                        "(Reglamento (UE) 910/2014, arts. 3.10 y 25.1): la huella permite comprobar que el contenido no ha cambiado "
                        "desde la firma.", est)
    destino = empresa.nombre if empresa else ""
    return pdf.documento(tenant, "Parte de asistencia técnica", f"{destino + ' · ' if destino else ''}{ticket.codigo}",
                         f"Parte nº {a.numero}", h, destino)
