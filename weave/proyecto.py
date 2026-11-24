"""A qué proyecto pertenece una sesión de Hermes, y si está marcado sensible.

El hook post_api_request no trae la carpeta de trabajo, pero el state.db de
Hermes guarda `cwd` y `git_repo_root` por sesión. Se lee en modo solo lectura.

Marca `sensible`: un archivo `.weave-sensible` en la raíz del proyecto (la del
repo git, o la carpeta de trabajo si no hay repo). Weave solo la registra en
esta fase; el bloqueo de DeepSeek llega en la fase 3.
"""

import os
import sqlite3
from pathlib import Path

MARCA_SENSIBLE = ".weave-sensible"
DESCONOCIDO = "desconocido"


def ruta_state_db():
    home = os.environ.get("HERMES_HOME")
    if home:
        return Path(home) / "state.db"
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", "")) / "hermes" / "state.db"
    return Path.home() / ".hermes" / "state.db"


def carpeta_de_sesion(session_id, state_db=None):
    """Raíz del proyecto de la sesión (git_repo_root o cwd), o None."""
    state_db = Path(state_db or ruta_state_db())
    if not session_id or not state_db.exists():
        return None
    con = sqlite3.connect(f"file:{state_db.as_posix()}?mode=ro", uri=True, timeout=5)
    try:
        fila = con.execute(
            "SELECT git_repo_root, cwd FROM sessions WHERE id = ?", (session_id,)
        ).fetchone()
    finally:
        con.close()
    if not fila:
        return None
    return fila[0] or fila[1] or None


def describir(carpeta):
    """(nombre_proyecto, sensible) a partir de la carpeta raíz."""
    if not carpeta:
        return DESCONOCIDO, False
    ruta = Path(carpeta)
    return (ruta.name or str(ruta)), (ruta / MARCA_SENSIBLE).exists()
