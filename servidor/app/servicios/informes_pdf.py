"""Maqueta común de los informes en PDF para clientes (mensual, proyecto y ticket): cabecera con el logotipo y el color
de la empresa de soporte, cifras destacadas, tablas con filas alternas y pie con «Página X de Y» en todas las páginas."""

from __future__ import annotations

import io
import re
from datetime import datetime, timezone
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import BaseDocTemplate, Frame, KeepTogether, PageTemplate, Paragraph, Spacer, Table, TableStyle

from app.modelos import Tenant

ANCHO, ALTO = A4
MARGEN = 18 * mm
UTIL = ANCHO - 2 * MARGEN
GRIS = colors.HexColor("#5b6475")
BORDE = colors.HexColor("#dde3ea")
ZEBRA = colors.HexColor("#f5f7fa")
TEXTO = colors.HexColor("#1a1a2e")
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def color_de(tenant: Tenant) -> colors.Color:
    return colors.HexColor(tenant.color if _HEX.match(tenant.color or "") else "#1a3a5c")


def _suave(c: colors.Color, f: float = 0.9) -> colors.Color:
    return colors.Color(c.red + (1 - c.red) * f, c.green + (1 - c.green) * f, c.blue + (1 - c.blue) * f)


def estilos(tenant: Tenant) -> dict:
    c = color_de(tenant)
    return {
        "normal": ParagraphStyle("normal", fontName="Helvetica", fontSize=9.5, leading=13.5, textColor=TEXTO),
        "peq": ParagraphStyle("peq", fontName="Helvetica", fontSize=8.5, leading=11.5, textColor=GRIS),
        "celda": ParagraphStyle("celda", fontName="Helvetica", fontSize=8.5, leading=11, textColor=TEXTO),
        "seccion": ParagraphStyle("seccion", fontName="Helvetica-Bold", fontSize=12, leading=15, textColor=c, spaceBefore=10, spaceAfter=2),
        "sub": ParagraphStyle("sub", fontName="Helvetica-Bold", fontSize=10, leading=13, textColor=TEXTO, spaceBefore=6, spaceAfter=2),
        "kpi": ParagraphStyle("kpi", fontName="Helvetica-Bold", fontSize=16, leading=19, textColor=c, alignment=TA_CENTER),
        "kpi_et": ParagraphStyle("kpi_et", fontName="Helvetica", fontSize=7.8, leading=10, textColor=GRIS, alignment=TA_CENTER),
        "der": ParagraphStyle("der", fontName="Helvetica", fontSize=8.5, leading=11, textColor=TEXTO, alignment=TA_RIGHT),
    }


def p(texto, estilo) -> Paragraph:
    return Paragraph(escape(str(texto if texto is not None else "")).replace("\n", "<br/>"), estilo)


def hm(minutos: int) -> str:
    m = max(0, int(minutos or 0))
    return f"{m // 60} h {m % 60:02d} min" if m >= 60 else f"{m} min"


def seccion(texto: str, est: dict) -> list:
    linea = Table([[""]], colWidths=[UTIL], rowHeights=[1])
    linea.setStyle(TableStyle([("LINEABOVE", (0, 0), (-1, -1), 0.6, BORDE)]))
    return [p(texto, est["seccion"]), linea, Spacer(1, 3 * mm)]


def ficha(pares: list[tuple[str, str]], est: dict, columnas: int = 2, ancho_et: float = 28 * mm) -> Table:
    """Datos clave en una rejilla etiqueta/valor (2 parejas por fila)."""
    filas, fila = [], []
    for etiqueta, valor in pares:
        fila += [p(etiqueta, est["peq"]), p(valor or "—", est["celda"])]
        if len(fila) == 2 * columnas:
            filas.append(fila)
            fila = []
    if fila:
        filas.append(fila + [""] * (2 * columnas - len(fila)))
    t = Table(filas, colWidths=[ancho_et, UTIL / columnas - ancho_et] * columnas)
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOTTOMPADDING", (0, 0), (-1, -1), 4), ("TOPPADDING", (0, 0), (-1, -1), 4),
                           ("LINEBELOW", (0, 0), (-1, -1), 0.25, BORDE)]))
    return t


