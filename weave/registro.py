"""Registro de llamadas en data/weave.db (SQLite, librería estándar)."""

import sqlite3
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
"""

COLUMNAS = (
    "ts_utc", "proyecto", "tarjeta", "clase_tarea", "proveedor", "modelo",
    "esfuerzo", "tokens_entrada", "tokens_cache_escr_5m", "tokens_cache_escr_1h",
    "tokens_cache_lect", "tokens_salida", "tokens_razon", "coste_usd",
    "version_precios", "hora_pico", "tests_ok", "reintentos", "escalada_de",
    "eleccion_sombra", "duracion_s", "sensible", "sesion_id", "api_request_id",
    "version_hermes", "finish_reason",
)


def conectar(ruta=RUTA_DB):
    if str(ruta) != ":memory:":
        Path(ruta).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(ruta), timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(ESQUEMA)
    return con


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
