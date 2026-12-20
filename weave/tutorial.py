"""Tutorial guiado «crea tu primer proyecto», con el coste a la vista (fase 6 de PLAN.md).

No guarda nada: los pasos se deducen de lo que ya hay en la base (el primer proyecto del usuario
y su primera tarea). Cada paso dice qué hacer, y el tutorial enseña en todo momento lo que cuesta:
el precio del modelo que elegiría Weave para el encargo sugerido, lo que suelen costar tus tareas
parecidas (si hay historial) y lo que lleva gastado la tarea del tutorial. Todo son estimaciones.
"""

from weave import autorizacion as _autorizacion
from weave import chat as _chat
from weave import cola as _cola
from weave import coste as _coste
from weave import precios as _precios
from weave import proyecto as _proyecto
from weave import tareas as _tareas

ENCARGO = ("Crea un archivo LEEME.md que explique en tres líneas para qué sirve este proyecto y añade un test que "
           "compruebe que el archivo existe y no está vacío.")
# Tokens del prefijo fijo de cada llamada de Hermes (herramientas e instrucciones), medidos en la
# fase 0 (PLAN.md, «fase 0: llamadas de prueba»): se pagan aunque el encargo sea una línea.
PREFIJO_TOKENS = (11_600, 15_500)
TRABAJANDO = ("preparando", "trabajando", _cola.ESTADO)


def _primer_proyecto(con):
    return next((p for p in con.execute("SELECT * FROM proyectos ORDER BY id") if not _chat.es_carpeta_de_chat(p["ruta"])), None)


def _precio(eleccion, datos_precios):
    """Lo que cuesta el modelo elegido, de precios.yaml; None si no está ahí (no se inventa)."""
    t = _coste.tarifa(datos_precios, eleccion["proveedor"], eleccion["modelo"], PREFIJO_TOKENS[1])
    if not t:
        return None, None
    clave, m = t
    precio = {"tarifa": clave, "entrada": m["entrada"], "salida": m["salida"], "cache_lect": m["cache_lect"]}
    prefijo = {"tokens": list(PREFIJO_TOKENS), "bajo": PREFIJO_TOKENS[0] * m["entrada"] / _coste.MILLON,
               "alto": PREFIJO_TOKENS[1] * m["entrada"] / _coste.MILLON,
               "en_cache": PREFIJO_TOKENS[1] * m["cache_lect"] / _coste.MILLON}
    return precio, prefijo