def cifras(datos: list[tuple[str, str]], tenant: Tenant, est: dict) -> Table:
    """Fila de cifras destacadas (valor grande y etiqueta)."""
    n = max(1, len(datos))
    t = Table([[p(v, est["kpi"]) for v, _ in datos], [p(e, est["kpi_et"]) for _, e in datos]], colWidths=[UTIL / n] * n)
    fondo = _suave(color_de(tenant), 0.93)
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), fondo), ("TOPPADDING", (0, 0), (-1, 0), 8), ("BOTTOMPADDING", (0, -1), (-1, -1), 8),
                           ("LINEAFTER", (0, 0), (-2, -1), 1.5, colors.white), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    return t


def tabla(cabecera: list[str], filas: list[list], anchos: list[float], tenant: Tenant, est: dict, derecha: tuple = ()) -> Table:
    """Tabla con cabecera de color, filas alternas y columnas numéricas a la derecha. Se repite la cabecera al saltar
    de página."""
    cab = [p(c, ParagraphStyle("cab", parent=est["celda"], fontName="Helvetica-Bold", textColor=colors.white,
                                alignment=TA_RIGHT if i in derecha else 0)) for i, c in enumerate(cabecera)]
    cuerpo = [[x if not isinstance(x, (str, int, float)) else p(x, est["der"] if i in derecha else est["celda"]) for i, x in enumerate(f)]
              for f in filas]
    t = Table([cab] + cuerpo, colWidths=anchos, repeatRows=1)
    estilo = [("BACKGROUND", (0, 0), (-1, 0), color_de(tenant)), ("VALIGN", (0, 0), (-1, -1), "TOP"),
              ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
              ("LINEBELOW", (0, 1), (-1, -1), 0.25, BORDE)]
    estilo += [("BACKGROUND", (0, i), (-1, i), ZEBRA) for i in range(2, len(cuerpo) + 1, 2)]
    t.setStyle(TableStyle(estilo))
    return t


def firmas(cajas: list[tuple], est: dict) -> Table:
    """Recuadros de firma en columnas: (título, ruta de la imagen de la firma o None, nombre, fecha[, texto]). Sin imagen
    va el texto (p. ej. «Registrado con su usuario…») o, sin texto, queda el hueco para firmar a mano en el papel."""
    from reportlab.platypus import Image as RLImage
    n = max(1, len(cajas))
    ancho = UTIL / n
    fila_t, fila_f, fila_n = [], [], []
    for titulo, imagen, nombre, fecha, *resto in cajas:
        fila_t.append(p(titulo, est["peq"]))
        dibujo = p(resto[0], est["peq"]) if resto and resto[0] and not imagen else ""
        if imagen:
            try:
                dibujo = RLImage(imagen, width=ancho - 12 * mm, height=24 * mm, kind="proportional")
            except Exception:  # noqa: BLE001 - firma ilegible: queda el hueco
                dibujo = ""
        fila_f.append(dibujo)
        fila_n.append(p(f"{nombre}" + (f" · {fecha}" if fecha else ""), est["celda"]))
    t = Table([fila_t, fila_f, fila_n], colWidths=[ancho] * n, rowHeights=[None, 28 * mm, None])
    t.setStyle(TableStyle([("BOX", (i, 0), (i, -1), 0.6, BORDE) for i in range(n)] +
                          [("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("ALIGN", (0, 1), (-1, 1), "CENTER"),
                           ("LINEABOVE", (0, 2), (-1, 2), 0.25, BORDE), ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                           ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8)]))
    return t


def nota_legal(texto: str, est: dict) -> list:
    """Texto legal o de verificación al final del documento, en gris pequeño."""
    return [Spacer(1, 4 * mm), p(texto, est["peq"])]


def vacio(texto: str, est: dict) -> Paragraph:
    return p(texto, est["peq"])


def juntos(*elementos) -> KeepTogether:
    return KeepTogether(list(elementos))


def _logo(tenant: Tenant):
    if not tenant.logo_ruta:
        return None
    try:
        from app.servicios import adjuntos as adj
        ruta = adj.ruta_absoluta(tenant.logo_ruta)
        return str(ruta) if ruta.exists() else None
    except Exception:  # noqa: BLE001 - sin logotipo se pinta solo el nombre
        return None


