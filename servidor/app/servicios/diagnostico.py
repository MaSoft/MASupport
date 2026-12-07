"""Diagnóstico del equipo del cliente desde el portal.

El cliente que no sabe el nombre de su equipo descarga un .bat (sin instalar nada ni compilar): muestra qué datos
técnicos recoge, pide confirmación y los envía al servidor con un código de un solo uso válido 2 horas. El código
PowerShell va en texto legible dentro del propio .bat, para que cualquiera pueda revisarlo antes de ejecutarlo."""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modelos import DiagnosticoEquipo, Equipo, Tenant, Ticket, Usuario

VALIDEZ = timedelta(hours=2)
MAX_BYTES = 64 * 1024

# Solo se guardan estas claves (lo demás que llegue se descarta).
CAMPOS = ("equipo", "usuario", "dominio", "sistema", "version", "compilacion", "fabricante", "modelo", "numero_serie",
          "procesador", "nucleos", "carga_cpu", "memoria_gb", "memoria_libre_gb", "encendido_horas",
          # 0.27.0: con el Inicio rápido de Windows, «Apagar» no reinicia el sistema ni la mayoría de controladores; se envía
          # si está activo, la fecha del último arranque completo y la del último encendido (y de qué tipo fue).
          "inicio_rapido", "arranque_completo", "ultimo_encendido", "ultimo_encendido_tipo")
TIPOS_ARRANQUE = {"0": "arranque completo", "1": "inicio rápido (no reinicia el sistema)", "2": "vuelta de la hibernación"}


def duracion(horas) -> str:
    """12.3 → «12 h»; 292.5 → «12 d 4 h» (lo que lleva encendido el equipo)."""
    try:
        total = int(round(float(horas)))
    except (TypeError, ValueError):
        return "—"
    d, h = divmod(max(0, total), 24)
    return f"{d} d {h} h" if d else f"{h} h"
LISTAS = {"discos": ("unidad", "total_gb", "libre_gb"), "red": ("adaptador", "ip", "puerta", "dns", "mac"),
          "errores_recientes": ("fecha", "origen", "id", "texto")}


def ahora() -> datetime:
    return datetime.now(timezone.utc)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def nuevo(db: Session, tenant: Tenant, usuario: Usuario) -> DiagnosticoEquipo:
    d = DiagnosticoEquipo(tenant_id=tenant.id, usuario_id=usuario.id, token_hash=_hash(secrets.token_urlsafe(32)), caduca=ahora() + VALIDEZ)
    db.add(d)
    db.flush()
    return d


def renovar_token(d: DiagnosticoEquipo) -> str:
    """Código nuevo para cada descarga (el anterior deja de valer)."""
    token = secrets.token_urlsafe(32)
    d.token_hash, d.caduca = _hash(token), ahora() + VALIDEZ
    return token


def por_token(db: Session, tenant_id, token: str) -> DiagnosticoEquipo | None:
    if not token or len(token) > 100:
        return None
    d = db.execute(select(DiagnosticoEquipo).where(DiagnosticoEquipo.tenant_id == tenant_id,
                                                   DiagnosticoEquipo.token_hash == _hash(token))).scalar_one_or_none()
    if d is None or d.recibido_en is not None or d.caduca < ahora():
        return None
    return d


def _valor(v, largo: int = 300):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return v
    return str(v).strip()[:largo]


def limpiar(datos) -> dict:
    if not isinstance(datos, dict):
        raise ValueError("Formato no válido")
    limpio = {k: _valor(datos.get(k)) for k in CAMPOS if _valor(datos.get(k)) not in (None, "")}
    for clave, campos in LISTAS.items():
        lista = datos.get(clave)
        if isinstance(lista, dict):
            lista = [lista]
        if isinstance(lista, list):
            limpio[clave] = [{c: _valor(x.get(c)) for c in campos if _valor(x.get(c)) not in (None, "")}
                             for x in lista[:20] if isinstance(x, dict)]
    av = datos.get("antivirus")
    if isinstance(av, str):
        av = [av]
    if isinstance(av, list):
        limpio["antivirus"] = [str(x)[:120] for x in av[:5] if x]
    if not limpio.get("equipo"):
        raise ValueError("Falta el nombre del equipo")
    return limpio


def recibir(d: DiagnosticoEquipo, datos) -> None:
    d.datos = limpiar(datos)
    d.recibido_en = ahora()


