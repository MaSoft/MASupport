"""Exportación de datos de la empresa de soporte (tickets con mensajes, base de conocimiento, empresas y contactos) en
Excel, CSV (ZIP) o JSON, y definición de campos que comparte la importación (cabeceras propias y sinónimos de otros
programas).

- RGPD art. 28.3.g: al terminar el encargo, el responsable puede pedir que se le devuelvan todos los datos; también
  sirve de copia y para llevarse los datos a otro programa (art. 20, portabilidad, en formato estructurado y de uso
  común). Lo descarga solo el administrador y queda en la auditoría.
- Los contactos suprimidos (bloqueados, art. 32 LOPDGDD) no se exportan.
- Inyección de fórmulas: un texto que empieza por = + - @ se escapa en CSV y Excel.
"""

from __future__ import annotations

import csv
import io
import json
import re
import unicodedata
import zipfile
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modelos import (
    ArticuloConocimiento,
    Contacto,
    Empresa,
    Grupo,
    Mensaje,
    Tenant,
    Ticket,
    Usuario,
)
from app.servicios import tiempo
from app.version import VERSION

TIPOS = {"tickets": "Tickets", "conocimiento": "Base de conocimiento", "empresas": "Empresas", "contactos": "Contactos"}
FORMATOS = {"xlsx": "Excel", "csv": "CSV (ZIP)", "json": "JSON"}

