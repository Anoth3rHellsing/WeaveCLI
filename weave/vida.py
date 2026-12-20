"""Saber si una vuelta de Hermes sigue viva, y pararla de verdad.

El cliente `hermes chat` que lanza Weave solo es una ventana: la vuelta corre dentro
del gateway. Si el cliente muere o pierde la conexión («Gateway disconnected; turn
outcome is unknown»), el gateway deja que la vuelta siga hasta el final. Caso real
(tarea 8): Weave la dio por muerta, siguió 23 minutos gastando, y una segunda sesión
escribió en la misma carpeta.

Dos piezas, sin tocar el núcleo de Hermes:

- `vuelta_viva`: lee (solo lectura) la tabla `session_admissions` del state.db de
  Hermes: una fila `started` de la época actual del gateway, o `queued`, es una vuelta
  en curso. Es un detalle interno de Hermes 0.23: si cambia, la respuesta es None
  («no se sabe») y Weave no bloquea por ello.
- La marca de parada, en la tabla `paradas` de data/weave.db: el hook `pre_tool_call`
  del plugin de Weave, que corre dentro del gateway, bloquea todas las herramientas de
  una sesión marcada. La vuelta se queda sin nada que hacer y termina. No la corta a
  media respuesta: actúa en su siguiente herramienta.
"""

import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

from weave import proyecto as _proyecto
from weave import registro as _registro

MENSAJE_PARADA = ("Weave paró esta tarea (lo pidió el usuario o se perdió la conexión). No uses más herramientas: "
                  "termina ahora mismo con una frase que diga en qué punto lo dejas. No reintentes.")


def vuelta_viva(sesion_id, state_db=None):
    """True si la sesión tiene una vuelta en curso o en cola dentro del gateway de Hermes;
    False si no; None si no se puede saber (sin state.db, esquema distinto, base ocupada)."""
    if not sesion_id:
        return False
    try:
        return bool(admisiones_vivas(sesion_id, state_db))
    except sqlite3.Error:
        return None


def admisiones_vivas(sesion_id, state_db=None):
    """[(admission_id, estado)] de las vueltas de la sesión que corren o esperan en el gateway.
    Lanza sqlite3.Error si el state.db de Hermes no se puede leer."""
    ruta = Path(state_db) if state_db else _proyecto.ruta_state_db()
    con = sqlite3.connect(f"{ruta.resolve().as_uri()}?mode=ro", uri=True, timeout=3)
    try:
        epoca = con.execute("SELECT epoch FROM runtime_epoch").fetchone()
        filas = con.execute("SELECT admission_id, status, owner_epoch FROM session_admissions "
                            "WHERE target_session_id = ? AND status IN ('queued', 'started') ORDER BY seq",
                            (sesion_id,)).fetchall()
    finally:
        con.close()
    # una `started` de otra época es de un gateway que ya no existe: no corre
    return [(admision, estado) for admision, estado, dueno in filas
            if estado == "queued" or epoca is None or dueno == epoca[0]]


def esperar_fin(sesion_id, segundos, state_db=None, paso=1.0):
    """Espera a que la vuelta de la sesión deje de estar viva. Devuelve True si terminó (o no
    se puede saber), False si sigue viva al agotar el tiempo."""
    fin = time.monotonic() + segundos
    while vuelta_viva(sesion_id, state_db) is True:
        if time.monotonic() >= fin:
            return False
        time.sleep(paso)
    return True


def _db(ruta_db):
    return ruta_db or _registro.RUTA_DB


def marcar_parada(sesion_id, ruta_db=None, motivo=None):
    """Desde ahora el plugin bloquea todas las herramientas de esa sesión."""
    if not sesion_id:
        return
    con = _registro.conectar(_db(ruta_db))
    try:
        with con:
            con.execute("INSERT OR REPLACE INTO paradas (sesion_id, ts_utc, motivo) VALUES (?, ?, ?)",
                        (sesion_id, datetime.now(timezone.utc).isoformat(timespec="seconds"), motivo))
    finally:
        con.close()


def quitar_parada(sesion_id, ruta_db=None):
    """La sesión vuelve a poder usar herramientas (el usuario la continúa)."""
    if not sesion_id:
        return
    con = _registro.conectar(_db(ruta_db))
    try:
        with con:
            con.execute("DELETE FROM paradas WHERE sesion_id = ?", (sesion_id,))
    finally:
        con.close()


def parada(sesion_id, ruta_db=None):
    """True si Weave paró esa sesión. La llama el plugin en cada herramienta: rápida, solo
    lectura, y ante cualquier fallo responde False (no bloquea)."""
    if not sesion_id:
        return False
    try:
        con = sqlite3.connect(f"{Path(_db(ruta_db)).resolve().as_uri()}?mode=ro", uri=True, timeout=1)
        try:
            return con.execute("SELECT 1 FROM paradas WHERE sesion_id = ?", (sesion_id,)).fetchone() is not None
        finally:
            con.close()
    except sqlite3.Error:
        return False
