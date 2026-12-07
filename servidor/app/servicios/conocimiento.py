"""Base de conocimiento de cada empresa de soporte: búsqueda de artículos parecidos, resultado en cada ticket,
errores recurrentes y alta de artículos desde un ticket resuelto.

La búsqueda es la de texto de PostgreSQL en español (sin servicios externos): las palabras del ticket se buscan en
título, síntomas, causa, solución, etiquetas, ámbito y categoría, y se ordena por relevancia (ts_rank). Todo es de la
empresa de la sesión (seguridad por filas): nunca se mezclan artículos ni tickets de empresas distintas.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, literal_column, select
from sqlalchemy.orm import Session

from app.modelos import ArticuloConocimiento, Empresa, Mensaje, Tenant, Ticket, TicketArticulo, Usuario

# Misma expresión que el índice ix_articulo_busqueda (migración 0003).
TEXTO_ARTICULO = ("to_tsvector('spanish', coalesce(articulos_conocimiento.titulo, '') || ' ' || coalesce(articulos_conocimiento.sintomas, '')"
                  " || ' ' || coalesce(articulos_conocimiento.causa, '') || ' ' || coalesce(articulos_conocimiento.solucion, '')"
                  " || ' ' || coalesce(articulos_conocimiento.etiquetas, '') || ' ' || coalesce(articulos_conocimiento.ambito, '')"
                  " || ' ' || coalesce(articulos_conocimiento.categoria, ''))")
# Para ordenar pesa más coincidir en el título (A) que en síntomas, etiquetas y ámbito (B) o en causa y solución (C).
DOC_PONDERADO = ("setweight(to_tsvector('spanish', coalesce(articulos_conocimiento.titulo, '')), 'A') || "
                 "setweight(to_tsvector('spanish', coalesce(articulos_conocimiento.sintomas, '') || ' ' || coalesce(articulos_conocimiento.etiquetas, '')"
                 " || ' ' || coalesce(articulos_conocimiento.ambito, '') || ' ' || coalesce(articulos_conocimiento.categoria, '')), 'B') || "
                 "setweight(to_tsvector('spanish', coalesce(articulos_conocimiento.causa, '') || ' ' || coalesce(articulos_conocimiento.solucion, '')), 'C')")
# Solo se muestran los parecidos que se acercan al mejor (fracción de su relevancia) y con un mínimo absoluto.
FRACCION_DEL_MEJOR = 0.4
RELEVANCIA_MINIMA = 0.02
# Relevancia mínima para enlazar solo un artículo a un ticket (varias palabras del título en común).
UMBRAL_AUTOMATICO = 0.25
RECURRENTE_DIAS = 7
RECURRENTE_MINIMO = 3
_PALABRAS_VACIAS = set("""a al algo ante antes como con contra cual cuando de del desde donde durante el ella ellos en entre era es esa
ese eso esta este esto estos ha hace hacer han hasta hay la las le les lo los mas me mi mis muy nada ni no nos o os otra otro para pero
poco por porque que se ser si sin sobre son su sus tambien te tiene todo todos tu un una uno unos usted ustedes ya yo buenos buenas
dias tardes hola gracias saludos favor ayuda problema error """.split())

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
_TELEFONO = re.compile(r"(?<!\d)(?:\+?34[ .-]?)?[6-9]\d{2}[ .-]?\d{3}[ .-]?\d{3}(?!\d)")
_IBAN = re.compile(r"\bES\d{2}[ ]?(?:\d{4}[ ]?){5}\b", re.IGNORECASE)
_SECRETO = re.compile(r"(contrase[ñn]a|password|passwd|pwd|clave|pin|bitlocker)\s*[:=]\s*\S{3,}", re.IGNORECASE)


def ahora() -> datetime:
    return datetime.now(timezone.utc)


def anonimizar(texto: str, nombres: list[str] | None = None) -> str:
    """Quita los datos personales y secretos que no hacen falta para entender un problema técnico: correos,
    teléfonos, IBAN, contraseñas escritas y los nombres indicados (RGPD art. 5.1.c, minimización)."""
    t = texto or ""
    t = _SECRETO.sub(lambda m: f"{m.group(1)}: [retirado]", t)
    t = _EMAIL.sub("[correo]", t)
    t = _IBAN.sub("[cuenta]", t)
    t = _TELEFONO.sub("[teléfono]", t)
    for n in sorted({x.strip() for x in (nombres or []) if x and len(x.strip()) >= 3}, key=len, reverse=True):
        t = re.sub(re.escape(n), "[persona]", t, flags=re.IGNORECASE)
    return t


def _sin_tildes(p: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", p) if not unicodedata.combining(c))


def consulta(texto: str, maximo: int = 14) -> str:
    """Consulta «palabra1:* | palabra2:* ...» para to_tsquery (cualquier palabra suma; la relevancia ordena)."""
    vistas, palabras = set(), []
    for p in re.findall(r"[0-9a-záéíóúñüA-ZÁÉÍÓÚÑÜ]{3,}", texto or ""):
        p = p.lower()
        clave = _sin_tildes(p)
        if clave in _PALABRAS_VACIAS or clave in vistas:
            continue
        vistas.add(clave)
        palabras.append(p)
        if len(palabras) >= maximo:
            break
    return " | ".join(f"{p}:*" for p in palabras)


def visible_para_contacto(nivel: str | None):
    """Artículos que puede abrir un contacto: los que tienen solución a mostrar y los que abren la solución interna a su
    nivel (Usuario, Autorizado, Directivo). Qué apartados ve dentro: ver ve_interna."""
    from sqlalchemy import or_
    cond = ArticuloConocimiento.solucion_mostrar != ""
    if nivel:
        cond = or_(cond, ArticuloConocimiento.niveles_ver.like(f"%,{nivel},%"))
    return cond


def niveles_de(a: ArticuloConocimiento) -> list[str]:
    return [n for n in (a.niveles_ver or "").split(",") if n]


def ve_interna(a: ArticuloConocimiento, nivel: str | None) -> bool:
    """¿Ve este contacto la solución interna? Solo si su nivel está marcado en el artículo."""
    return bool(nivel) and nivel in niveles_de(a)


def parte_mostrar(solucion: str) -> str:
    """De una solución con pasos para el usuario y pasos «Técnico: …», la parte que puede seguir el usuario (base inicial)."""
    import re
    pasos = [p for p in solucion.split("\n") if p.strip() and not re.match(r"^\s*(\d+\.\s*)?T[ée]cnico\b", p)]
    return "\n".join(re.sub(r"^\s*\d+\.\s*", f"{i}. ", p) if re.match(r"^\s*\d+\.", p) else p for i, p in enumerate(pasos, 1))


def buscar(db: Session, tenant_id, texto: str, *, solo_publicos: bool = False, nivel: str | None = None, estados=("publicado",),
           limite: int = 5, excluir: set | None = None) -> list[tuple[ArticuloConocimiento, float]]:
    """``solo_publicos``: para un contacto (con su ``nivel``): ver visible_para_contacto."""
    q = consulta(texto)
    if not q:
        return []
    documento = literal_column(TEXTO_ARTICULO)
    tsq = func.to_tsquery(literal_column("'spanish'::regconfig"), q)
    rango = func.ts_rank(literal_column(DOC_PONDERADO), tsq).label("rango")
    stmt = (select(ArticuloConocimiento, rango)
            .where(ArticuloConocimiento.tenant_id == tenant_id, ArticuloConocimiento.estado.in_(estados), documento.op("@@")(tsq))
            .order_by(rango.desc(), ArticuloConocimiento.aciertos.desc()).limit(limite + len(excluir or ())))
    if solo_publicos:
        stmt = stmt.where(visible_para_contacto(nivel))
    filas = [(a, float(r)) for a, r in db.execute(stmt).all() if not excluir or a.id not in excluir]
    if filas:
        corte = max(RELEVANCIA_MINIMA, filas[0][1] * FRACCION_DEL_MEJOR)
        filas = [f for f in filas if f[1] >= corte]
    return filas[:limite]


def texto_ticket(db: Session, ticket: Ticket) -> str:
    primero = db.execute(select(Mensaje.cuerpo).where(Mensaje.ticket_id == ticket.id, Mensaje.tipo != "sistema")
                         .order_by(Mensaje.creado).limit(1)).scalar_one_or_none() or ""
    return f"{ticket.asunto}. {primero[:1500]}"


def parecidos(db: Session, ticket: Ticket, limite: int = 5) -> list[tuple[ArticuloConocimiento, float]]:
    return buscar(db, ticket.tenant_id, texto_ticket(db, ticket), limite=limite)


def relacionados(db: Session, ticket: Ticket) -> dict:
    """Para la ficha: artículos enlazados (con su resultado) y otros parecidos."""
    enlaces = {ta.articulo_id: ta for ta in db.execute(select(TicketArticulo).where(TicketArticulo.ticket_id == ticket.id)).scalars()}
    enlazados = []
    if enlaces:
        for a in db.execute(select(ArticuloConocimiento).where(ArticuloConocimiento.id.in_(enlaces.keys()))).scalars():
            enlazados.append((a, enlaces[a.id]))
    otros = parecidos(db, ticket, limite=5 + len(enlaces))
    otros = [(a, r) for a, r in otros if a.id not in enlaces][:5]
    return {"enlazados": enlazados, "parecidos": otros}


def porcentaje_acierto(a: ArticuloConocimiento) -> int | None:
    total = (a.aciertos or 0) + (a.fallos or 0)
    return round(100 * (a.aciertos or 0) / total) if total else None


def marcar_resultado(db: Session, ticket: Ticket, articulo: ArticuloConocimiento, resultado: str, usuario: Usuario | None) -> None:
    """El técnico indica si el artículo le sirvió en este ticket (o lo deja enlazado sin más)."""
    if resultado not in ("", "sirvio", "no_sirvio"):
        raise ValueError("Resultado no válido")
    ta = db.execute(select(TicketArticulo).where(TicketArticulo.ticket_id == ticket.id,
                                                 TicketArticulo.articulo_id == articulo.id)).scalar_one_or_none()
    if ta is None:
        ta = TicketArticulo(tenant_id=ticket.tenant_id, ticket_id=ticket.id, articulo_id=articulo.id, automatico=False, resultado="")
        db.add(ta)
        articulo.usos = (articulo.usos or 0) + 1
    anterior = ta.resultado
    if anterior == "sirvio":
        articulo.aciertos = max(0, (articulo.aciertos or 0) - 1)
    elif anterior == "no_sirvio":
        articulo.fallos = max(0, (articulo.fallos or 0) - 1)
    if resultado == "sirvio":
        articulo.aciertos = (articulo.aciertos or 0) + 1
    elif resultado == "no_sirvio":
        articulo.fallos = (articulo.fallos or 0) + 1
    ta.resultado = resultado
    ta.automatico = False
    ta.por_id = usuario.id if usuario else None
    articulo.ultima_vez = ahora()


def vincular_automatico(db: Session, ticket: Ticket) -> ArticuloConocimiento | None:
    """Enlaza el artículo más parecido a un ticket nuevo (sirve para detectar errores recurrentes). Una sola vez."""
    marcas = dict(ticket.ia or {})
    if marcas.get("kb"):
        return None
    marcas["kb"] = True
    ticket.ia = marcas
    filas = parecidos(db, ticket, limite=1)
    if not filas or filas[0][1] < UMBRAL_AUTOMATICO:
        return None
    a = filas[0][0]
    ya = db.execute(select(TicketArticulo.id).where(TicketArticulo.ticket_id == ticket.id, TicketArticulo.articulo_id == a.id)).first()
    if not ya:
        db.add(TicketArticulo(tenant_id=ticket.tenant_id, ticket_id=ticket.id, articulo_id=a.id, automatico=True))
        a.usos = (a.usos or 0) + 1
        a.ultima_vez = ahora()
    return a


def recurrentes(db: Session, tenant_id, dias: int = RECURRENTE_DIAS, minimo: int = RECURRENTE_MINIMO) -> list[dict]:
    """Artículos con varios tickets en los últimos días: el mismo error repitiéndose (posible incidencia general)."""
    desde = ahora() - timedelta(days=dias)
    filas = db.execute(select(TicketArticulo.articulo_id, func.count(func.distinct(Ticket.id)), func.count(func.distinct(Ticket.empresa_id)),
                              func.max(Ticket.creado))
                       .join(Ticket, Ticket.id == TicketArticulo.ticket_id)
                       .where(TicketArticulo.tenant_id == tenant_id, Ticket.creado >= desde)
                       .group_by(TicketArticulo.articulo_id)
                       .having(func.count(func.distinct(Ticket.id)) >= minimo)
                       .order_by(func.count(func.distinct(Ticket.id)).desc())).all()
    if not filas:
        return []
    articulos = {a.id: a for a in db.execute(select(ArticuloConocimiento).where(ArticuloConocimiento.id.in_([f[0] for f in filas]))).scalars()}
    salida = []
    for aid, n, empresas, ultimo in filas:
        a = articulos.get(aid)
        if a is None:
            continue
        tickets = db.execute(select(Ticket.numero, Ticket.asunto, Ticket.empresa_id).join(TicketArticulo, TicketArticulo.ticket_id == Ticket.id)
                             .where(TicketArticulo.articulo_id == aid, Ticket.creado >= desde).order_by(Ticket.creado.desc()).limit(10)).all()
        nombres = {e.id: e.nombre for e in db.execute(select(Empresa).where(Empresa.id.in_({t[2] for t in tickets if t[2]}))).scalars()}
        salida.append({"articulo": a, "tickets": n, "empresas": empresas, "ultimo": ultimo,
                       "lista": [(t[0], t[1], nombres.get(t[2], "")) for t in tickets]})
    return salida


def avisar_recurrentes(db: Session, tenant: Tenant) -> int:
    """Una vez por semana y artículo: aviso a coordinación de un error que se repite en varias empresas cliente."""
    from app.servicios import avisos
    semana = ahora().strftime("%G-%V")
    estado = dict((tenant.ajustes or {}).get("recurrentes_avisados") or {})
    n = 0
    for r in recurrentes(db, tenant.id):
        clave = str(r["articulo"].id)
        if estado.get(clave) == semana or r["empresas"] < 2:
            continue
        estado[clave] = semana
        avisos.notificar_varios(db, tenant, avisos.coordinadores(db, tenant.id),
                                f"Error repetido: {r['articulo'].titulo}",
                                f"{r['tickets']} tickets de {r['empresas']} empresas en {RECURRENTE_DIAS} días. ¿Incidencia general?",
                                "/coordinacion#recurrentes")
        n += 1
    if n:
        tenant.ajustes = {**(tenant.ajustes or {}), "recurrentes_avisados": estado}
    return n


def borrador_desde_ticket(db: Session, ticket: Ticket, usuario: Usuario | None) -> ArticuloConocimiento:
    """Artículo en borrador a partir de un ticket resuelto, sin IA: el técnico lo completa y lo publica."""
    from app.modelos import Contacto
    mensajes = db.execute(select(Mensaje).where(Mensaje.ticket_id == ticket.id, Mensaje.tipo != "sistema").order_by(Mensaje.creado)).scalars().all()
    contacto = db.get(Contacto, ticket.contacto_id) if ticket.contacto_id else None
    nombres = [contacto.nombre] if contacto else []
    nombres += [m.autor_nombre for m in mensajes if m.autor_nombre]
    del_cliente = next((m.cuerpo for m in mensajes if m.autor_contacto_id or not m.autor_usuario_id), "")
    del_equipo = [m.cuerpo for m in mensajes if m.autor_usuario_id]
    a = ArticuloConocimiento(
        tenant_id=ticket.tenant_id, titulo=anonimizar(ticket.asunto, nombres)[:200], sintomas=anonimizar(del_cliente, nombres)[:4000],
        causa="", solucion=anonimizar("\n\n".join(del_equipo[-3:]), nombres)[:6000], categoria="", etiquetas=ticket.etiquetas or "",
        ambito="", estado="borrador", publico=False, origen="ticket", ticket_origen_id=ticket.id,
        creado_por_id=usuario.id if usuario else None)
    db.add(a)
    db.flush()
    marcar_resultado(db, ticket, a, "sirvio", usuario)
    return a


def cargar_semilla(db: Session, tenant: Tenant, creado_por: Usuario | None = None) -> int:
    """Base de conocimiento inicial (errores habituales de IT). Idempotente: no repite títulos ya existentes."""
    from app.servicios.conocimiento_semilla import ARTICULOS
    existentes = set(db.execute(select(ArticuloConocimiento.titulo).where(ArticuloConocimiento.tenant_id == tenant.id)).scalars())
    n = 0
    for d in ARTICULOS:
        if d["titulo"] in existentes:
            continue
        db.add(ArticuloConocimiento(id=uuid.uuid4(), tenant_id=tenant.id, estado="publicado", origen="semilla",
                                    creado_por_id=creado_por.id if creado_por else None, publico=d.get("publico", False),
                                    titulo=d["titulo"], sintomas=d["sintomas"], causa=d["causa"], solucion=d["solucion"],
                                    solucion_mostrar=parte_mostrar(d["solucion"]) if d.get("publico") else "",
                                    categoria=d["categoria"], etiquetas=d.get("etiquetas", ""), ambito=d.get("ambito", "")))
        n += 1
    db.flush()
    return n
