"""0.15.5: Mi agenda por semana o por mes (la última vista se recuerda) y búsqueda en todas mis citas."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import Cita, Tenant, Ticket, Usuario
from tests.test_cierre import _base
from tests.test_it import _entrar
from tests.test_pantallas import _ok


def _cita(tid, usuario_id, titulo, inicio, **extra):
    with nueva_sesion(tid) as db:
        db.add(Cita(tenant_id=tid, usuario_id=usuario_id, titulo=titulo, inicio=inicio, fin=inicio + timedelta(hours=1), **extra))
        db.commit()


def test_agenda_mensual_recordada_y_busqueda(web, fabrica):
    t, tec, coord, n = _base(fabrica)
    with nueva_sesion(t.id) as db:
        ticket_id = db.execute(select(Ticket.id).where(Ticket.numero == n)).scalar_one()
    ahora = (datetime.now(timezone.utc) + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0)  # siempre «próximas»
    for i in range(4):  # cuatro el mismo día: en el mes salen tres y «+1 más»
        _cita(t.id, tec.id, f"Revisión NAS {i}", ahora + timedelta(minutes=10 * i), lugar="Oficina Las Palmas")
    _cita(t.id, tec.id, "Cambio de impresora", ahora - timedelta(days=40), ticket_id=ticket_id)
    _cita(t.id, coord.id, "Reunión NAS de coordinación", ahora)  # de otra persona: nunca sale

    c = _entrar(web, tec, fabrica)
    semana = _ok(c, "/agenda").text
    assert "Semana del" in semana and "agenda-mes" not in semana
    mes = _ok(c, f"/agenda?vista=mes&dia={ahora.date().isoformat()}").text
    assert "agenda-mes" in mes and "+1 más" in mes and "Revisión NAS 0" in mes and "Reunión NAS" not in mes
    assert mes.count('class="num-dia"') % 7 == 0  # semanas completas de lunes a domingo
    # La última vista elegida se recuerda (en la base de datos, no en la sesión)
    assert "agenda-mes" in _ok(c, "/agenda").text
    with nueva_sesion(t.id) as db:
        assert db.get(Usuario, tec.id).preferencias.get("vista_agenda") == "mes"
    assert "agenda-mes" in _ok(_entrar(web, tec, fabrica), "/agenda").text
    assert "agenda-mes" not in _ok(c, "/agenda?vista=semana").text
    assert "agenda-mes" not in _ok(c, "/agenda").text

    # Búsqueda en todas mis citas: por título o lugar, y por nº de ticket (también pasadas); nunca las de otros
    r = _ok(c, "/agenda?q=nas").text
    assert "Revisión NAS 3" in r and "Próximas" in r and "Reunión NAS" not in r
    assert "Revisión NAS 0" in _ok(c, "/agenda?q=Las+Palmas").text
    r = _ok(c, f"/agenda?q=%23{n}").text
    assert "Cambio de impresora" in r and "Anteriores" in r and "Revisión NAS" not in r
    assert "Ninguna cita contiene" in _ok(c, "/agenda?q=zzz%25_").text
    # Mes y fecha fuera de rango: no rompen
    _ok(c, "/agenda?vista=mes&dia=2026-12-31")
    _ok(c, "/agenda?vista=mes&dia=no-es-fecha")
    _ok(c, "/agenda?vista=otra")


def test_fecha_prevista_de_asistencia_en_formato_de_input_date(web, fabrica):
    """El filtro «fecha_iso» (AAAA-MM-DD para <input type=date>) ya no lo pisa el de fecha y hora de texto ISO."""
    from app.web import plantillas
    env = plantillas.env
    assert env.filters["fecha_iso"](datetime(2026, 10, 18, 9, 30, tzinfo=timezone.utc)) == "2026-10-18"
    assert env.filters["fecha_hora_iso"]("2026-10-18T09:30:00+00:00").startswith("18/10/2026")
