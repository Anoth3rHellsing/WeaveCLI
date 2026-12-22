"""Proyectos, tareas y eventos del cliente, en data/weave.db.

Una tarea es un encargo del usuario sobre un proyecto. Trabaja en su rama
paralela y acaba fusionada o descartada. Sus eventos (lo que dice el usuario,
lo que hace y escribe el agente) se guardan para poder verlos en vivo y
volver a ellos después.

Estados: preparando → trabajando → lista | error | parada → (otra vuelta con
un mensaje nuevo) → fusionada | descartada.
"""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from weave import registro as _registro

ESQUEMA = """
CREATE TABLE IF NOT EXISTS proyectos (
  id             INTEGER PRIMARY KEY,
  ruta           TEXT NOT NULL UNIQUE,
  nombre         TEXT NOT NULL,
  comando_tests  TEXT,
  creado         TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tareas (
  id             INTEGER PRIMARY KEY,
  proyecto_id    INTEGER NOT NULL REFERENCES proyectos(id),
  creada         TEXT NOT NULL,
  actualizada    TEXT NOT NULL,
  titulo         TEXT NOT NULL,
  texto          TEXT NOT NULL,
  clase          TEXT,
  motivo         TEXT,
  proveedor      TEXT NOT NULL,
  modelo         TEXT NOT NULL,
  esfuerzo       TEXT NOT NULL,
  eleccion       TEXT NOT NULL,          -- 'weave' o 'manual'
  sensible       INTEGER DEFAULT 0,
  rama           TEXT,
  base           TEXT,
  worktree       TEXT,
  sesion_id      TEXT,
  estado         TEXT NOT NULL,
  error          TEXT,
  tests_ok       INTEGER,
  tests_salida   TEXT,
  ultimo_commit  TEXT,
  vueltas        INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS eventos (
  id        INTEGER PRIMARY KEY,
  tarea_id  INTEGER NOT NULL REFERENCES tareas(id),
  ts        TEXT NOT NULL,
  tipo      TEXT NOT NULL,   -- usuario, texto, herramienta, resultado, sistema, fin, error
  texto     TEXT,
  datos     TEXT
);
CREATE INDEX IF NOT EXISTS eventos_tarea ON eventos(tarea_id, id);
-- Un intento: un modelo con un esfuerzo trabajando en una tarea hasta que corren los tests
-- (weave/exito.py). De aquí sale la tasa de éxito por (clase, modelo, esfuerzo).
CREATE TABLE IF NOT EXISTS intentos (
  id           INTEGER PRIMARY KEY,
  tarea_id     INTEGER NOT NULL REFERENCES tareas(id),
  ts           TEXT NOT NULL,
  clase        TEXT,
  proveedor    TEXT NOT NULL,
  modelo       TEXT NOT NULL,
  esfuerzo     TEXT NOT NULL,
  tests_ok     INTEGER,                          -- NULL: aún sin tests corridos
  escalada_de  INTEGER REFERENCES intentos(id),  -- el intento que falló y del que viene este
  eje          TEXT                              -- 'esfuerzo' o 'modelo' si es una escalada por tests
);
CREATE INDEX IF NOT EXISTS intentos_tarea ON intentos(tarea_id, id);
"""

# Columnas añadidas después (se agregan solas a una base existente).
NUEVAS = {
    "sesiones_previas": "TEXT",  # JSON: sesiones de Hermes anteriores (antes de escalar), para el coste
    "relevo": "INTEGER DEFAULT 0",  # 1: la próxima vuelta abre sesión nueva con el resumen de lo hecho
    "archivada": "TEXT",  # ISO UTC del momento en que se archivó; NULL: en la lista normal
    "tipo": "TEXT",  # 'chat': conversación de solo texto, sin rama; NULL: tarea normal (code o upgrade)
    "modo": "TEXT",  # 'orquestador': un director reparte el encargo entre otros modelos; NULL: un solo modelo
    "tope_usd": "REAL",          # presupuesto de la tarea en dólares (estimados); NULL: sin tope
    "tope_vueltas": "INTEGER",   # y en vueltas de Hermes; al llegar, la tarea para y pregunta
}

SECCIONES = ("chat", "code", "upgrades", "cine")

ABIERTAS = ("preparando", "trabajando")
CERRADAS = ("fusionada", "descartada")
DIAS_ARCHIVO = 60  # las archivadas con más antigüedad se borran solas (unos 2 meses)


def ahora():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


_PREPARADAS = set()