def texto(datos: dict) -> str:
    """Resumen legible para la nota interna del ticket."""
    g = datos.get
    lineas = ["Diagnóstico del equipo (enviado por el cliente desde el portal)",
              f"Equipo: {g('equipo', '—')}" + (f" · usuario {g('usuario')}" if g("usuario") else "") + (f" · dominio {g('dominio')}" if g("dominio") else ""),
              f"Sistema: {g('sistema', '—')} {g('version', '')}".rstrip(),
              f"Fabricante y modelo: {' '.join(str(x) for x in (g('fabricante'), g('modelo')) if x) or '—'}" + (f" · S/N {g('numero_serie')}" if g("numero_serie") else ""),
              f"Procesador: {g('procesador', '—')}" + (f" · {g('nucleos')} hilos" if g("nucleos") else "") + (f" · carga {g('carga_cpu')} %" if g("carga_cpu") is not None else ""),
              f"Memoria: {g('memoria_gb', '—')} GB" + (f" · libre {g('memoria_libre_gb')} GB" if g("memoria_libre_gb") is not None else "")]
    if g("encendido_horas") is not None:
        lineas.append(f"Sin reiniciar desde hace: {duracion(g('encendido_horas'))}"
                      + (f" (último arranque completo el {g('arranque_completo')})" if g("arranque_completo") else ""))
    if g("ultimo_encendido"):
        tipo = TIPOS_ARRANQUE.get(str(g("ultimo_encendido_tipo")), "")
        lineas.append(f"Último encendido: {g('ultimo_encendido')}" + (f" · {tipo}" if tipo else ""))
    if g("inicio_rapido") == "si":
        lineas.append("Inicio rápido de Windows: ACTIVADO · «Apagar» no reinicia el sistema ni la mayoría de controladores; "
                      "para un reinicio limpio hay que usar «Reiniciar»")
    elif g("inicio_rapido") == "no":
        lineas.append("Inicio rápido de Windows: desactivado")
    for x in g("discos") or []:
        lineas.append(f"Disco {x.get('unidad', '?')}: libre {x.get('libre_gb', '?')} de {x.get('total_gb', '?')} GB")
    for x in g("red") or []:
        lineas.append(f"Red {x.get('adaptador', '')}: IP {x.get('ip', '—')} · puerta {x.get('puerta', '—')} · DNS {x.get('dns', '—')}")
    if g("antivirus"):
        lineas.append("Antivirus: " + ", ".join(g("antivirus")))
    errores = g("errores_recientes") or []
    if errores:
        lineas.append("Errores recientes del sistema (3 días):")
        lineas += [f"  {x.get('fecha', '')} {x.get('origen', '')} ({x.get('id', '')}): {x.get('texto', '')}" for x in errores]
    return "\n".join(lineas)


def equipo_por_serie(db: Session, empresa_id, datos: dict) -> Equipo | None:
    serie = str(datos.get("numero_serie") or "").strip()
    if not empresa_id or len(serie) < 4 or serie.lower() in ("default string", "to be filled by o.e.m.", "system serial number"):
        return None
    return db.execute(select(Equipo).where(Equipo.empresa_id == empresa_id, Equipo.numero_serie.ilike(serie))).scalars().first()


def asociar(d: DiagnosticoEquipo, t: Ticket) -> None:
    d.ticket_id = t.id


