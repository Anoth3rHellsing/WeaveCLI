"""Clasificador por reglas y enrutador sombra, a partir de Instructions/enrutado.md.

Fase 2: el enrutador no cambia nada, solo devuelve lo que habría elegido.
"""

import re
import unicodedata
from pathlib import Path

from weave import coste as _coste
from weave import precios as _precios

RUTA = Path(__file__).resolve().parent.parent / "Instructions" / "enrutado.md"
CLASE_POR_DEFECTO = "principal"
CLASE_AUXILIAR = "auxiliar"
UMBRAL_PROMPT = 100_000


def normalizar(texto):
    texto = unicodedata.normalize("NFKD", (texto or "").lower())
    return "".join(c for c in texto if not unicodedata.combining(c))


def _tablas(texto):
    """{título de sección '## X': [filas como dict]} para cada tabla Markdown."""
    tablas, seccion, cab = {}, None, None
    for linea in texto.splitlines():
        s = linea.strip()
        if s.startswith("## "):
            seccion, cab = s[3:].strip().lower(), None
            continue
        if not s.startswith("|") or seccion is None:
            cab = None if not s.startswith("|") else cab
            continue
        celdas = [c.strip() for c in s.strip("|").split("|")]
        if cab is None:
            cab = [c.lower() for c in celdas]
        elif not all(set(c) <= set("-: ") for c in celdas):
            tablas.setdefault(seccion, []).append(dict(zip(cab, celdas)))
    return tablas


def leer(ruta=RUTA):
    tablas = _tablas(Path(ruta).read_text(encoding="utf-8"))
    reglas = {}
    for f in tablas.get("tabla", []):
        reglas[f["clase"]] = {
            "modelo": f["modelo"],
            "esfuerzo": f["esfuerzo"],
            "si_sensible": f.get("si sensible") or f["modelo"],
            "si_largo": f.get("si prompt > 100k") or None,
        }
    senales = []
    for f in tablas.get("señales", []) or tablas.get("senales", []):
        claves = [normalizar(k).strip() for k in f["palabras clave (separadas por coma)"].split(",")]
        senales.append((f["clase"], [k for k in claves if k]))
    if CLASE_POR_DEFECTO not in reglas:
        raise ValueError("enrutado.md: falta la clase por defecto 'principal'")
    for clase, _ in senales:
        if clase not in reglas:
            raise ValueError(f"enrutado.md: la señal '{clase}' no está en la tabla")
    return {"reglas": reglas, "senales": senales}


def _patron(clave):
    """Palabra completa ("format" no salta con "informacion"); un '*' al final
    de una palabra acepta cualquier terminación ("fall*" casa con "fallara")."""
    cuerpo = re.escape(clave).replace(r"\*", r"\w*")
    return r"(?<!\w)" + cuerpo + r"(?!\w)"


def clasificar(enrutado, mensaje, auxiliar=False):
    """(clase, motivo). El motivo es la palabra clave que decidió, para auditar."""
    if auxiliar:
        return CLASE_AUXILIAR, "llamada auxiliar"
    texto = normalizar(mensaje)
    for clase, claves in enrutado["senales"]:
        for k in claves:
            if re.search(_patron(k), texto):
                return clase, k
    return CLASE_POR_DEFECTO, "por defecto"


def _proveedor(datos_precios, id_api):
    id_api = _coste.id_limpio(id_api)
    for m in _precios.modelos(datos_precios).values():
        if m.get("id_api") == id_api:
            return m["proveedor"]
    raise ValueError(f"'{id_api}' no está en precios.yaml")


def elegir(enrutado, datos_precios, clase, tokens_prompt, sensible=False):
    """(proveedor, modelo, esfuerzo) que el enrutador habría usado."""
    r = enrutado["reglas"].get(clase) or enrutado["reglas"][CLASE_POR_DEFECTO]
    if sensible:
        modelo = r["si_sensible"]
    elif r["si_largo"] and tokens_prompt > UMBRAL_PROMPT:
        modelo = r["si_largo"]
    else:
        modelo = r["modelo"]
    modelo = _coste.id_limpio(modelo)
    proveedor = _proveedor(datos_precios, modelo)
    if sensible and proveedor == "deepseek":
        raise ValueError(f"clase '{clase}': la opción sensible no puede ser DeepSeek")
    return proveedor, modelo, r["esfuerzo"]


def sombra(enrutado, datos_precios, clase, usage, ts, sensible=False):
    """{eleccion, coste_usd} de la elección sombra con los MISMOS tokens.

    Es una cota: supone que el otro modelo gastaría los mismos tokens y
    acertaría igual, cosa que no tiene por qué pasar.
    """
    u = usage or {}
    prompt = sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_read_tokens", "cache_write_tokens"))
    proveedor, modelo, esfuerzo = elegir(enrutado, datos_precios, clase, prompt, sensible)
    c = _coste.coste(datos_precios, proveedor, modelo, u, ts)
    return {"eleccion": f"{modelo}/{esfuerzo}", "coste_usd": c["coste_usd"]}