def conectar(ruta=None):
    """Como registro.conectar: el esquema de tareas se prepara una vez por proceso."""
    ruta = ruta or _registro.RUTA_DB
    con = _registro.conectar(ruta)
    clave = None if str(ruta) == ":memory:" else str(Path(ruta).resolve())
    if clave in _PREPARADAS:
        return con
    hacer = _registro._con_espera(con)
    with _registro._CERROJO:
        hacer(lambda: con.executescript(ESQUEMA))
        existentes = {r[1] for r in con.execute("PRAGMA table_info(tareas)")}

        def migrar():
            with con:
                for col, tipo in NUEVAS.items():
                    if col not in existentes:
                        con.execute(f"ALTER TABLE tareas ADD COLUMN {col} {tipo}")
        hacer(migrar)
        if clave:
            _PREPARADAS.add(clave)
    return con


def sesiones(t):
    """Todas las sesiones de Hermes de la tarea: las previas (antes de escalar) y la actual."""
    previas = json.loads(t["sesiones_previas"] or "[]") if "sesiones_previas" in t.keys() else []
    return [s for s in previas + [t["sesion_id"]] if s]


# ---------- proyectos ----------

def alta_proyecto(con, ruta, comando_tests=None):
    """Da de alta la carpeta. Si ya estaba y no viene un comando de tests, conserva el que tenía."""
    ruta = str(Path(ruta).resolve())
    with con:
        con.execute("INSERT INTO proyectos (ruta, nombre, comando_tests, creado) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(ruta) DO UPDATE SET comando_tests = COALESCE(excluded.comando_tests, comando_tests)",
                    (ruta, Path(ruta).name, comando_tests or None, ahora()))
    return con.execute("SELECT * FROM proyectos WHERE ruta = ?", (ruta,)).fetchone()


def proyectos(con):
    return con.execute("SELECT * FROM proyectos ORDER BY nombre").fetchall()


def proyecto(con, proyecto_id):
    return con.execute("SELECT * FROM proyectos WHERE id = ?", (proyecto_id,)).fetchone()


def cambiar_tests(con, proyecto_id, comando):
    with con:
        con.execute("UPDATE proyectos SET comando_tests = ? WHERE id = ?", (comando or None, proyecto_id))


# ---------- tareas ----------

def titulo_de(texto, largo=70):
    linea = next((l.strip() for l in texto.splitlines() if l.strip()), "Tarea")
    return linea if len(linea) <= largo else linea[:largo - 1].rstrip() + "…"


def crear(con, proyecto_id, texto, eleccion, sensible=False, tipo=None, modo=None):
    """`eleccion`: dict con clase, motivo, proveedor, modelo, esfuerzo, origen."""
    t = ahora()
    with con:
        cur = con.execute(
            "INSERT INTO tareas (proyecto_id, creada, actualizada, titulo, texto, clase, motivo, proveedor, "
            "modelo, esfuerzo, eleccion, sensible, estado, tipo, modo) VALUES (?,?,?,?,?,?,?,?,?,?,?,?, 'preparando', ?, ?)",
            (proyecto_id, t, t, titulo_de(texto), texto, eleccion.get("clase"), eleccion.get("motivo"),
             eleccion["proveedor"], eleccion["modelo"], eleccion["esfuerzo"], eleccion.get("origen", "weave"),
             int(bool(sensible)), tipo, modo))
    return cur.lastrowid


def seccion_de(t, ids_upgrades=(), ids_cine=()):
    """En qué pestaña del cliente vive la tarea: chat (solo texto), upgrades (proyectos de la
    automejora: núcleo y módulos), cine (proyectos de películas) o code (todo lo demás)."""
    if t["tipo"] == "chat":
        return "chat"
    if t["proyecto_id"] in set(ids_cine):
        return "cine"
    return "upgrades" if t["proyecto_id"] in set(ids_upgrades) else "code"


def tarea(con, tarea_id):
    return con.execute(
        "SELECT t.*, p.nombre AS proyecto, p.ruta AS proyecto_ruta, p.comando_tests "
        "FROM tareas t JOIN proyectos p ON p.id = t.proyecto_id WHERE t.id = ?", (tarea_id,)).fetchone()