_PS = r"""
$ErrorActionPreference = 'SilentlyContinue'
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}
$url = '__URL__'
Write-Host ''
Write-Host '  Diagnóstico del equipo para el soporte de __EMPRESA__' -ForegroundColor Cyan
Write-Host ''
Write-Host '  Se enviarán SOLO datos técnicos de este equipo: nombre, usuario de Windows, sistema, fabricante y modelo,'
Write-Host '  número de serie, procesador y carga, memoria, discos, red (IP, puerta de enlace, DNS), antivirus,'
Write-Host '  tiempo encendido y último arranque (y si el Inicio rápido está activo) y los últimos errores del sistema.'
Write-Host '  No se leen documentos, correos, contraseñas ni el historial del navegador.'
Write-Host ''
$r = Read-Host '  Escribe S y pulsa Intro para enviarlos (otra tecla para salir)'
if ($r -notmatch '^[sS]') { exit }
Write-Host '  Recogiendo datos...'
$os = Get-CimInstance Win32_OperatingSystem
$cs = Get-CimInstance Win32_ComputerSystem
$bios = Get-CimInstance Win32_BIOS
$cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
$discos = @(Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | ForEach-Object {
  @{ unidad = $_.DeviceID; total_gb = [math]::Round($_.Size / 1GB, 1); libre_gb = [math]::Round($_.FreeSpace / 1GB, 1) } })
$red = @(Get-CimInstance Win32_NetworkAdapterConfiguration -Filter 'IPEnabled=True' | ForEach-Object {
  @{ adaptador = "$($_.Description)"; ip = (@($_.IPAddress) | Where-Object { $_ -match '^\d+\.' }) -join ', ';
     puerta = (@($_.DefaultIPGateway) -join ', '); dns = (@($_.DNSServerSearchOrder) -join ', '); mac = "$($_.MACAddress)" } })
$av = @(Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct | ForEach-Object { "$($_.displayName)" })
$err = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; Level = 1, 2; StartTime = (Get-Date).AddDays(-3) } -MaxEvents 10 | ForEach-Object {
  @{ fecha = $_.TimeCreated.ToString('dd/MM/yyyy HH:mm'); origen = "$($_.ProviderName)"; id = $_.Id; texto = ("$($_.Message)" -split "`n")[0].Trim() } })
$encendido = $null; $completo = $null
if ($os.LastBootUpTime) { $encendido = [math]::Round(((Get-Date) - $os.LastBootUpTime).TotalHours, 1); $completo = $os.LastBootUpTime.ToString('dd/MM/yyyy HH:mm') }
# Inicio rápido: con él activo, «Apagar» no reinicia el sistema (el equipo puede llevar días sin reiniciarse de verdad).
$rapido = $null
try { $rapido = if ((Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power' -ErrorAction Stop).HiberbootEnabled -eq 1) { 'si' } else { 'no' } } catch {}
# Último encendido y su tipo (evento 27 de Kernel-Boot: 0 completo, 1 inicio rápido, 2 vuelta de la hibernación).
$ultimo = $null; $ultimo_tipo = $null
$ev = Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-Kernel-Boot'; Id = 27 } -MaxEvents 1
if ($ev) { $ultimo = $ev.TimeCreated.ToString('dd/MM/yyyy HH:mm'); $ultimo_tipo = "$([int]$ev.Properties[0].Value)" }
$d = [ordered]@{
  equipo = $env:COMPUTERNAME; usuario = $env:USERNAME; dominio = "$($cs.Domain)"; sistema = "$($os.Caption)"; version = "$($os.Version)";
  compilacion = "$($os.BuildNumber)"; fabricante = "$($cs.Manufacturer)"; modelo = "$($cs.Model)"; numero_serie = "$($bios.SerialNumber)".Trim();
  procesador = "$($cpu.Name)".Trim(); nucleos = $cpu.NumberOfLogicalProcessors; carga_cpu = $cpu.LoadPercentage;
  memoria_gb = [math]::Round($cs.TotalPhysicalMemory / 1GB, 1); memoria_libre_gb = [math]::Round($os.FreePhysicalMemory / 1MB, 1);
  encendido_horas = $encendido; arranque_completo = $completo; inicio_rapido = $rapido; ultimo_encendido = $ultimo;
  ultimo_encendido_tipo = $ultimo_tipo; discos = $discos; red = $red; antivirus = $av; errores_recientes = $err }
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch {}
try {
  $cuerpo = [Text.Encoding]::UTF8.GetBytes(($d | ConvertTo-Json -Depth 4))
  Invoke-RestMethod -Uri $url -Method Post -ContentType 'application/json; charset=utf-8' -Body $cuerpo -UseBasicParsing -ErrorAction Stop | Out-Null
  Write-Host ''
  Write-Host '  Enviado. Vuelve al navegador: los datos aparecen ya en tu solicitud.' -ForegroundColor Green
} catch {
  Write-Host ''
  Write-Host ('  No se pudo enviar: ' + $_.Exception.Message) -ForegroundColor Red
  Write-Host '  Si el código ha caducado, vuelve a descargar el archivo desde el portal.'
}
Write-Host ''
Read-Host '  Pulsa Intro para cerrar' | Out-Null
"""


def archivo_bat(url: str, empresa: str) -> bytes:
    """El .bat lanza PowerShell con el código que va a continuación de la marca, en el propio archivo."""
    limpio = lambda x: "".join(c for c in x if c not in "'\r\n`$\"")[:200]  # noqa: E731
    ps = _PS.replace("__URL__", limpio(url)).replace("__EMPRESA__", limpio(empresa))
    cabeza = ("@echo off\r\n"
              "rem Diagnostico del equipo para el soporte tecnico (MASupport). Solo datos tecnicos; el codigo esta debajo.\r\n"
              "set \"MASUPPORT_BAT=%~f0\"\r\n"
              "powershell -NoProfile -ExecutionPolicy Bypass -Command \"$f = [IO.File]::ReadAllText($env:MASUPPORT_BAT, [Text.Encoding]::UTF8);"
              " $i = $f.IndexOf('#' + '--POWERSHELL--'); Invoke-Expression $f.Substring($i)\"\r\n"
              "exit /b\r\n"
              "#--POWERSHELL--\r\n")
    return (cabeza + ps.strip("\n").replace("\n", "\r\n") + "\r\n").encode("utf-8")
