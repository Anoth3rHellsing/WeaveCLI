"""Proyectos, tareas y eventos del cliente, en data/weave.db.

Una tarea es un encargo del usuario sobre un proyecto. Trabaja en su rama
paralela y acaba fusionada o descartada. Sus eventos (lo que dice el usuario,
lo que hace y escribe el agente) se guardan para poder verlos en vivo y
volver a ellos después.

Estados: preparando → trabajando → lista | error | parada → (otra vuelta con
un mensaje nuevo) → fusionada | descartada.
"""

import json
from datetime import datetime, timezone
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
"""

ABIERTAS = ("preparando", "trabajando")
CERRADAS = ("fusionada", "descartada")


def ahora():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def conectar(ruta=None):
    con = _registro.conectar(ruta or _registro.RUTA_DB)
    con.executescript(ESQUEMA)
    return con


# ---------- proyectos ----------

def alta_proyecto(con, ruta, comando_tests=None):
    ruta = str(Path(ruta).resolve())
    with con:
        con.execute("INSERT INTO proyectos (ruta, nombre, comando_tests, creado) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(ruta) DO UPDATE SET comando_tests = excluded.comando_tests",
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


def crear(con, proyecto_id, texto, eleccion, sensible=False):
    """`eleccion`: dict con clase, motivo, proveedor, modelo, esfuerzo, origen."""
    t = ahora()
    with con:
        cur = con.execute(
            "INSERT INTO tareas (proyecto_id, creada, actualizada, titulo, texto, clase, motivo, proveedor, "
            "modelo, esfuerzo, eleccion, sensible, estado) VALUES (?,?,?,?,?,?,?,?,?,?,?,?, 'preparando')",
            (proyecto_id, t, t, titulo_de(texto), texto, eleccion.get("clase"), eleccion.get("motivo"),
             eleccion["proveedor"], eleccion["modelo"], eleccion["esfuerzo"], eleccion.get("origen", "weave"),
             int(bool(sensible))))
    return cur.lastrowid


def tarea(con, tarea_id):
    return con.execute(
        "SELECT t.*, p.nombre AS proyecto, p.ruta AS proyecto_ruta, p.comando_tests "
        "FROM tareas t JOIN proyectos p ON p.id = t.proyecto_id WHERE t.id = ?", (tarea_id,)).fetchone()


def lista(con, limite=100):
    return con.execute(
        "SELECT t.id, t.titulo, t.estado, t.clase, t.modelo, t.esfuerzo, t.eleccion, t.creada, t.actualizada, "
        "t.sesion_id, t.tests_ok, t.vueltas, p.nombre AS proyecto FROM tareas t "
        "JOIN proyectos p ON p.id = t.proyecto_id ORDER BY t.id DESC LIMIT ?", (limite,)).fetchall()


def actualizar(con, tarea_id, **campos):
    if not campos:
        return
    campos["actualizada"] = ahora()
    with con:
        con.execute(f"UPDATE tareas SET {', '.join(f'{k} = ?' for k in campos)} WHERE id = ?",
                    (*campos.values(), tarea_id))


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


def coste(con, sesion_id):
    """Coste estimado de la sesión de Hermes y de sus subagentes, según el registro."""
    if not sesion_id:
        return {"coste_usd": 0.0, "llamadas": 0, "sin_precio": 0, "tokens": 0}
    f = con.execute("SELECT COALESCE(SUM(coste_usd), 0), COUNT(*), SUM(coste_usd IS NULL), "
                    "COALESCE(SUM(COALESCE(tokens_entrada, 0) + COALESCE(tokens_cache_lect, 0) "
                    "+ COALESCE(tokens_cache_escr_5m, 0) + COALESCE(tokens_cache_escr_1h, 0) "
                    "+ COALESCE(tokens_salida, 0)), 0) FROM runs "
                    "WHERE sesion_id = ? OR sesion_madre = ?", (sesion_id, sesion_id)).fetchone()
    return {"coste_usd": f[0], "llamadas": f[1], "sin_precio": f[2] or 0, "tokens": f[3]}
