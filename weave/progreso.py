"""Progreso de cada proyecto, contado sobre tareas verificadas por tests (fase 6 de PLAN.md).

Una tarea cuenta como hecha solo si terminó y sus últimos tests acabaron en verde. Que el agente
diga «listo» no cuenta: una tarea terminada sin tests, o con los tests en rojo, sale aparte y no
suma al porcentaje. Los chats no son tareas y las descartadas no entran en la cuenta.
"""

TERMINADAS = ("lista", "fusionada")
DESCARTADA = "descartada"


def _fila(nombre, proyecto_id=None):
    return {"proyecto_id": proyecto_id, "proyecto": nombre, "total": 0, "verificadas": 0, "sin_tests": 0, "en_rojo": 0,
            "pendientes": 0, "descartadas": 0, "porcentaje": None}


def _sumar(f, estado, tests_ok, n=1):
    if estado == DESCARTADA:
        f["descartadas"] += n
        return
    f["total"] += n
    if estado not in TERMINADAS:
        f["pendientes"] += n
    elif tests_ok == 1:
        f["verificadas"] += n
    elif tests_ok is None:
        f["sin_tests"] += n
    else:
        f["en_rojo"] += n


def _cerrar(f):
    f["porcentaje"] = round(100 * f["verificadas"] / f["total"]) if f["total"] else None
    f["texto"] = texto(f)
    return f


def texto(f):
    if not f["total"]:
        return "sin tareas todavía"
    partes = [f"{f['verificadas']} de {f['total']} tareas verificadas por tests ({f['porcentaje']}%)"]
    if f["sin_tests"]:
        partes.append(f"{f['sin_tests']} terminada(s) sin tests: no cuentan")
    if f["en_rojo"]:
        partes.append(f"{f['en_rojo']} terminada(s) con tests en rojo")
    if f["pendientes"]:
        partes.append(f"{f['pendientes']} sin terminar")
    return " · ".join(partes)


def de_proyectos(con, excluir=()):
    """{proyectos: [...], total: {...}}. `excluir`: ids de proyectos que no son del usuario (el del chat)."""
    proyectos = {p["id"]: _fila(p["nombre"], p["id"]) for p in con.execute("SELECT id, nombre FROM proyectos ORDER BY nombre")
                 if p["id"] not in set(excluir)}
    total = _fila("todos")
    for r in con.execute("SELECT proyecto_id, estado, tests_ok, COUNT(*) AS n FROM tareas WHERE tipo IS NULL "
                         "GROUP BY proyecto_id, estado, tests_ok"):
        if r["proyecto_id"] in proyectos:
            _sumar(proyectos[r["proyecto_id"]], r["estado"], r["tests_ok"], r["n"])
            _sumar(total, r["estado"], r["tests_ok"], r["n"])
    return {"proyectos": [_cerrar(f) for f in proyectos.values()], "total": _cerrar(total)}


def tabla(datos):
    lineas = [f"{f['proyecto']}: {f['texto']}" for f in datos["proyectos"]] or ["No hay proyectos."]
    if len(datos["proyectos"]) > 1:
        lineas.append(f"En total: {datos['total']['texto']}")
    lineas.append("Solo cuenta lo que terminó con los tests en verde, no lo que el agente dice haber acabado.")
    return "\n".join(lineas)