def estado(con, ajustes=None, ruta_db=None, datos_precios=None):
    """Todo lo que pinta el tutorial: los pasos (con cuál toca), el proyecto, la tarea y los costes."""
    from weave import ejecutor as _ejecutor
    datos_precios = datos_precios or _precios.leer()
    p = _primer_proyecto(con)
    sensible = bool(p) and _autorizacion.marca(con, p["ruta"])
    t = None
    if p:
        fila = con.execute("SELECT id FROM tareas WHERE proyecto_id = ? AND tipo IS NULL ORDER BY id LIMIT 1", (p["id"],)).fetchone()
        t = _tareas.tarea(con, fila["id"]) if fila else None
    eleccion = _ejecutor.elegir_modelo(ENCARGO, sensible, datos_precios=datos_precios, ajustes=ajustes, ruta_db=ruta_db)
    if t:   # ya hay tarea: lo que cuenta es el modelo con el que se lanzó
        eleccion = dict(eleccion, proveedor=t["proveedor"], modelo=t["modelo"], esfuerzo=t["esfuerzo"], clase=t["clase"])
    precio, prefijo = _precio(eleccion, datos_precios)
    rango = _cola.rango(_cola.historial(con), eleccion["clase"], eleccion["modelo"])
    gasto = dict(_tareas.coste(con, _tareas.sesiones(t)), estimacion=True) if t else None
    acabada = bool(t) and (t["vueltas"] or 0) > 0 and t["estado"] not in TRABAJANDO
    tests = t["tests_ok"] if t else None

    pasos = [
        {"id": "proyecto", "titulo": "Da de alta una carpeta como proyecto", "hecho": bool(p),
         "texto": (f"Tu proyecto es «{p['nombre']}»." if p else
                   "Elige una carpeta (puede estar vacía o no existir todavía). Weave la prepara: git, un .gitignore básico, "
                   "el commit inicial y el comando de tests si lo detecta. Esto no llama a ningún modelo: no cuesta nada."),
         "accion": {"tipo": "vista", "destino": "proyectos", "etiqueta": "ir a proyectos"}},
        {"id": "encargo", "titulo": "Pide tu primera tarea", "hecho": bool(t),
         "texto": (f"Tu primera tarea es la #{t['id']}: «{t['titulo']}»." if t else
                   "Empieza por algo pequeño y que se pueda comprobar con un test, como el encargo de abajo. Al enviarlo, "
                   "Weave elige el modelo más barato que vale para esa clase de tarea y te dice cuál y por qué."),
         "accion": {"tipo": "encargo", "texto": ENCARGO, "etiqueta": "usar el encargo sugerido"}},
        {"id": "vuelta", "titulo": "Deja trabajar al agente", "hecho": acabada,
         "texto": ("El agente ya terminó su vuelta." if acabada else
                   "El agente trabaja en una rama aparte: tu carpeta no cambia hasta que tú lo decidas. Mientras trabaja, "
                   "arriba ves lo que lleva gastado; se puede parar en cualquier momento."),
         "accion": {"tipo": "tarea", "etiqueta": "ver la tarea"}},
        {"id": "tests", "titulo": "Comprueba los tests", "hecho": tests == 1,
         "texto": ("Los tests están en verde: la tarea cuenta como hecha." if tests == 1 else
                   "Los tests están en rojo. Weave ya le pidió el arreglo al agente; si siguen así, pídeselo tú o cambia de modelo."
                   if tests == 0 else
                   "Al acabar cada vuelta Weave corre los tests del proyecto. Una tarea solo cuenta como hecha con los tests "
                   "en verde, no porque el agente diga que terminó. Si el proyecto no tiene comando de tests, ponlo en proyectos."),
         "accion": {"tipo": "tarea", "etiqueta": "ver los tests"}},
        {"id": "coste", "titulo": "Mira lo que costó", "hecho": bool(gasto and gasto["llamadas"] and acabada),
         "texto": (f"La tarea hizo {gasto['llamadas']} llamada(s) al modelo y costó ${gasto['coste_usd']:.4f} (estimación)."
                   + (f" {gasto['sin_precio']} de ellas no tienen precio conocido y cuentan cero." if gasto["sin_precio"] else "")
                   if gasto and gasto["llamadas"] else
                   "Todavía no hay gasto anotado. Si la tarea ya trabajó y sigue sin haberlo, el plugin de Weave no está "
                   "registrando: reinicia el gateway de Hermes (`hermes gateway restart`)."
                   if acabada else
                   "Cada llamada al modelo queda anotada con sus tokens y su coste estimado. Lo verás aquí, en la tarea y en gasto."),
         "accion": {"tipo": "vista", "destino": "gasto", "etiqueta": "ver el gasto"}},
        {"id": "fusionar", "titulo": "Quédate con el cambio", "hecho": bool(t) and t["estado"] == "fusionada",
         "texto": ("El cambio ya está en tu proyecto. Eso es todo: has creado un proyecto, pedido una tarea, visto sus tests "
                   "y lo que costó." if t and t["estado"] == "fusionada" else
                   "Si te convence, fusiona la rama desde la tarea: el cambio pasa a tu proyecto. Si no, descártala: "
                   "tu carpeta se queda como estaba."),
         "accion": {"tipo": "tarea", "etiqueta": "ir a la tarea"}},
    ]
    actual = next((x["id"] for x in pasos if not x["hecho"]), None)
    return {
        "pasos": pasos, "actual": actual, "terminado": actual is None, "encargo": ENCARGO,
        "proyecto": {"id": p["id"], "nombre": p["nombre"], "sensible": bool(sensible)} if p else None,
        "tarea": {k: t[k] for k in ("id", "titulo", "estado", "modelo", "esfuerzo", "tests_ok", "vueltas")} if t else None,
        "eleccion": {k: eleccion.get(k) for k in ("proveedor", "modelo", "esfuerzo", "clase", "motivo", "origen")},
        "precio": precio, "prefijo": prefijo, "rango": rango, "coste": gasto, "estimacion": True,
    }
