"""Autorización manual para proyectos sensibles.

Un proyecto `.weave-sensible` solo sale a los proveedores de `registro.PROVEEDORES_SENSIBLES`. El usuario puede autorizar a
mano, proyecto por proyecto y proveedor por proveedor, que salga también a otro (DeepSeek,
OpenRouter…). Nunca lo decide Weave ni un agente.

La autorización vive en la base de Weave y no en la carpeta del proyecto: un agente que trabaja
en el proyecto puede escribir en su carpeta, y no debe poder concedérsela. Nada se borra:
revocar cierra la fila, y así se sabe qué llamadas salieron con permiso y cuáles son una fuga.
"""

from datetime import datetime, timezone
from pathlib import Path

from weave import proveedores as _proveedores
from weave import proyecto as _proyecto


def _ahora():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")   # como runs.ts_utc: se comparan como texto


def _clave(carpeta):
    return str(Path(_proyecto.carpeta_principal(carpeta)).resolve())


def vigentes(con, carpeta):
    """Los proveedores autorizados ahora para el proyecto de esa carpeta, en orden."""
    return [f["proveedor"] for f in con.execute(
        "SELECT DISTINCT proveedor FROM autorizaciones WHERE ruta = ? AND hasta_utc IS NULL ORDER BY proveedor",
        (_clave(carpeta),))]


def marca(con, carpeta):
    """Lo que se pasa como `sensible`: False si el proyecto no lleva la marca; si la lleva, un
    `proveedores.Sensible` con lo que el usuario tiene autorizado ahora."""
    if not carpeta or not _proyecto.describir(carpeta)[1]:
        return False
    return _proveedores.Sensible(vigentes(con, carpeta))


def marca_de_tarea(con, t):
    """Como `marca`, para una tarea: protege tanto si se creó como sensible como si el proyecto
    recibió `.weave-sensible` después, y las autorizaciones son las de ahora."""
    ruta = t["proyecto_ruta"]
    if not t["sensible"] and not (ruta and _proyecto.describir(ruta)[1]):
        return False
    return _proveedores.Sensible(vigentes(con, ruta))


def autorizar(con, carpeta, proveedor, ahora=None):
    """El usuario autoriza que ese proyecto sensible salga también a `proveedor`."""
    proveedor = str(proveedor or "").strip()
    nombre, sensible = _proyecto.describir(carpeta)
    if not sensible:
        raise ValueError("Ese proyecto no está marcado como sensible: ya puede usar cualquier proveedor.")
    if not _proveedores.conocido(proveedor):
        raise ValueError(f"No conozco el proveedor «{proveedor}». Los que admite Hermes están en "
                         "Instructions/proveedores.yaml.")
    if proveedor in _proveedores.SENSIBLES:
        raise ValueError(f"{_proveedores.nombre(proveedor)} ya vale para un proyecto sensible.")
    if proveedor in vigentes(con, carpeta):
        return False
    with con:
        con.execute("INSERT INTO autorizaciones (ruta, proyecto, proveedor, desde_utc) VALUES (?, ?, ?, ?)",
                    (_clave(carpeta), nombre, proveedor, ahora or _ahora()))
    return True


def revocar(con, carpeta, proveedor=None, ahora=None):
    """Cierra la autorización de `proveedor` (o todas las del proyecto). Devuelve cuántas cerró.
    Lo que ya se envió no se puede retirar."""
    sql, args = "UPDATE autorizaciones SET hasta_utc = ? WHERE ruta = ? AND hasta_utc IS NULL", [ahora or _ahora(), _clave(carpeta)]
    if proveedor is not None:
        sql, args = sql + " AND proveedor = ?", args + [str(proveedor)]
    with con:
        return con.execute(sql, args).rowcount


def detalle(con, carpeta):
    """Para la interfaz: [{proveedor, nombre, desde_utc, llamadas}] de lo autorizado ahora.
    `llamadas`: las que el registro vio salir a ese proveedor desde que se autorizó."""
    filas = con.execute("SELECT proveedor, proyecto, MIN(desde_utc) AS desde FROM autorizaciones "
                        "WHERE ruta = ? AND hasta_utc IS NULL GROUP BY proveedor ORDER BY proveedor", (_clave(carpeta),)).fetchall()
    return [{"proveedor": f["proveedor"], "nombre": _proveedores.nombre(f["proveedor"]), "desde_utc": f["desde"],
             "llamadas": con.execute("SELECT COUNT(*) FROM runs WHERE proyecto = ? AND proveedor = ? AND sensible = 1 "
                                     "AND ts_utc >= ?", (f["proyecto"], f["proveedor"], f["desde"])).fetchone()[0]}
            for f in filas]