def lista(con, limite=100, archivadas=False, q=None, proyecto_id=None, seccion=None, ids_upgrades=(), ids_cine=()):
    """Tareas más recientes primero. `archivadas` elige una lista u otra; `q` busca cada palabra en el
    título y en el nombre del proyecto. `seccion` (chat, code o upgrades) deja solo las de esa pestaña;
    `ids_upgrades` son los proyectos de la automejora."""
    donde = ["t.archivada IS NOT NULL" if archivadas else "t.archivada IS NULL"]
    args = []
    if seccion not in (None, "") and seccion not in SECCIONES:
        raise ValueError(f"Sección desconocida: {seccion}.")
    if seccion == "chat":
        donde.append("t.tipo = 'chat'")
    elif seccion == "cine":
        donde.append("COALESCE(t.tipo, '') != 'chat'")
        if ids_cine:
            donde.append(f"t.proyecto_id IN ({', '.join('?' for _ in ids_cine)})")
            args += [int(i) for i in ids_cine]
        else:
            donde.append("0")
    elif seccion in ("code", "upgrades"):
        donde.append("COALESCE(t.tipo, '') != 'chat'")
        if ids_cine:  # las películas tienen su pestaña: ni en code ni en upgrades
            donde.append(f"t.proyecto_id NOT IN ({', '.join('?' for _ in ids_cine)})")
            args += [int(i) for i in ids_cine]
        if ids_upgrades:  # sin proyectos de automejora, todo lo que no es chat es code
            marcas = ", ".join("?" for _ in ids_upgrades)
            donde.append(f"t.proyecto_id {'IN' if seccion == 'upgrades' else 'NOT IN'} ({marcas})")
            args += [int(i) for i in ids_upgrades]
        elif seccion == "upgrades":
            donde.append("0")
    if proyecto_id:
        donde.append("t.proyecto_id = ?")
        args.append(int(proyecto_id))
    for palabra in (q or "").split():
        like = "%" + palabra.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        donde.append("(t.titulo LIKE ? ESCAPE '\\' OR p.nombre LIKE ? ESCAPE '\\')")
        args += [like, like]
    return con.execute(
        "SELECT t.id, t.titulo, t.estado, t.clase, t.modelo, t.esfuerzo, t.eleccion, t.creada, t.actualizada, "
        "t.sesion_id, t.sesiones_previas, t.tests_ok, t.vueltas, t.proyecto_id, t.archivada, t.tipo, p.nombre AS proyecto "
        "FROM tareas t JOIN proyectos p ON p.id = t.proyecto_id WHERE " + " AND ".join(donde) +
        " ORDER BY " + ("t.archivada DESC, " if archivadas else "") + "t.id DESC LIMIT ?", (*args, limite)).fetchall()


def archivar(con, tarea_id, archivar=True):
    """Saca la tarea de la lista normal (o la devuelve). No toca su rama ni su carpeta.
    Una tarea que trabaja no se archiva."""
    t = con.execute("SELECT estado FROM tareas WHERE id = ?", (tarea_id,)).fetchone()
    if t is None:
        raise KeyError(tarea_id)
    if archivar and t["estado"] in ABIERTAS:
        raise ValueError("La tarea está trabajando: espera a que acabe o párala antes de archivarla.")
    with con:
        con.execute("UPDATE tareas SET archivada = ? WHERE id = ?", (ahora() if archivar else None, tarea_id))


def purgar_archivadas(con, dias=DIAS_ARCHIVO, ahora_utc=None):
    """Borra de la base las archivadas hace más de `dias` días y devuelve cuántas.

    Solo las que no dejan trabajo suelto: fusionadas o descartadas, o sin rama. Una archivada con rama
    sin fusionar se conserva (su rama sigue ahí). El gasto (tabla runs) no se toca."""
    corte = ((ahora_utc or datetime.now(timezone.utc)) - timedelta(days=dias)).isoformat(timespec="milliseconds")
    ids = [f["id"] for f in con.execute(
        "SELECT id FROM tareas WHERE archivada IS NOT NULL AND archivada < ? "
        "AND (estado IN ('fusionada', 'descartada') OR rama IS NULL)", (corte,))]
    with con:
        for i in ids:
            con.execute("DELETE FROM eventos WHERE tarea_id = ?", (i,))
            con.execute("DELETE FROM tareas WHERE id = ?", (i,))
    return len(ids)


def actualizar(con, tarea_id, **campos):
    if not campos:
        return
    campos["actualizada"] = ahora()
    with con:
        con.execute(f"UPDATE tareas SET {', '.join(f'{k} = ?' for k in campos)} WHERE id = ?",
                    (*campos.values(), tarea_id))


def pasar(con, tarea_id, de, a):
    """Cambia el estado solo si sigue siendo `de`. False si otro se adelantó: así dos órdenes a la vez
    (un doble clic, o la cola y el usuario) no lanzan dos vueltas de la misma tarea."""
    with con:
        cur = con.execute("UPDATE tareas SET estado = ?, error = NULL, actualizada = ? WHERE id = ? AND estado = ?",
                          (a, ahora(), tarea_id, de))
    return cur.rowcount == 1


