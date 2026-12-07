"""Crea en ESTE PC el par de claves de age para cifrar las copias de MASupport (CLAVE_COPIAS.bat).

- La clave PRIVADA se guarda en el archivo indicado (formato de age-keygen) y no sale de este PC: sin ella no se puede
  restaurar ninguna copia, así que hay que guardarla en sitio seguro (y una segunda copia fuera de este equipo).
- La clave PÚBLICA (age1…) se escribe en la salida estándar: es la que se pone en el servidor (COPIAS_CLAVE_PUBLICA).

Sin dependencias: X25519 según RFC 7748 y Bech32 según BIP 173, que es lo que usa age (age-encryption.org/v1).
Uso:  python clave_copias.py RUTA_DEL_ARCHIVO_PRIVADO
      python clave_copias.py --comprobar      (vectores de prueba del RFC 7748)
"""
from __future__ import annotations

import os
import secrets
import sys
from datetime import datetime, timezone

P = 2**255 - 19
A24 = 121665


def _x25519(k: bytes, u: bytes) -> bytes:
    """Multiplicación escalar de Montgomery (RFC 7748, sección 5)."""
    kk = bytearray(k)
    kk[0] &= 248
    kk[31] &= 127
    kk[31] |= 64
    n = int.from_bytes(kk, "little")
    x1 = int.from_bytes(u, "little") & ((1 << 255) - 1)
    x2, z2, x3, z3, swap = 1, 0, x1, 1, 0
    for t in reversed(range(255)):
        bit = (n >> t) & 1
        swap ^= bit
        if swap:
            x2, x3, z2, z3 = x3, x2, z3, z2
        swap = bit
        a, b = (x2 + z2) % P, (x2 - z2) % P
        aa, bb = a * a % P, b * b % P
        e = (aa - bb) % P
        c, d = (x3 + z3) % P, (x3 - z3) % P
        da, cb = d * a % P, c * b % P
        x3 = (da + cb) ** 2 % P
        z3 = x1 * (da - cb) ** 2 % P
        x2 = aa * bb % P
        z2 = e * (aa + A24 * e) % P
    if swap:
        x2, x3, z2, z3 = x3, x2, z3, z2
    return (x2 * pow(z2, P - 2, P) % P).to_bytes(32, "little")


_CARACTERES = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


def _polymod(valores: list[int]) -> int:
    gen = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
    chk = 1
    for v in valores:
        b = chk >> 25
        chk = (chk & 0x1FFFFFF) << 5 ^ v
        for i in range(5):
            chk ^= gen[i] if (b >> i) & 1 else 0
    return chk


def _bech32(hrp: str, datos: bytes) -> str:
    acc, bits, cinco = 0, 0, []
    for b in datos:
        acc = (acc << 8) | b
        bits += 8
        while bits >= 5:
            bits -= 5
            cinco.append((acc >> bits) & 31)
    if bits:
        cinco.append((acc << (5 - bits)) & 31)
    ampliado = [ord(x) >> 5 for x in hrp] + [0] + [ord(x) & 31 for x in hrp]
    pm = _polymod(ampliado + cinco + [0] * 6) ^ 1
    control = [(pm >> 5 * (5 - i)) & 31 for i in range(6)]
    return hrp + "1" + "".join(_CARACTERES[d] for d in cinco + control)


def nuevo_par() -> tuple[str, str]:
    privada = secrets.token_bytes(32)
    publica = _x25519(privada, (9).to_bytes(32, "little"))
    return _bech32("age-secret-key-", privada).upper(), _bech32("age", publica)


def comprobar() -> None:
    # RFC 7748, 6.1 (Diffie-Hellman de Alice).
    k = bytes.fromhex("77076d0a7318a57d3c16c17251b26645df4c2f87ebc0992ab177fba51db92c2a")
    esperado = "8520f0098930a754748b7ddcb43ef75a0dbf3a0d26381af4eba4a98eaa9b4e6a"
    assert _x25519(k, (9).to_bytes(32, "little")).hex() == esperado, "X25519 no coincide con el RFC 7748"
    # BIP 173: dirección de prueba válida.
    assert _bech32("a", b"") == "a12uel5l", "Bech32 no coincide con BIP 173"
    print("Comprobación correcta")


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    if sys.argv[1] == "--comprobar":
        comprobar()
        return 0
    ruta = os.path.abspath(sys.argv[1])
    if os.path.exists(ruta):
        print(f"Ya existe {ruta}: no se sobrescribe (podría ser la clave de copias anteriores).", file=sys.stderr)
        return 1
    try:
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        privada, publica = nuevo_par()
        with open(ruta, "x", encoding="ascii", newline="\n") as f:
            f.write(f"# created: {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}\n"
                    f"# public key: {publica}\n"
                    "# MASupport: clave PRIVADA de las copias cifradas. Sin ella no se puede restaurar ninguna copia.\n"
                    f"{privada}\n")
    except OSError as e:
        print(f"No se pudo guardar la clave: {e}", file=sys.stderr)
        return 1
    print(publica)
    return 0


if __name__ == "__main__":
    sys.exit(main())
