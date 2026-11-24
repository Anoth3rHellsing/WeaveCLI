"""Lectura de Instructions/precios.yaml sin dependencias.

Solo entiende el subconjunto que usa ese archivo: claves de primer nivel con
valor escalar, o con un bloque de claves sangradas debajo. Comentarios con '#'
al inicio de línea. Cualquier otra cosa es un error, a propósito.
"""

from datetime import date
from pathlib import Path

RUTA = Path(__file__).resolve().parent.parent / "Instructions" / "precios.yaml"


def _escalar(texto):
    texto = texto.strip()
    if texto == "":
        return None
    try:
        return float(texto) if "." in texto else int(texto)
    except ValueError:
        return texto


def leer(ruta=RUTA):
    datos, bloque = {}, None
    for n, linea in enumerate(Path(ruta).read_text(encoding="utf-8").splitlines(), 1):
        if not linea.strip() or linea.lstrip().startswith("#"):
            continue
        sangrada = linea.startswith(" ")
        clave, sep, valor = linea.strip().partition(":")
        if not sep:
            raise ValueError(f"línea {n}: falta ':'")
        if sangrada:
            if bloque is None:
                raise ValueError(f"línea {n}: sangría sin bloque")
            datos[bloque][clave] = _escalar(valor)
        elif valor.strip():
            datos[clave], bloque = _escalar(valor), None
        else:
            datos[clave], bloque = {}, clave
    return datos


def modelos(datos):
    return {k: v for k, v in datos.items() if isinstance(v, dict)}


def dias_sin_verificar(datos, hoy=None):
    hoy = hoy or date.today()
    return (hoy - date.fromisoformat(str(datos["verificado"]))).days