def evento(con, tarea_id, tipo, texto=None, datos=None):
    with con:
        cur = con.execute("INSERT INTO eventos (tarea_id, ts, tipo, texto, datos) VALUES (?, ?, ?, ?, ?)",
                          (tarea_id, ahora(), tipo, texto,
                           json.dumps(datos, ensure_ascii=False) if datos is not None else None))
    return cur.lastrowid


def eventos(con, tarea_id, desde=0):
    filas = con.execute("SELECT id, ts, tipo, texto, datos FROM eventos WHERE tarea_id = ? AND id > ? "
                        "ORDER BY id", (tarea_id, desde)).fetchall()
    return [dict(f, datos=json.loads(f["datos"]) if f["datos"] else None) for f in filas]


_SIN_COSTE = {"coste_usd": 0.0, "llamadas": 0, "sin_precio": 0, "tokens": 0, "ultima_llamada": None}
_LOTE = 400   # sesiones por consulta: lejos del tope de parámetros de SQLite


def costes(con, filas):
    """{id de tarea: {coste_usd, llamadas, sin_precio, tokens, ultima_llamada}} de varias tareas a
    la vez. Una consulta por cada _LOTE sesiones, en vez de dos por tarea: la lista del cliente se
    pide cada segundo mientras algo trabaja."""
    out = {t["id"]: dict(_SIN_COSTE) for t in filas}
    de = {}   # sesión → tareas que la tienen
    for t in filas:
        for s in sesiones(t):
            de.setdefault(s, set()).add(t["id"])
    ids, vistos = list(de), set()
    for i in range(0, len(ids), _LOTE):
        lote = ids[i:i + _LOTE]
        marcas = ", ".join("?" for _ in lote)
        for f in con.execute(
                "SELECT sesion_id, sesion_madre, COALESCE(SUM(coste_usd), 0), COUNT(*), SUM(coste_usd IS NULL), "
                "COALESCE(SUM(COALESCE(tokens_entrada, 0) + COALESCE(tokens_cache_lect, 0) "
                "+ COALESCE(tokens_cache_escr_5m, 0) + COALESCE(tokens_cache_escr_1h, 0) "
                "+ COALESCE(tokens_salida, 0)), 0), MAX(ts_utc) FROM runs "
                f"WHERE sesion_id IN ({marcas}) OR sesion_madre IN ({marcas}) GROUP BY sesion_id, sesion_madre",
                (*lote, *lote)):
            # cada fila es el total de un par (sesión, madre): si otro lote ya lo trajo por la otra
            # columna, no se suma dos veces
            if (f[0], f[1]) in vistos:
                continue
            vistos.add((f[0], f[1]))
            # una llamada es de la tarea dueña de su sesión o de su sesión madre (los subagentes)
            for tid in de.get(f[0], set()) | de.get(f[1], set()):
                o = out[tid]
                o["coste_usd"] += f[2]
                o["llamadas"] += f[3]
                o["sin_precio"] += f[4] or 0
                o["tokens"] += f[5]
                if f[6] and (o["ultima_llamada"] is None or f[6] > o["ultima_llamada"]):
                    o["ultima_llamada"] = f[6]
    return out


def coste(con, sesion_ids):
    """Coste estimado de una o varias sesiones de Hermes (y sus subagentes), según el registro."""
    ids = [s for s in ([sesion_ids] if isinstance(sesion_ids, str) else (sesion_ids or [])) if s]
    if not ids:
        return {"coste_usd": 0.0, "llamadas": 0, "sin_precio": 0, "tokens": 0}
    marcas = ", ".join("?" for _ in ids)
    f = con.execute("SELECT COALESCE(SUM(coste_usd), 0), COUNT(*), SUM(coste_usd IS NULL), "
                    "COALESCE(SUM(COALESCE(tokens_entrada, 0) + COALESCE(tokens_cache_lect, 0) "
                    "+ COALESCE(tokens_cache_escr_5m, 0) + COALESCE(tokens_cache_escr_1h, 0) "
                    "+ COALESCE(tokens_salida, 0)), 0) FROM runs "
                    f"WHERE sesion_id IN ({marcas}) OR sesion_madre IN ({marcas})", (*ids, *ids)).fetchone()
    return {"coste_usd": f[0], "llamadas": f[1], "sin_precio": f[2] or 0, "tokens": f[3]}
