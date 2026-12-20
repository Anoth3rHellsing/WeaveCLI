"""Registro de llamadas en data/weave.db (SQLite, librería estándar)."""

import sqlite3
import threading
import time
from pathlib import Path

RUTA_DB = Path(__file__).resolve().parent.parent / "data" / "weave.db"

# Cambios respecto al esquema inicial de PLAN.md: la escritura de caché se
# separa en 5 min y 1 h (cuestan distinto), y se añaden sesion_id,
# api_request_id (único, para no contar dos veces), version_hermes y
# finish_reason.
ESQUEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id                   INTEGER PRIMARY KEY,
  ts_utc               TEXT NOT NULL,
  proyecto             TEXT NOT NULL,
  tarjeta              TEXT,
  clase_tarea          TEXT NOT NULL,
  proveedor            TEXT NOT NULL,
  modelo               TEXT NOT NULL,
  esfuerzo             TEXT,
  tokens_entrada       INTEGER,
  tokens_cache_escr_5m INTEGER,
  tokens_cache_escr_1h INTEGER,
  tokens_cache_lect    INTEGER,
  tokens_salida        INTEGER,
  tokens_razon         INTEGER,
  coste_usd            REAL,
  version_precios      TEXT,
  hora_pico            INTEGER,
  tests_ok             INTEGER,
  reintentos           INTEGER DEFAULT 0,
  escalada_de          INTEGER REFERENCES runs(id),
  eleccion_sombra      TEXT,
  duracion_s           REAL,
  sensible             INTEGER DEFAULT 0,
  sesion_id            TEXT,
  api_request_id       TEXT UNIQUE,
  version_hermes       TEXT,
  finish_reason        TEXT
);
CREATE INDEX IF NOT EXISTS runs_ts ON runs(ts_utc);
CREATE INDEX IF NOT EXISTS runs_sesion ON runs(sesion_id);

CREATE TABLE IF NOT EXISTS saldos (
  id           INTEGER PRIMARY KEY,
  ts_utc       TEXT NOT NULL,
  proveedor    TEXT NOT NULL,
  moneda       TEXT NOT NULL,
  total        REAL NOT NULL
);

