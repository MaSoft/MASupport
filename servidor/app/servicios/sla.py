"""Plazos de respuesta y resolución en tiempo laborable (horario, días y festivos de la política)."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

OBJETIVOS_POR_DEFECTO = {
    "urgente": {"respuesta": 30, "resolucion": 240},
    "alta": {"respuesta": 60, "resolucion": 480},
    "media": {"respuesta": 240, "resolucion": 1440},
    "baja": {"respuesta": 480, "resolucion": 2400},
}
HORARIO_POR_DEFECTO = {"dias": [0, 1, 2, 3, 4], "inicio": "08:00", "fin": "18:00"}


def _hora(texto: str, defecto: time) -> time:
    try:
        h, m = texto.split(":")
        return time(int(h), int(m))
    except (ValueError, AttributeError):
        return defecto


def festivos(texto: str) -> set[date]:
    salida = set()
    for linea in (texto or "").replace(",", "\n").splitlines():
        linea = linea.strip()
        if not linea:
            continue
        try:
            d, m, a = linea.split("/")
            salida.add(date(int(a), int(m), int(d)))
        except ValueError:
            continue
    return salida


class Calendario:
    def __init__(self, horario: dict | None, veinticuatro_siete: bool, festivos_texto: str, zona: str):
        h = horario or HORARIO_POR_DEFECTO
        self.dias = set(h.get("dias", HORARIO_POR_DEFECTO["dias"]))
        self.inicio = _hora(h.get("inicio", "08:00"), time(8))
        self.fin = _hora(h.get("fin", "18:00"), time(18))
        if self.fin <= self.inicio:
            self.fin = time(23, 59)
        self.continuo = veinticuatro_siete
        self.festivos = festivos(festivos_texto)
        self.zona = ZoneInfo(zona)

    @classmethod
    def de_politica(cls, politica, zona: str) -> "Calendario":
        if politica is None:
            return cls(None, False, "", zona)
        return cls(politica.horario, politica.veinticuatro_siete, politica.festivos, zona)

    def _laborable(self, d: date) -> bool:
        return d.weekday() in self.dias and d not in self.festivos

    def _tramo(self, d: date) -> tuple[datetime, datetime]:
        return (datetime.combine(d, self.inicio, self.zona), datetime.combine(d, self.fin, self.zona))

    def sumar(self, desde: datetime, minutos: int) -> datetime:
        """Momento en que se cumplen ``minutos`` laborables desde ``desde``."""
        if self.continuo or not self.dias:
            return desde + timedelta(minutes=minutos)
        restante = timedelta(minutes=max(0, minutos))
        actual = desde.astimezone(self.zona)
        for _ in range(3660):  # tope de seguridad (10 años de días)
            d = actual.date()
            if self._laborable(d):
                ini, fin = self._tramo(d)
                if actual < ini:
                    actual = ini
                if actual < fin:
                    disponible = fin - actual
                    if restante <= disponible:
                        return (actual + restante).astimezone(timezone.utc)
                    restante -= disponible
            actual = datetime.combine(d + timedelta(days=1), time(0), self.zona)
        return (desde + timedelta(minutes=minutos)).astimezone(timezone.utc)

    def entre(self, a: datetime, b: datetime) -> int:
        """Minutos laborables entre ``a`` y ``b``."""
        if b <= a:
            return 0
        if self.continuo or not self.dias:
            return int((b - a).total_seconds() // 60)
        total = timedelta()
        actual = a.astimezone(self.zona)
        fin_total = b.astimezone(self.zona)
        for _ in range(3660):
            d = actual.date()
            if d > fin_total.date():
                break
            if self._laborable(d):
                ini, fin = self._tramo(d)
                tramo_ini, tramo_fin = max(actual, ini), min(fin, fin_total)
                if tramo_fin > tramo_ini:
                    total += tramo_fin - tramo_ini
            actual = datetime.combine(d + timedelta(days=1), time(0), self.zona)
        return int(total.total_seconds() // 60)


def objetivo(politica, prioridad: str, clave: str) -> int:
    objetivos = (politica.objetivos if politica is not None else None) or OBJETIVOS_POR_DEFECTO
    valor = (objetivos.get(prioridad) or OBJETIVOS_POR_DEFECTO.get(prioridad, OBJETIVOS_POR_DEFECTO["media"])).get(clave)
    return int(valor or OBJETIVOS_POR_DEFECTO["media"][clave])
