"""Importación de equipos desde Intune con Microsoft Graph simulado: páginas, sin duplicar, contacto por correo."""

from sqlalchemy import select

from app.bd import nueva_sesion
from app.modelos import Contacto, Empresa, Equipo
from app.servicios import graph, intune
from tests.test_cierre import _base
from tests.test_it import _entrar
from tests.test_pantallas import _ok

PAGINA1 = {"value": [
    {"id": "dev-1", "deviceName": "PC-RECEPCION", "manufacturer": "Dell", "model": "Latitude 5440", "serialNumber": "5CG111",
     "operatingSystem": "Windows", "osVersion": "10.0.22631", "userPrincipalName": "ana@cli.es", "complianceState": "compliant",
     "isEncrypted": True, "managedDeviceOwnerType": "company", "lastSyncDateTime": "2026-10-17T08:00:00Z"}],
    "@odata.nextLink": "https://graph.microsoft.com/v1.0/deviceManagement/managedDevices?$skiptoken=abc"}
PAGINA2 = {"value": [
    {"id": "dev-2", "deviceName": "iPhone de Ana", "manufacturer": "Apple", "model": "iPhone 15", "serialNumber": "SER-EXISTE",
     "operatingSystem": "iOS", "osVersion": "18.0", "emailAddress": "ana@cli.es", "complianceState": "noncompliant",
     "isEncrypted": True, "managedDeviceOwnerType": "company", "lastSyncDateTime": "2026-10-16T08:00:00Z"}]}


class _Resp:
    def __init__(self, datos, codigo=200):
        self._d, self.status_code = datos, codigo

    def json(self):
        return self._d


def test_importar_de_intune(web, fabrica, monkeypatch):
    t, tec, coord, _n = _base(fabrica)
    with nueva_sesion(t.id) as db:
        emp = db.execute(select(Empresa)).scalar_one()
        db.add(Equipo(tenant_id=t.id, empresa_id=emp.id, tipo="movil", marca="", numero_serie="ser-existe", estado="en_uso", notas="Mi nota"))
        db.commit()
        eid = emp.id
    pedidas = []
    monkeypatch.setattr(graph, "token", lambda cfg: "token-simulado")
    monkeypatch.setattr(intune.httpx, "get", lambda url, **kw: (pedidas.append((url, kw["headers"]["Authorization"])),
                                                                _Resp(PAGINA2 if "skiptoken" in url else PAGINA1))[1])
    g = _entrar(web, coord, fabrica)
    assert "DeviceManagementManagedDevices.Read.All" in _ok(g, f"/empresas/{eid}").text
    r = g.post(f"/empresas/{eid}/intune", data={"csrf": g.csrf, "accion": "importar"}, follow_redirects=True)
    assert "Configura antes la conexión" in r.text
    g.post(f"/empresas/{eid}/intune", data={"csrf": g.csrf, "accion": "guardar", "inquilino": "inq-1", "aplicacion": "app-1", "secreto": "s3cr3t"})
    with nueva_sesion(t.id) as db:
        cif = db.get(Empresa, eid).intune_cifrado
    assert cif and "s3cr3t" not in cif
    r = g.post(f"/empresas/{eid}/intune", data={"csrf": g.csrf, "accion": "importar"}, follow_redirects=True)
    assert "2 dispositivos, 1 nuevos y 1 actualizados" in r.text
    assert pedidas[0] == (intune.URL, "Bearer token-simulado") and "skiptoken" in pedidas[1][0]
    with nueva_sesion(t.id) as db:
        ana = db.execute(select(Contacto).where(Contacto.email == "ana@cli.es")).scalar_one()
        equipos = {e.intune_id: e for e in db.execute(select(Equipo)).scalars()}
        assert len(equipos) == 2
        pc, movil = equipos["dev-1"], equipos["dev-2"]
        assert (pc.tipo, pc.marca, pc.modelo, pc.nombre, pc.contacto_id) == ("portatil", "Dell", "Latitude 5440", "PC-RECEPCION", ana.id)
        assert movil.notas == "Mi nota" and movil.marca == "Apple" and movil.intune["cumplimiento"] == "noncompliant"
        pc_id = pc.id
    # Repetir no duplica
    g.post(f"/empresas/{eid}/intune", data={"csrf": g.csrf, "accion": "importar"})
    with nueva_sesion(t.id) as db:
        assert len(db.execute(select(Equipo)).scalars().all()) == 2
    assert "No cumple" in _ok(g, f"/equipos/{equipos['dev-2'].id}").text and "Cumple" in _ok(g, f"/equipos/{pc_id}").text
    # Sin permiso en el Intune del cliente: mensaje claro
    monkeypatch.setattr(intune.httpx, "get", lambda url, **kw: _Resp({}, 403))
    r = g.post(f"/empresas/{eid}/intune", data={"csrf": g.csrf, "accion": "importar"}, follow_redirects=True)
    assert "DeviceManagementManagedDevices.Read.All" in r.text
