"""Intentos y tasa de éxito por (clase, modelo, esfuerzo): fase 3 de PLAN.md.

Un intento es un modelo con un esfuerzo trabajando en una tarea hasta que corren los tests. Vale
el último resultado de los tests mientras ese modelo sigue en la tarea: si los arregla en la
vuelta automática, el intento acaba en éxito; si Weave tiene que escalar, queda en fallo y el
intento siguiente apunta a él en `escalada_de`.

La tasa se suaviza, (éxitos + 1) / (intentos + 2), para que un modelo con dos intentos no parezca
ni perfecto ni inútil. No cuentan los chats (no tienen tests) ni las tareas del orquestador (los
tests se corren una vez, al final, y son de varios modelos a la vez).
"""

from weave import tareas as _tareas

MIN_INTENTOS = 5   # por debajo, la tasa no dice nada todavía y se marca así en el informe


def tasa(exitos, intentos):
    """Conteo suavizado: (éxitos + 1) / (intentos + 2). Sin intentos, 0.5."""
    return (int(exitos) + 1) / (int(intentos) + 2)


def _ultimo(con, tarea_id):
    return con.execute("SELECT * FROM intentos WHERE tarea_id = ? ORDER BY id DESC LIMIT 1", (tarea_id,)).fetchone()


def abrir(con, t, escalada_de=None, eje=None):
    """Empieza un intento con el modelo que la tarea tiene ahora. Devuelve su id."""
    with con:
        cur = con.execute(
            "INSERT INTO intentos (tarea_id, ts, clase, proveedor, modelo, esfuerzo, escalada_de, eje) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (t["id"], _tareas.ahora(), t["clase"], t["proveedor"], t["modelo"], t["esfuerzo"], escalada_de, eje))
    return cur.lastrowid


def actual(con, t):
    """El id del intento en curso: el último de la tarea si es del modelo y esfuerzo que tiene
    ahora; si cambió (una escalada a mano, por ejemplo), uno nuevo."""
    u = _ultimo(con, t["id"])
    if u is not None and (u["proveedor"], u["modelo"], u["esfuerzo"]) == (t["proveedor"], t["modelo"], t["esfuerzo"]):
        return u["id"]
    return abrir(con, t)


def anotar(con, t, ok):
    """Los tests acaban de correr con el modelo actual de la tarea: se apunta en su intento."""
    i = actual(con, t)
    with con:
        con.execute("UPDATE intentos SET tests_ok = ? WHERE id = ?", (int(bool(ok)), i))
    return i


def de_tarea(con, tarea_id):
    return [dict(f) for f in con.execute("SELECT * FROM intentos WHERE tarea_id = ? ORDER BY id", (tarea_id,))]


def tasas(con, desde_utc=None):
    """[{clase, modelo, esfuerzo, intentos, exitos, escaladas, tasa}], de más a menos intentos.
    Solo cuentan los intentos con tests corridos. `escaladas`: cuántos acabaron con Weave
    pasando la tarea a otro modelo o esfuerzo."""
    filas = con.execute(
        "SELECT i.clase, i.modelo, i.esfuerzo, COUNT(*) AS intentos, COALESCE(SUM(i.tests_ok), 0) AS exitos, "
        "SUM(EXISTS(SELECT 1 FROM intentos s WHERE s.escalada_de = i.id)) AS escaladas "
        "FROM intentos i WHERE i.tests_ok IS NOT NULL AND (? IS NULL OR i.ts >= ?) "
        "GROUP BY i.clase, i.modelo, i.esfuerzo ORDER BY intentos DESC, i.clase, i.modelo, i.esfuerzo",
        (desde_utc, desde_utc)).fetchall()
    return [dict(f, tasa=tasa(f["exitos"], f["intentos"])) for f in filas]


def de(con, clase, modelo, esfuerzo, desde_utc=None):
    """{intentos, exitos, tasa} de una terna; con cero intentos, la tasa suavizada es 0.5."""
    for f in tasas(con, desde_utc):
        if (f["clase"], f["modelo"], f["esfuerzo"]) == (clase, modelo, esfuerzo):
            return {"intentos": f["intentos"], "exitos": f["exitos"], "tasa": f["tasa"]}
    return {"intentos": 0, "exitos": 0, "tasa": tasa(0, 0)}


def tabla(filas):
    """El informe de `python -m weave exito`."""
    if not filas:
        return ("Todavía no hay intentos con tests corridos. Se apuntan solos cada vez que una tarea "
                "del cliente termina una vuelta y Weave corre sus tests.")
    lineas = [f"{'clase':<12} {'modelo':<28} {'esfuerzo':<8} {'intentos':>8} {'éxitos':>7} {'escaladas':>9} {'tasa':>6}"]
    for f in filas:
        pocos = " *" if f["intentos"] < MIN_INTENTOS else ""
        lineas.append(f"{(f['clase'] or '-'):<12} {f['modelo'][:28]:<28} {f['esfuerzo']:<8} {f['intentos']:>8} "
                      f"{f['exitos']:>7} {f['escaladas'] or 0:>9} {f['tasa'] * 100:>5.0f}%{pocos}")
    lineas.append("")
    lineas.append("Tasa suavizada: (éxitos + 1) / (intentos + 2). Un intento es un modelo con un esfuerzo en una "
                  "tarea hasta que corren los tests; cuenta su último resultado.")
    if any(f["intentos"] < MIN_INTENTOS for f in filas):
        lineas.append(f"* menos de {MIN_INTENTOS} intentos: todavía no dice nada.")
    return "\n".join(lineas)