# Campos de cada conjunto: (clave, cabecera al exportar, sinónimos en otros programas). Los sinónimos se comparan sin
# tildes, en minúsculas y sin signos («Created time» = «created_time» = «createdtime»).
CAMPOS: dict[str, list[tuple[str, str, tuple[str, ...]]]] = {
    "empresas": [
        ("ref", "Referencia", ("id", "company id", "organization id", "id de la empresa", "account id", "external id")),
        ("nombre", "Nombre", ("name", "company name", "company", "organization", "organization name", "empresa", "cliente",
                              "account name", "entity", "entidad", "razon social")),
        ("nif", "NIF", ("cif", "vat", "vat number", "tax id", "nif/cif")),
        ("dominios", "Dominios de correo", ("domains", "domain", "domain names", "dominios", "dominio", "company domain name")),
        ("direccion", "Dirección", ("address", "direccion", "street", "billing street")),
        ("telefono", "Teléfono", ("phone", "phone number", "telefono", "work phone")),
        ("notas", "Notas", ("notes", "note", "description", "descripcion", "details", "comment", "comments")),
        ("activo", "Activa", ("active", "activa", "activo")),
    ],
    "contactos": [
        ("ref", "Referencia", ("id", "contact id", "user id", "requester id", "id del contacto", "external id")),
        ("nombre", "Nombre", ("name", "full name", "contact name", "nombre completo", "display name", "requester name")),
        ("email", "Correo", ("email", "e-mail", "email address", "primary email", "correo electronico", "mail")),
        ("telefono", "Teléfono", ("phone", "work phone", "mobile", "mobile phone", "telefono", "movil", "phone number")),
        ("cargo", "Cargo", ("title", "job title", "cargo", "puesto", "position")),
        ("empresa", "Empresa", ("company", "company name", "organization", "organization name", "empresa", "account name",
                                "entity", "entidad", "cliente")),
        ("empresa_ref", "Referencia de la empresa", ("company id", "organization id", "account id")),
        ("nivel", "Nivel", ("nivel", "level")),
        ("activo", "Activo", ("active", "activo")),
    ],
    "tickets": [
        ("ref", "Referencia", ("ticket id", "id", "ticket number", "ticket no", "number", "numero", "issue key", "key",
                               "issue id", "id del ticket", "request id", "ticket")),
        ("numero", "Número", ()),
        ("asunto", "Asunto", ("subject", "summary", "title", "titulo", "asunto del ticket", "ticket subject", "issue")),
        ("descripcion", "Descripción", ("description", "description text", "body", "content", "contenido", "descripcion",
                                        "message", "mensaje", "ticket description")),
        ("estado", "Estado", ("status", "state", "estado del ticket", "ticket status", "resolution status")),
        ("prioridad", "Prioridad", ("priority", "urgency", "urgencia", "ticket priority")),
        ("tipo", "Tipo", ("type", "ticket type", "issue type", "tipo de ticket", "request type")),
        ("categoria", "Categoría", ("category", "categoria", "subcategory", "subcategoria", "tema", "topic", "product area", "area")),
        ("origen", "Origen", ("source", "channel", "canal", "via", "request source", "origin", "ticket source")),
        ("empresa", "Empresa", ("company", "company name", "organization", "organization name", "account name", "entity",
                                "entidad", "cliente", "requester organization", "empresa del contacto")),
        ("email", "Correo del contacto", ("email", "requester email", "contact email", "reporter email", "e-mail",
                                          "correo", "from", "from email", "requester e-mail", "email address")),
        ("contacto", "Contacto", ("requester", "requester name", "full name", "contact", "contact name", "reporter",
                                  "nombre", "solicitante", "name", "customer", "customer name")),
        ("tecnico", "Técnico", ("agent", "assignee", "assigned to", "assigned agent", "asignado", "tecnico", "agente",
                                "assignee email", "agent email", "owner", "ticket owner", "assigned to - technician")),
        ("grupo", "Grupo", ("group", "team", "assigned group", "grupo", "department", "departamento", "queue", "cola")),
        ("etiquetas", "Etiquetas", ("tags", "labels", "etiquetas", "label")),
        ("creado", "Creado", ("created time", "created at", "created", "created date", "creation date", "date created",
                              "fecha de creacion", "opening date", "fecha de apertura", "create date", "fecha")),
        ("actualizado", "Actualizado", ("last update time", "updated at", "updated", "last updated", "last modified",
                                        "last update", "fecha de actualizacion", "modified")),
        ("resuelto", "Resuelto", ("resolved time", "resolved at", "resolved", "solved at", "resolution date", "solve date",
                                  "fecha de resolucion", "resolved date")),
        ("cerrado", "Cerrado", ("closed time", "closed at", "closed", "close date", "closing date", "fecha de cierre", "closed date")),
        ("satisfaccion", "Satisfacción", ()),
    ],
    "mensajes": [
        ("ticket_ref", "Ticket", ("ticket id", "ticket", "ticket number", "issue key", "id del ticket", "referencia del ticket")),
        ("numero", "Número de ticket", ()),
        ("fecha", "Fecha", ("created at", "created", "date", "fecha", "created time", "time")),
        ("autor", "Autor", ("author", "user", "from", "author name", "usuario", "remitente")),
        ("autor_email", "Correo del autor", ("author email", "from email", "user email", "email")),
        ("tipo", "Tipo", ("private", "public", "internal", "visibility", "visibilidad")),
        ("texto", "Texto", ("body", "body text", "plain body", "comment", "text", "message", "content", "cuerpo", "mensaje")),
    ],
    "conocimiento": [
        ("ref", "Referencia", ("id", "article id", "external id")),
        ("titulo", "Título", ("title", "titulo", "name", "subject", "article title", "question", "pregunta")),
        ("sintomas", "Síntomas", ("symptoms", "sintomas", "problem", "problema")),
        ("causa", "Causa", ("cause", "causa", "root cause")),
        ("solucion", "Solución", ("solution", "solucion", "description", "description text", "body", "content", "answer",
                                  "respuesta", "contenido", "article body", "texto")),
        ("categoria", "Categoría", ("category", "categoria", "folder", "carpeta", "section", "seccion", "category name", "folder name")),
        ("etiquetas", "Etiquetas", ("tags", "labels", "etiquetas", "label names", "keywords")),
        ("ambito", "Ámbito", ("product", "producto", "scope", "ambito")),
        ("estado", "Estado", ("status", "state", "draft", "estado", "published")),
        ("publico", "A mostrar", ("public", "publico", "visibility", "visible", "a mostrar", "mostrar")),
    ],
}

ORDEN_IMPORTACION = ("empresas", "contactos", "conocimiento", "tickets", "mensajes")
NOMBRES_CONJUNTO = TIPOS | {"mensajes": "Mensajes de los tickets"}


