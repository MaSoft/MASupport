"""Prueba el correo de la plataforma (SMTP_* del .env): python -m scripts.probar_correo destinatario@dominio.es

Lo usa despliegue/correo_plataforma.sh (CORREO_PLATAFORMA.bat) después de guardar los datos. Es el correo con el que salen
las invitaciones y avisos de las empresas que aún no tienen buzón propio (por ejemplo, una empresa recién creada).
Sale con código 0 si el servidor de correo lo ha aceptado y 1 si no, explicando por qué.
"""

from __future__ import annotations

import re
import smtplib
import socket
import sys
from email.message import EmailMessage
from email.utils import formataddr

from app.config import ajustes
from app.servicios.correo_saliente import _smtp


def main() -> int:
    para = (sys.argv[1] if len(sys.argv) > 1 else "").strip()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,24}", para):
        print("Uso: python -m scripts.probar_correo destinatario@dominio.es")
        return 1
    a = ajustes()
    if not a.smtp_host or not a.smtp_remitente:
        print("El servidor no tiene el correo de la plataforma configurado (SMTP_HOST y SMTP_REMITENTE en .env).")
        return 1
    msg = EmailMessage()
    msg["From"] = formataddr(("MASupport", a.smtp_remitente))
    msg["To"] = para
    msg["Subject"] = "MASupport: prueba del correo de la plataforma"
    msg["Auto-Submitted"] = "auto-generated"
    msg.set_content(f"Correo de prueba de MASupport ({a.plataforma_host}).\n\n"
                    "Si lo estás leyendo, las invitaciones de las empresas nuevas ya llegan por correo.")
    try:
        _smtp(a.smtp_host, a.smtp_puerto, a.smtp_usuario, a.smtp_clave, a.smtp_seguridad, msg)
    except smtplib.SMTPAuthenticationError:
        print("El servidor de correo no acepta el usuario o la contraseña.")
        return 1
    except smtplib.SMTPRecipientsRefused:
        print(f"El servidor de correo no acepta enviar a {para}.")
        return 1
    except smtplib.SMTPSenderRefused:
        print(f"El servidor de correo no deja enviar como {a.smtp_remitente} (el remitente suele tener que ser el mismo buzón del usuario).")
        return 1
    except (socket.timeout, TimeoutError):
        print(f"{a.smtp_host}:{a.smtp_puerto} no responde (¿puerto o seguridad equivocados?).")
        return 1
    except (OSError, smtplib.SMTPException) as e:
        print(f"No se ha podido enviar: {type(e).__name__}: {e}")
        return 1
    print(f"Correo de prueba enviado a {para}. Mira su bandeja de entrada (y la de spam).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
