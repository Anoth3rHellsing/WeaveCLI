"""Genera weave/vista/weave.ico (y un PNG de 256 px) con la librería estándar.

    python instalar/icono.py

Tres ondas que se cruzan, como hilos de un tejido, con el degradado del mar del
panel (--acc #bca0ff hacia --acc2 #3e1a72) sobre su fondo (--bg #07050c).
El .ico va versionado; este script solo sirve para rehacerlo.
"""

import math
import struct
import zlib
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
SALIDA = RAIZ / "weave" / "vista" / "weave.ico"
TAMANOS = (16, 24, 32, 48, 64, 128, 256)

FONDO = (7, 5, 12)
CLARO = (232, 222, 255)
ACC = (188, 160, 255)
ACC2 = (62, 26, 114)


def _mezcla(a, b, t):
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


def _color_onda(y):  # degradado vertical, como #sea en el panel
    if y < 0.42:
        return _mezcla(CLARO, ACC, y / 0.42)
    return _mezcla(ACC, ACC2, min(1.0, (y - 0.42) / 0.58))


# Ondas en coordenadas 0..1: (altura media, amplitud, fase, grosor)
ONDAS = ((0.36, 0.13, 0.0, 0.065), (0.50, 0.13, 2.1, 0.065), (0.64, 0.13, 4.2, 0.065))


def _pixel(x, y):
    """RGBA en (x, y) de 0..1. Cuadrado redondeado con las tres ondas."""
    radio, m = 0.22, 0.04  # esquinas y margen
    cx = min(max(x, m + radio), 1 - m - radio)
    cy = min(max(y, m + radio), 1 - m - radio)
    if math.hypot(x - cx, y - cy) > radio:
        return None
    arriba = None  # (profundidad, color) del hilo que se ve en este punto
    for i, (base, amp, fase, grosor) in enumerate(ONDAS):
        k = 2 * math.pi * 1.25
        fy = base + amp * math.sin(k * x + fase)
        pendiente = amp * k * math.cos(k * x + fase)
        dist = abs(y - fy) / math.sqrt(1 + pendiente * pendiente)
        if dist < grosor / 2:
            # Tejido: la profundidad de cada hilo cambia a lo largo de x; en un cruce se ve
            # el que va más arriba, así cada hilo pasa por encima en unos cruces y por debajo en otros.
            profundidad = math.sin(k * x * 1.5 + i * 2.4)
            borde = dist > grosor / 2 - 0.012  # un filo oscuro separa los hilos
            c = _color_onda(fy) if not borde else _mezcla(FONDO, _color_onda(fy), 0.35)
            if arriba is None or profundidad > arriba[0]:
                arriba = (profundidad, c)
    return arriba[1] if arriba else FONDO


def _imagen(n, sub=3):
    filas = []
    for py in range(n):
        fila = bytearray([0])  # filtro PNG: ninguno
        for px in range(n):
            r = g = b = a = 0.0
            for sy in range(sub):
                for sx in range(sub):
                    c = _pixel((px + (sx + 0.5) / sub) / n, (py + (sy + 0.5) / sub) / n)
                    if c:
                        r, g, b, a = r + c[0], g + c[1], b + c[2], a + 1
            if a:
                fila += bytes((round(r / a), round(g / a), round(b / a), round(255 * a / sub / sub)))
            else:
                fila += bytes(4)
        filas.append(bytes(fila))
    return b"".join(filas)


def png(n):
    def trozo(tipo, datos):
        return struct.pack(">I", len(datos)) + tipo + datos + struct.pack(">I", zlib.crc32(tipo + datos) & 0xFFFFFFFF)
    cab = struct.pack(">IIBBBBB", n, n, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + trozo(b"IHDR", cab) + trozo(b"IDAT", zlib.compress(_imagen(n), 9)) + trozo(b"IEND", b"")


def ico(pngs):
    cab = struct.pack("<HHH", 0, 1, len(pngs))
    entradas, datos = b"", b""
    desplaz = 6 + 16 * len(pngs)
    for n, p in pngs:
        entradas += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(p), desplaz + len(datos))
        datos += p
    return cab + entradas + datos


def main():
    pngs = [(n, png(n)) for n in TAMANOS]
    SALIDA.write_bytes(ico(pngs))
    SALIDA.with_suffix(".png").write_bytes(dict(pngs)[256])
    print(f"{SALIDA} ({len(pngs)} tamaños)")


if __name__ == "__main__":
    main()