-- Sesiones de Hermes que Weave ha parado: el plugin, dentro del gateway, les bloquea
-- todas las herramientas (weave/vida.py).
CREATE TABLE IF NOT EXISTS paradas (
  sesion_id    TEXT PRIMARY KEY,
  ts_utc       TEXT NOT NULL,
  motivo       TEXT
);
-- Lo que el usuario autorizó a mano para un proyecto sensible (weave/autorizacion.py).
-- Revocar no borra: pone hasta_utc.
CREATE TABLE IF NOT EXISTS autorizaciones (
  id           INTEGER PRIMARY KEY,
  ruta         TEXT NOT NULL,
  proyecto     TEXT NOT NULL,
  proveedor    TEXT NOT NULL,
  desde_utc    TEXT NOT NULL,
  hasta_utc    TEXT
);
"""

# Columnas añadidas después de crear la tabla (fase 2). conectar() las agrega
# a una base existente con ALTER TABLE.
NUEVAS = {
    "turno_id": "TEXT",       # turno de Hermes: una tarea del usuario
    "tarea_aux": "TEXT",      # aux_task de Hermes si es una llamada auxiliar
    "motivo_clase": "TEXT",   # palabra clave que decidió la clase
    "coste_sombra": "REAL",   # coste de eleccion_sombra con los mismos tokens
    "sesion_madre": "TEXT",   # si es un subagente: la sesión que lo lanzó
}

COLUMNAS = (
    "ts_utc", "proyecto", "tarjeta", "clase_tarea", "proveedor", "modelo",
    "esfuerzo", "tokens_entrada", "tokens_cache_escr_5m", "tokens_cache_escr_1h",
    "tokens_cache_lect", "tokens_salida", "tokens_razon", "coste_usd",
    "version_precios", "hora_pico", "tests_ok", "reintentos", "escalada_de",
    "eleccion_sombra", "duracion_s", "sensible", "sesion_id", "api_request_id",
    "version_hermes", "finish_reason", *NUEVAS,
)


_PREPARADAS = set()  # bases cuyo esquema ya se preparó en este proceso
_CERROJO = threading.Lock()


def _con_espera(con, intentos=20):
    """Ejecuta `f(con)` reintentando si la base está ocupada: hay que hacerlo a mano
    para el modo WAL y el DDL, que no siempre respetan el busy_timeout."""
    def hacer(f):
        for i in range(intentos):
            try:
                return f()
            except sqlite3.OperationalError as e:
                if "locked" not in str(e) and "busy" not in str(e):
                    raise
                time.sleep(0.05 * (i + 1))
        return f()
    return hacer


def conectar(ruta=RUTA_DB):
    """Conexión a la base. La usan a la vez el servidor, la tarea y el plugin dentro
    de Hermes: el modo WAL y el esquema se preparan una sola vez por proceso (hacerlo
    en cada conexión pedía bloqueos de escritura y acababa en 'database is locked')."""
    memoria = str(ruta) == ":memory:"
    if not memoria:
        Path(ruta).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(ruta), timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout = 15000")
    clave = None if memoria else str(Path(ruta).resolve())
    if clave in _PREPARADAS:
        return con
    hacer = _con_espera(con)
    with _CERROJO:
        if not memoria and hacer(lambda: con.execute("PRAGMA journal_mode").fetchone()[0]).lower() != "wal":
            hacer(lambda: con.execute("PRAGMA journal_mode=WAL"))
        hacer(lambda: con.executescript(ESQUEMA))
        existentes = {r[1] for r in con.execute("PRAGMA table_info(runs)")}

        def migrar():
            with con:
                for col, tipo in NUEVAS.items():
                    if col not in existentes:
                        con.execute(f"ALTER TABLE runs ADD COLUMN {col} {tipo}")
                con.execute("CREATE INDEX IF NOT EXISTS runs_turno ON runs(turno_id)")
                # el coste de una tarea suma también lo de sus subagentes: sin este índice, cada
                # consulta recorría la tabla entera
                con.execute("CREATE INDEX IF NOT EXISTS runs_madre ON runs(sesion_madre)")
        hacer(migrar)
        if clave:
            _PREPARADAS.add(clave)
    return con


_ANCLAS = {}


def ancla(ruta=RUTA_DB):
    """Deja una conexión abierta mientras viva el proceso (el servidor, el gateway).

    Sin ninguna conexión abierta, SQLite borra el WAL al cerrar la última y lo recrea al
    abrir la siguiente. En este equipo eso tarda a veces segundos (medido: abrir pasó de
    2,5 ms a 2,7 s de mediana, con picos de 9 s y «database is locked»), y el cliente
    abre una conexión por petición. Con una conexión siempre abierta el WAL persiste."""
    clave = str(Path(ruta).resolve())
    with _CERROJO:
        if clave in _ANCLAS:
            return _ANCLAS[clave]
    con = conectar(ruta)
    try:
        con.execute("SELECT COUNT(*) FROM saldos").fetchone()  # una lectura: abre el WAL de verdad
    except sqlite3.OperationalError:
        pass
    with _CERROJO:
        _ANCLAS.setdefault(clave, con)
    return _ANCLAS[clave]


def insertar(con, fila):
    """Inserta una llamada. Devuelve True si era nueva (api_request_id único)."""
    desconocidas = set(fila) - set(COLUMNAS)
    if desconocidas:
        raise KeyError(f"columnas desconocidas: {sorted(desconocidas)}")
    cols = [c for c in COLUMNAS if c in fila]
    sql = (f"INSERT OR IGNORE INTO runs ({', '.join(cols)}) "
           f"VALUES ({', '.join('?' for _ in cols)})")
    with con:
        cur = con.execute(sql, [fila[c] for c in cols])
    return cur.rowcount == 1


def gasto(con, desde_utc, hasta_utc=None):
    """Gasto por proyecto y modelo entre dos instantes ISO-8601 UTC."""
    hasta_utc = hasta_utc or "9999"
    return con.execute(
        """SELECT proyecto, proveedor, modelo,
                  COUNT(*) AS llamadas,
                  SUM(COALESCE(tokens_entrada, 0) + COALESCE(tokens_cache_lect, 0)
                      + COALESCE(tokens_cache_escr_5m, 0) + COALESCE(tokens_cache_escr_1h, 0))
                      AS tokens_entrada,
                  SUM(COALESCE(tokens_salida, 0)) AS tokens_salida,
                  SUM(coste_usd) AS coste_usd,
                  SUM(coste_usd IS NULL) AS sin_precio
           FROM runs WHERE ts_utc >= ? AND ts_utc < ?
           GROUP BY proyecto, proveedor, modelo
           ORDER BY coste_usd DESC""",
        (desde_utc, hasta_utc),
    ).fetchall()


def gasto_por_dia(con, desde_utc, hasta_utc=None):
    """Gasto por día (hora local de este equipo), proyecto y modelo entre dos instantes ISO-8601 UTC."""
    return con.execute(
        """SELECT date(substr(ts_utc, 1, 19), 'localtime') AS dia, proyecto, proveedor, modelo,
                  COUNT(*) AS llamadas,
                  SUM(COALESCE(tokens_entrada, 0) + COALESCE(tokens_cache_lect, 0)
                      + COALESCE(tokens_cache_escr_5m, 0) + COALESCE(tokens_cache_escr_1h, 0))
                      AS tokens_entrada,
                  SUM(COALESCE(tokens_salida, 0)) AS tokens_salida,
                  SUM(coste_usd) AS coste_usd,
                  SUM(coste_usd IS NULL) AS sin_precio
           FROM runs WHERE ts_utc >= ? AND ts_utc < ?
           GROUP BY dia, proyecto, proveedor, modelo
           ORDER BY dia, coste_usd DESC""",
        (desde_utc, hasta_utc or "9999"),
    ).fetchall()


def _excluir(proyectos):
    proyectos = list(proyectos or ())
    if not proyectos:
        return "", []
    return f" AND proyecto NOT IN ({', '.join('?' for _ in proyectos)})", proyectos


def sombra_por_clase(con, desde_utc, hasta_utc=None, excluir=()):
    """Gasto real contra gasto sombra por clase, solo filas con las dos cifras."""
    filtro, args = _excluir(excluir)
    return con.execute(
        """SELECT clase_tarea,
                  -- los turnos de subagentes son parte de la tarea de su madre
                  COUNT(DISTINCT CASE WHEN sesion_madre IS NULL THEN turno_id END) AS tareas,
                  COUNT(*) AS llamadas,
                  SUM(coste_usd) AS real,
                  SUM(coste_sombra) AS sombra,
                  GROUP_CONCAT(DISTINCT eleccion_sombra) AS elecciones
           FROM runs
           WHERE ts_utc >= ? AND ts_utc < ?
             AND coste_usd IS NOT NULL AND coste_sombra IS NOT NULL""" + filtro + """
           GROUP BY clase_tarea ORDER BY real DESC""",
        (desde_utc, hasta_utc or "9999", *args),
    ).fetchall()


def sin_sombra(con, desde_utc, hasta_utc=None, excluir=()):
    """(llamadas, coste) que quedan fuera del informe sombra."""
    filtro, args = _excluir(excluir)
    f = con.execute(
        "SELECT COUNT(*), COALESCE(SUM(coste_usd), 0) FROM runs WHERE ts_utc >= ? AND ts_utc < ? "
        "AND (coste_usd IS NULL OR coste_sombra IS NULL)" + filtro,
        (desde_utc, hasta_utc or "9999", *args)).fetchone()
    return f[0], f[1]


def reclasificar(con, proyecto, clase, sombra):
    """Corrige a mano la clase de las llamadas principales de un proyecto y
    recalcula su sombra con los tokens guardados. `sombra(clase, usage, ts,
    sensible)` devuelve {eleccion, coste_usd}. Devuelve cuántas filas cambió."""
    from datetime import datetime
    filas = con.execute(
        "SELECT id, ts_utc, tokens_entrada, tokens_cache_lect, tokens_cache_escr_5m, "
        "tokens_cache_escr_1h, tokens_salida, sensible FROM runs "
        "WHERE proyecto = ? AND tarea_aux IS NULL", (proyecto,)).fetchall()
    with con:
        for f in filas:
            escr_5m, escr_1h = f["tokens_cache_escr_5m"] or 0, f["tokens_cache_escr_1h"] or 0
            usage = {"input_tokens": f["tokens_entrada"] or 0, "cache_read_tokens": f["tokens_cache_lect"] or 0,
                     "cache_write_tokens": escr_5m + escr_1h,
                     "cache_write_by_ttl": [["5m", escr_5m], ["1h", escr_1h]],
                     "output_tokens": f["tokens_salida"] or 0}
            s = sombra(clase, usage, datetime.fromisoformat(f["ts_utc"]), bool(f["sensible"]))
            con.execute("UPDATE runs SET clase_tarea = ?, motivo_clase = 'manual', eleccion_sombra = ?, "
                        "coste_sombra = ? WHERE id = ?", (clase, s["eleccion"], s["coste_usd"], f["id"]))
    return len(filas)


def anotar_tests(con, sesion_id, ok):
    """Los tests de la tarea acaban de correr: lo apunta en las llamadas de esa sesión (y de sus
    subagentes) que aún no tenían resultado. Devuelve cuántas cambió."""
    with con:
        return con.execute("UPDATE runs SET tests_ok = ? WHERE (sesion_id = ? OR sesion_madre = ?) AND tests_ok IS NULL",
                           (int(bool(ok)), sesion_id, sesion_id)).rowcount


def anotar_escalada(con, sesion_nueva, sesion_anterior):
    """Una escalada por tests: las llamadas de la sesión nueva apuntan, en `escalada_de`, a la
    última llamada de la sesión que falló. Devuelve cuántas cambió (0 si aquella no dejó ninguna)."""
    f = con.execute("SELECT MAX(id) FROM runs WHERE sesion_id = ?", (sesion_anterior,)).fetchone()
    if not f or f[0] is None:
        return 0
    with con:
        return con.execute("UPDATE runs SET escalada_de = ? WHERE sesion_id = ? AND escalada_de IS NULL",
                           (f[0], sesion_nueva)).rowcount


# Los únicos permitidos para proyectos .weave-sensible sin autorización a mano. Gemini (la API con
# clave, no OpenRouter ni Vertex) entró por decisión del usuario el 20-12-2026. Ojo: con la cuota
# gratuita de la API de Gemini, Google usa lo que recibe para mejorar sus productos
# (https://aistudio.google.com/docs/terms); con facturación activa, no.
PROVEEDORES_SENSIBLES = ("anthropic", "gemini")


def fugas_sensibles(con, desde_utc, hasta_utc=None):
    """Llamadas de proyectos sensibles que salieron a otro proveedor (principal o auxiliar) sin
    que el usuario lo tuviera autorizado en ese momento para ese proyecto."""
    marcas = ", ".join("?" for _ in PROVEEDORES_SENSIBLES)
    return con.execute(
        f"""SELECT proyecto, proveedor, modelo, COALESCE(tarea_aux, 'principal') AS tarea,
                   COUNT(*) AS llamadas, MIN(ts_utc) AS primera, MAX(ts_utc) AS ultima
            FROM runs WHERE sensible = 1 AND proveedor NOT IN ({marcas})
              AND ts_utc >= ? AND ts_utc < ?
              AND NOT EXISTS (SELECT 1 FROM autorizaciones a WHERE a.proyecto = runs.proyecto
                              AND a.proveedor = runs.proveedor AND a.desde_utc <= runs.ts_utc
                              AND (a.hasta_utc IS NULL OR runs.ts_utc < a.hasta_utc))
            GROUP BY proyecto, proveedor, modelo, tarea ORDER BY ultima DESC""",
        (*PROVEEDORES_SENSIBLES, desde_utc, hasta_utc or "9999"),
    ).fetchall()


def gasto_proveedor(con, proveedor, desde_utc, hasta_utc=None):
    fila = con.execute(
        "SELECT COALESCE(SUM(coste_usd), 0), COUNT(*) FROM runs "
        "WHERE proveedor = ? AND ts_utc >= ? AND ts_utc < ?",
        (proveedor, desde_utc, hasta_utc or "9999"),
    ).fetchone()
    return fila[0], fila[1]


def guardar_saldo(con, ts_utc, proveedor, moneda, total):
    with con:
        con.execute("INSERT INTO saldos (ts_utc, proveedor, moneda, total) VALUES (?, ?, ?, ?)",
                    (ts_utc, proveedor, moneda, total))


def ultimo_saldo(con, proveedor, moneda):
    return con.execute(
        "SELECT ts_utc, total FROM saldos WHERE proveedor = ? AND moneda = ? "
        "ORDER BY ts_utc DESC, id DESC LIMIT 1", (proveedor, moneda)).fetchone()


def base_cuadre(con, proveedor, moneda):
    """Lectura desde la que se cuadra: la primera tras la última recarga.

    Comparar con la base, y no con la lectura anterior, absorbe el retraso
    con el que DeepSeek descuenta el saldo.
    """
    base, previo = None, None
    for f in con.execute("SELECT ts_utc, total FROM saldos WHERE proveedor = ? AND moneda = ? "
                         "ORDER BY ts_utc, id", (proveedor, moneda)):
        if base is None or f["total"] > previo["total"]:
            base = f
        previo = f
    return base