def normalizar(texto: str) -> str:
    t = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def celda(v):
    """Un texto que empieza por = + - @ se tomaría como fórmula al abrir el archivo (inyección de fórmulas)."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", chr(9), chr(13)):
        return "'" + v
    return v


def _ref(obj) -> str:
    return obj.ref_externa or f"masupport:{obj.id}"


# ---- Lectura de los datos ---------------------------------------------------------------------------------------

def filas(db: Session, tenant: Tenant, tipo: str, *, internas: bool = True) -> list[dict]:
    """Filas de un conjunto como {clave: valor}; fechas como datetime con zona (se formatean al escribir)."""
    tid = tenant.id
    empresas = {e.id: e for e in db.execute(select(Empresa).where(Empresa.tenant_id == tid)).scalars()}
    if tipo == "empresas":
        return [{"ref": _ref(e), "nombre": e.nombre, "nif": e.nif, "dominios": e.dominios_correo, "direccion": e.direccion,
                 "telefono": e.telefono, "notas": e.notas, "activo": "sí" if e.activo else "no"}
                for e in sorted(empresas.values(), key=lambda e: e.nombre.lower())]
    if tipo == "contactos":
        return [{"ref": _ref(c), "nombre": c.nombre, "email": c.email, "telefono": c.telefono, "cargo": c.cargo,
                 "empresa": empresas[c.empresa_id].nombre if c.empresa_id in empresas else "",
                 "empresa_ref": _ref(empresas[c.empresa_id]) if c.empresa_id in empresas else "", "nivel": c.nivel,
                 "activo": "sí" if c.activo else "no"}
                for c in db.execute(select(Contacto).where(Contacto.tenant_id == tid, Contacto.bloqueado_en.is_(None))
                                    .order_by(Contacto.nombre)).scalars()]
    if tipo == "conocimiento":
        return [{"ref": _ref(a), "titulo": a.titulo, "sintomas": a.sintomas, "causa": a.causa, "solucion": a.solucion,
                 "solucion_mostrar": a.solucion_mostrar,
                 "categoria": a.categoria, "etiquetas": a.etiquetas, "ambito": a.ambito, "estado": a.estado,
                 "publico": "sí" if a.publico else "no"}
                for a in db.execute(select(ArticuloConocimiento).where(ArticuloConocimiento.tenant_id == tid)
                                    .order_by(ArticuloConocimiento.titulo)).scalars()]
    contactos = {c.id: c for c in db.execute(select(Contacto).where(Contacto.tenant_id == tid)).scalars()}
    personal = {u.id: u for u in db.execute(select(Usuario).where(Usuario.tenant_id == tid)).scalars()}
    grupos = {g.id: g.nombre for g in db.execute(select(Grupo).where(Grupo.tenant_id == tid)).scalars()}

    def persona(cid):
        c = contactos.get(cid)
        return (None if c is None or c.bloqueado_en else c)

    tickets = list(db.execute(select(Ticket).where(Ticket.tenant_id == tid).order_by(Ticket.numero)).scalars())
    from app.servicios import categorias as cats
    nombres_cat = cats.nombres(db, tid)
    if tipo == "tickets":
        primeros = {}
        for m in db.execute(select(Mensaje).where(Mensaje.tenant_id == tid, Mensaje.tipo == "publico").order_by(Mensaje.creado)).scalars():
            primeros.setdefault(m.ticket_id, m.cuerpo)
        salida = []
        for t in tickets:
            c = persona(t.contacto_id)
            tec = personal.get(t.asignado_id)
            salida.append({"ref": _ref(t), "numero": t.numero, "asunto": t.asunto, "descripcion": primeros.get(t.id, ""),
                           "estado": t.estado, "prioridad": t.prioridad, "tipo": t.tipo,
                           "categoria": nombres_cat.get(t.categoria_id, ""), "origen": t.origen,
                           "empresa": empresas[t.empresa_id].nombre if t.empresa_id in empresas else "",
                           "email": c.email if c else "", "contacto": c.nombre if c else "", "tecnico": tec.email if tec else "",
                           "grupo": grupos.get(t.grupo_id, ""), "etiquetas": t.etiquetas, "creado": t.creado,
                           "actualizado": t.actualizado, "resuelto": t.resuelto_en, "cerrado": t.cerrado_en,
                           "satisfaccion": t.satisfaccion if t.satisfaccion is not None else ""})
        return salida
    if tipo == "mensajes":
        por_id = {t.id: t for t in tickets}
        tipos = ("publico", "interno", "sistema") if internas else ("publico",)
        salida = []
        for m in db.execute(select(Mensaje).where(Mensaje.tenant_id == tid, Mensaje.tipo.in_(tipos))
                            .order_by(Mensaje.ticket_id, Mensaje.creado)).scalars():
            t = por_id.get(m.ticket_id)
            if t is None:
                continue
            u = personal.get(m.autor_usuario_id)
            c = persona(m.autor_contacto_id)
            if m.autor_contacto_id and c is None:
                autor, correo = "(contacto suprimido)", ""
            else:
                autor, correo = m.autor_nombre, (u.email if u else (c.email if c else ""))
            salida.append({"ticket_ref": _ref(t), "numero": t.numero, "fecha": m.creado, "autor": autor,
                           "autor_email": correo, "tipo": m.tipo, "texto": m.cuerpo})
        return salida
    raise ValueError(tipo)


def conjuntos_de(tipos: list[str]) -> list[str]:
    """Los tickets van siempre con sus mensajes (dos tablas)."""
    salida = []
    for t in ("empresas", "contactos", "conocimiento", "tickets"):
        if t in tipos:
            salida += ["tickets", "mensajes"] if t == "tickets" else [t]
    return salida


# ---- Escritura -------------------------------------------------------------------------------------------------

def _texto_fecha(v, zona) -> str:
    return v.astimezone(zona).strftime("%d/%m/%Y %H:%M") if isinstance(v, datetime) else ("" if v is None else v)


def exportar(db: Session, tenant: Tenant, tipos: list[str], formato: str, *, internas: bool = True) -> tuple[bytes, str, str]:
    """Devuelve (contenido, nombre de archivo, tipo MIME)."""
    conjuntos = conjuntos_de(tipos)
    if not conjuntos or formato not in FORMATOS:
        raise ValueError("Elige qué exportar y el formato")
    zona = tiempo.zona(tenant)
    datos = {c: filas(db, tenant, c, internas=internas) for c in conjuntos}
    sello = datetime.now(zona).strftime("%Y%m%d_%H%M")
    base = f"masupport_{'todo' if len(tipos) == len(TIPOS) else '_'.join(t for t in TIPOS if t in tipos)}_{sello}"
    if formato == "json":
        def ser(v):
            return v.isoformat() if isinstance(v, datetime) else v
        doc = {"formato": "masupport", "version": VERSION, "empresa_de_soporte": tenant.nombre,
               "exportado": datetime.now(UTC).isoformat()}
        doc |= {c: [{k: ser(v) for k, v in f.items()} for f in filas_c] for c, filas_c in datos.items()}
        return json.dumps(doc, ensure_ascii=False, indent=1).encode("utf-8"), base + ".json", "application/json"
    if formato == "csv":
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for c, filas_c in datos.items():
                texto = io.StringIO()
                w = csv.writer(texto, delimiter=";", lineterminator="\r\n")
                campos = CAMPOS[c]
                w.writerow([cab for _, cab, _ in campos])
                for f in filas_c:
                    w.writerow([celda(_texto_fecha(f.get(k), zona)) for k, _, _ in campos])
                # BOM: Excel en español abre el CSV con tildes y punto y coma sin preguntar.
                z.writestr(f"{c}.csv", "﻿" + texto.getvalue())
        return buf.getvalue(), base + ".zip", "application/zip"
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook()
    wb.remove(wb.active)
    for c, filas_c in datos.items():
        ws = wb.create_sheet(NOMBRES_CONJUNTO[c][:31])
        campos = CAMPOS[c]
        ws.append([cab for _, cab, _ in campos])
        for celda_cab in ws[1]:
            celda_cab.font = Font(bold=True, color="FFFFFF")
            celda_cab.fill = PatternFill("solid", fgColor="1A3A5C")
        for f in filas_c:
            ws.append([v.astimezone(zona).replace(tzinfo=None) if isinstance(v, datetime) else celda(v)
                       for v in (f.get(k) for k, _, _ in campos)])
        for i, (k, _, _) in enumerate(campos, start=1):
            letra = ws.cell(row=1, column=i).column_letter
            ancho = {"descripcion": 60, "texto": 80, "solucion": 70, "sintomas": 40, "causa": 40, "asunto": 45, "titulo": 45}.get(k, 18)
            ws.column_dimensions[letra].width = ancho
            if k in ("creado", "actualizado", "resuelto", "cerrado", "fecha"):
                for fila in ws.iter_rows(min_row=2, min_col=i, max_col=i):
                    fila[0].number_format = "DD/MM/YYYY HH:MM"
        ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), base + ".xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
