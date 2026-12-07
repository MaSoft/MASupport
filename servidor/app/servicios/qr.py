"""Códigos QR como imagen en la propia página (data: URI; no salen a ningún servicio externo)."""

from __future__ import annotations

import base64
import io

import qrcode


def data_uri(texto: str, tamano: int = 6) -> str:
    img = qrcode.make(texto, box_size=tamano, border=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
