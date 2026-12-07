from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from app.servicios.sla import Calendario

MAD = ZoneInfo("Europe/Madrid")


def _cal(**kw):
    return Calendario({"dias": [0, 1, 2, 3, 4], "inicio": "08:00", "fin": "18:00"}, False, kw.get("festivos", ""), "Europe/Madrid")


def test_dentro_del_horario():
    inicio = datetime(2026, 10, 14, 10, 0, tzinfo=MAD)  # miércoles
    assert _cal().sumar(inicio, 60).astimezone(MAD) == datetime(2026, 10, 14, 11, 0, tzinfo=MAD)


def test_pasa_al_dia_siguiente():
    inicio = datetime(2026, 10, 14, 17, 30, tzinfo=MAD)
    assert _cal().sumar(inicio, 60).astimezone(MAD) == datetime(2026, 10, 15, 8, 30, tzinfo=MAD)


def test_salta_fin_de_semana_y_festivo():
    inicio = datetime(2026, 10, 9, 17, 0, tzinfo=MAD)  # viernes; 12/10 lunes festivo
    fin = _cal(festivos="12/10/2026").sumar(inicio, 120)
    assert fin.astimezone(MAD) == datetime(2026, 10, 13, 9, 0, tzinfo=MAD)


def test_fuera_de_horario_empieza_al_abrir():
    inicio = datetime(2026, 10, 14, 22, 0, tzinfo=MAD)
    assert _cal().sumar(inicio, 30).astimezone(MAD) == datetime(2026, 10, 15, 8, 30, tzinfo=MAD)


def test_entre_cuenta_solo_laborable():
    a = datetime(2026, 10, 9, 17, 0, tzinfo=MAD)
    b = datetime(2026, 10, 13, 9, 0, tzinfo=MAD)
    assert _cal(festivos="12/10/2026").entre(a, b) == 120


def test_veinticuatro_siete():
    c = Calendario(None, True, "", "Europe/Madrid")
    inicio = datetime(2026, 10, 10, 23, 0, tzinfo=timezone.utc)
    assert (c.sumar(inicio, 90) - inicio).total_seconds() == 5400