def documento(tenant: Tenant, titulo: str, subtitulo: str, referencia: str, historia: list, destinatario: str = "") -> bytes:
    """Monta el PDF: cabecera grande en la primera página, pequeña en las demás, y pie con la paginación."""
    from zoneinfo import ZoneInfo
    color = color_de(tenant)
    logo = _logo(tenant)
    generado = datetime.now(timezone.utc).astimezone(ZoneInfo(tenant.zona_horaria or "Europe/Madrid")).strftime("%d/%m/%Y %H:%M")

    def cabecera(c: rl_canvas.Canvas, primera: bool) -> None:
        alto = 34 * mm if primera else 13 * mm
        c.setFillColor(color)
        c.rect(0, ALTO - alto, ANCHO, alto, stroke=0, fill=1)
        x = MARGEN
        if logo and primera:
            try:
                c.drawImage(logo, MARGEN, ALTO - alto + 7 * mm, width=20 * mm, height=20 * mm, preserveAspectRatio=True, mask="auto")
                x = MARGEN + 25 * mm
            except Exception:  # noqa: BLE001
                pass
        c.setFillColor(colors.white)
        if primera:
            c.setFont("Helvetica", 9.5)
            c.drawString(x, ALTO - 12 * mm, tenant.nombre[:80])
            c.setFont("Helvetica-Bold", 18)
            c.drawString(x, ALTO - 21 * mm, titulo[:70])
            c.setFont("Helvetica", 10)
            c.drawString(x, ALTO - 27.5 * mm, subtitulo[:110])
            c.setFont("Helvetica", 8.5)
            c.drawRightString(ANCHO - MARGEN, ALTO - 12 * mm, referencia)
        else:
            c.setFont("Helvetica-Bold", 9.5)
            c.drawString(MARGEN, ALTO - 8.2 * mm, f"{tenant.nombre[:50]} · {titulo[:60]}")
            c.setFont("Helvetica", 8.5)
            c.drawRightString(ANCHO - MARGEN, ALTO - 8.2 * mm, referencia)

    class Lienzo(rl_canvas.Canvas):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self._paginas: list = []

        def showPage(self):  # noqa: N802 - nombre de reportlab
            self._paginas.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total = len(self._paginas)
            for i, estado in enumerate(self._paginas, start=1):
                self.__dict__.update(estado)
                cabecera(self, i == 1)
                self.setStrokeColor(BORDE)
                self.setLineWidth(0.5)
                self.line(MARGEN, 13 * mm, ANCHO - MARGEN, 13 * mm)
                self.setFillColor(GRIS)
                self.setFont("Helvetica", 7.5)
                self.drawString(MARGEN, 9 * mm, f"{tenant.nombre[:60]} · {referencia}" + (f" · Para {destinatario[:60]}" if destinatario else ""))
                self.drawCentredString(ANCHO / 2, 5.5 * mm, f"Generado el {generado} con MASupport · Documento confidencial")
                self.drawRightString(ANCHO - MARGEN, 9 * mm, f"Página {i} de {total}")
                super().showPage()
            super().save()

    buf = io.BytesIO()
    doc = BaseDocTemplate(buf, pagesize=A4, leftMargin=MARGEN, rightMargin=MARGEN, topMargin=20 * mm, bottomMargin=20 * mm,
                          title=f"{titulo} · {subtitulo}", author=tenant.nombre, creator="MASupport · Masoft.es")
    sin_relleno = {"leftPadding": 0, "rightPadding": 0, "topPadding": 0, "bottomPadding": 0}
    # La primera página deja sitio a la cabecera grande; las demás, a la pequeña.
    marco1 = Frame(MARGEN, 20 * mm, UTIL, ALTO - 42 * mm - 20 * mm, id="primera", **sin_relleno)
    marco2 = Frame(MARGEN, 20 * mm, UTIL, ALTO - 20 * mm - 20 * mm, id="resto", **sin_relleno)
    doc.addPageTemplates([PageTemplate(id="primera", frames=[marco1], autoNextPageTemplate="resto"),
                          PageTemplate(id="resto", frames=[marco2])])
    doc.build(historia, canvasmaker=Lienzo)
    return buf.getvalue()
