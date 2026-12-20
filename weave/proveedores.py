"""Proveedores de modelos que Hermes admite con `--provider` (Instructions/proveedores.yaml).

Weave no habla con ningún proveedor: le pasa a Hermes `--provider X -m MODELO`. Este
módulo dice qué proveedores existen, cuáles tienen la clave puesta (solo mira el NOMBRE
de la variable en el .env de Hermes, nunca su valor) y cuáles valen para un proyecto
sensible.

La regla de lo sensible es una lista de permitidos, no de prohibidos: con decenas de
proveedores, «todo menos DeepSeek» dejaría salir el código a cualquier otro. El usuario puede
ampliarla a mano para un proyecto (weave/autorizacion.py): entonces `sensible` no es True
sino un `Sensible` con los proveedores que autorizó.
"""

import os
import re
from pathlib import Path

from weave import precios as _precios
from weave import proyecto as _proyecto
from weave import registro as _registro

RUTA = Path(__file__).resolve().parent.parent / "Instructions" / "proveedores.yaml"
SENSIBLES = _registro.PROVEEDORES_SENSIBLES   # los únicos que valen para un proyecto .weave-sensible

# Un identificador de modelo acaba como argumento de `hermes -m`: nunca puede empezar por
# guion (Hermes lo leería como una opción) ni llevar espacios o caracteres de control.
MODELO_VALIDO = re.compile(r"[A-Za-z0-9~][A-Za-z0-9._:/@~+-]{0,149}")
PROPIO = re.compile(r"custom:[A-Za-z0-9][A-Za-z0-9._-]{0,60}")   # un endpoint con nombre del config.yaml de Hermes
COLOR = re.compile(r"#[0-9a-fA-F]{6}")

_cache = {}


def leer(ruta=RUTA):
    """{id: {nombre, clave_env, acceso, models_dev, color}}. Se relee solo si el archivo cambia."""
    ruta = Path(ruta)
    mtime = ruta.stat().st_mtime
    c = _cache.get(str(ruta))
    if c is None or c[0] != mtime:
        datos = {k: v for k, v in _precios.leer(ruta).items() if isinstance(v, dict)}
        for pid, p in datos.items():
            if not p.get("nombre"):
                raise ValueError(f"proveedores.yaml: a «{pid}» le falta el nombre")
            if p.get("color") and not COLOR.fullmatch(str(p["color"])):
                raise ValueError(f"proveedores.yaml: el color de «{pid}» no es #rrggbb")
        c = _cache[str(ruta)] = (mtime, datos)
    return c[1]


def conocido(proveedor, datos=None):
    """True si Hermes tiene ese proveedor (o es un endpoint propio con nombre, `custom:x`)."""
    p = str(proveedor or "")
    return p in (datos if datos is not None else leer()) or bool(PROPIO.fullmatch(p))


def nombre(proveedor, datos=None):
    p = (datos if datos is not None else leer()).get(proveedor)
    return p["nombre"] if p else str(proveedor)


def modelo_valido(modelo):
    return bool(MODELO_VALIDO.fullmatch(str(modelo or "")))


class Sensible:
    """La marca de un proyecto sensible con lo que su dueño autorizó a mano. Vale como True
    allí donde se pregunta «¿es sensible?»."""

    def __init__(self, autorizados=()):
        self.autorizados = frozenset(autorizados)

    def __bool__(self):
        return True

    def __repr__(self):
        return f"Sensible({sorted(self.autorizados)})"


def autorizados(sensible):
    """Los proveedores que el usuario autorizó a mano para ese proyecto sensible."""
    return getattr(sensible, "autorizados", frozenset())


def permitido(proveedor, sensible):
    """Un proyecto sensible solo sale a los proveedores de SENSIBLES y a los que su dueño
    autorizó a mano."""
    return not sensible or proveedor in SENSIBLES or proveedor in autorizados(sensible)


def nombres_sensibles(datos=None):
    """Para los mensajes: «Anthropic (Claude) o Google Gemini (clave de API)»."""
    nombres = [nombre(p, datos) for p in SENSIBLES]
    return nombres[0] if len(nombres) == 1 else ", ".join(nombres[:-1]) + " o " + nombres[-1]


def exigir(proveedor, sensible):
    if not permitido(proveedor, sensible):
        mas = autorizados(sensible)
        raise ValueError(f"Este proyecto es sensible: solo puede usar {nombres_sensibles()}"
                         + (f" y lo que autorizaste ({', '.join(sorted(mas))})" if mas else "")
                         + f", no {nombre(proveedor)}. Si quieres que {nombre(proveedor)} lo reciba, "
                         "autorízalo a mano en [p] proyectos.")


def validar(proveedor, modelo, datos=None):
    """Lanza ValueError si el par no se le puede pasar a Hermes tal cual."""
    if not conocido(proveedor, datos):
        raise ValueError(f"No conozco el proveedor «{proveedor}». Los que admite Hermes están en "
                         "Instructions/proveedores.yaml.")
    if not modelo_valido(modelo):
        raise ValueError("Identificador de modelo no válido: letras, números y . _ : / @ ~ + -, "
                         "sin espacios y sin empezar por guion.")


def _env_hermes(env_file=None):
    return Path(env_file or _proyecto.ruta_state_db().parent / ".env")


def variables_puestas(env_file=None, entorno=None):
    """Nombres de las variables con valor en el entorno o en el .env de Hermes. Solo nombres:
    los valores no salen de esta función."""
    entorno = os.environ if entorno is None else entorno
    nombres = {k for k, v in entorno.items() if v}
    ruta = _env_hermes(env_file)
    try:
        lineas = ruta.read_text(encoding="utf-8", errors="replace").splitlines() if ruta.is_file() else []
    except OSError:
        lineas = []
    for linea in lineas:
        linea = linea.strip()
        if not linea or linea.startswith("#"):
            continue
        k, sep, v = linea.removeprefix("export ").partition("=")
        if sep and v.strip().strip("\"'"):
            nombres.add(k.strip())
    return nombres


def lista(env_file=None, entorno=None, datos=None):
    """Los proveedores para la interfaz. `con_clave`: True/False si entra con clave de API
    (¿está su variable puesta?), None si entra de otra forma (OAuth, local, plugin)."""
    datos = datos if datos is not None else leer()
    puestas = variables_puestas(env_file, entorno)
    return [{"id": pid, "nombre": p["nombre"], "color": p.get("color"), "acceso": p.get("acceso") or "clave",
             "clave_env": p.get("clave_env"), "con_clave": (p["clave_env"] in puestas) if p.get("clave_env") else None,
             "catalogo": bool(p.get("models_dev")) or pid == "openrouter", "sensible_ok": pid in SENSIBLES,
             "directo": bool(p.get("api") and p.get("url") and p.get("clave_env"))}
            for pid, p in datos.items()]
