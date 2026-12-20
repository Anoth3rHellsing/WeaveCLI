"""Presupuesto por tarea: un tope en dólares y otro en vueltas (fase 4 de PLAN.md).

Al llegar a cualquiera de los dos, la tarea se para y pregunta: no arranca otra vuelta —ni las
automáticas (arreglo de tests, escaladas, pasos del orquestador)— hasta que el usuario suba el
tope. El de dólares se mira además con la vuelta en marcha (`ejecutor._leer`).

El gasto es el del registro: una ESTIMACIÓN a partir de los tokens y de precios.yaml. Una llamada
sin precio conocido cuenta como cero; por eso el tope de vueltas existe aparte.
"""

from weave import tareas as _tareas

MAX_USD = 10_000.0
MAX_VUELTAS = 1_000


def tope_usd(valor):
    """None (sin tope) o un número mayor que cero."""
    if valor is None or valor == "":
        return None
    if isinstance(valor, bool):
        raise ValueError("El tope en dólares tiene que ser un número (p. ej. 2.5), o nada para quitarlo.")
    try:
        n = float(valor)
    except (TypeError, ValueError):
        raise ValueError("El tope en dólares tiene que ser un número (p. ej. 2.5), o nada para quitarlo.")
    if not 0 < n <= MAX_USD:
        raise ValueError(f"El tope en dólares tiene que estar entre 0 y {MAX_USD:.0f}.")
    return round(n, 4)


def tope_vueltas(valor):
    """None (sin tope) o un entero de 1 en adelante."""
    if valor is None or valor == "":
        return None
    if isinstance(valor, bool):
        raise ValueError("El tope de vueltas tiene que ser un número entero, o nada para quitarlo.")
    try:
        n = int(valor)
    except (TypeError, ValueError):
        raise ValueError("El tope de vueltas tiene que ser un número entero, o nada para quitarlo.")
    if isinstance(valor, float) and valor != n or not 1 <= n <= MAX_VUELTAS:
        raise ValueError(f"El tope de vueltas tiene que estar entre 1 y {MAX_VUELTAS}.")
    return n


def estado(con, t):
    """{usd, tope_usd, vueltas, tope_vueltas, agotado, texto}. `agotado`: None, 'usd' o 'vueltas'."""
    usd = _tareas.coste(con, _tareas.sesiones(t))["coste_usd"] if t["tope_usd"] is not None else None
    vueltas = t["vueltas"] or 0
    agotado = None
    if t["tope_usd"] is not None and usd >= t["tope_usd"]:
        agotado = "usd"
    elif t["tope_vueltas"] is not None and vueltas >= t["tope_vueltas"]:
        agotado = "vueltas"
    d = {"usd": usd, "tope_usd": t["tope_usd"], "vueltas": vueltas, "tope_vueltas": t["tope_vueltas"],
         "agotado": agotado, "texto": None}
    if agotado == "usd":
        d["texto"] = (f"Presupuesto agotado: la tarea lleva ${usd:.4f} (estimación) y su tope es ${t['tope_usd']:.2f}. "
                      "¿Sigo? Sube el tope con /presupuesto 5 (dólares) o quítalo con /presupuesto no.")
    elif agotado == "vueltas":
        d["texto"] = (f"Presupuesto agotado: la tarea lleva {vueltas} vueltas y su tope es {t['tope_vueltas']}. "
                      "¿Sigo? Sube el tope con /presupuesto vueltas 30 o quítalo con /presupuesto vueltas no.")
    return d


def fijar(con, tarea_id, **topes):
    """Cambia los topes de una tarea: `usd=` y/o `vueltas=` (None lo quita). Devuelve el estado."""
    campos = {}
    if "usd" in topes:
        campos["tope_usd"] = tope_usd(topes["usd"])
    if "vueltas" in topes:
        campos["tope_vueltas"] = tope_vueltas(topes["vueltas"])
    if campos:
        _tareas.actualizar(con, tarea_id, **campos)
    return estado(con, _tareas.tarea(con, tarea_id))
