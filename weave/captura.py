"""Convierte un evento post_api_request de Hermes en una fila de `runs`.

Lo usa el plugin (weave/hermes_plugin). Separado del plugin para poder
probarlo sin Hermes.
"""

import logging
from datetime import datetime, timezone

from weave import coste as _coste
from weave import precios as _precios
from weave import proyecto as _proyecto
from weave import registro as _registro

log = logging.getLogger("weave")

CLASE_SIN_CLASIFICAR = "sin_clasificar"  # el clasificador llega en la fase 2


def _ts(evento):
    marca = evento.get("ended_at") or evento.get("started_at")
    if isinstance(marca, (int, float)):
        return datetime.fromtimestamp(marca, timezone.utc)
    return datetime.now(timezone.utc)


def fila(evento, datos_precios, proyecto=_proyecto.DESCONOCIDO, sensible=False,
         version_hermes=None):
    usage = evento.get("usage") or {}
    proveedor = (evento.get("provider") or "").lower() or "desconocido"
    modelo = evento.get("response_model") or evento.get("model") or "desconocido"
    ts = _ts(evento)
    c = _coste.coste(datos_precios, proveedor, modelo, usage, ts)
    duracion = evento.get("api_duration")
    return {
        "ts_utc": ts.isoformat(timespec="milliseconds"),
        "proyecto": proyecto,
        "clase_tarea": CLASE_SIN_CLASIFICAR,
        "proveedor": proveedor,
        "modelo": modelo,
        "tokens_entrada": usage.get("input_tokens"),
        "tokens_cache_escr_5m": c["escr_5m"],
        "tokens_cache_escr_1h": c["escr_1h"],
        "tokens_cache_lect": usage.get("cache_read_tokens"),
        "tokens_salida": usage.get("output_tokens"),
        "tokens_razon": usage.get("reasoning_tokens"),
        "coste_usd": c["coste_usd"],
        "version_precios": str(datos_precios.get("version")),
        "hora_pico": int(c["hora_pico"]),
        "duracion_s": float(duracion) if duracion is not None else None,
        "sensible": int(bool(sensible)),
        "sesion_id": evento.get("session_id"),
        "api_request_id": evento.get("api_request_id"),
        "version_hermes": version_hermes,
        "finish_reason": evento.get("finish_reason"),
    }


class Capturador:
    """Estado de larga vida del plugin: precios en caché, proyecto por sesión."""

    def __init__(self, ruta_db=None, ruta_precios=None, state_db=None, version_hermes=None):
        self.ruta_db = ruta_db or _registro.RUTA_DB
        self.ruta_precios = ruta_precios or _precios.RUTA
        self.state_db = state_db
        self.version_hermes = version_hermes
        self._precios = None
        self._mtime = None
        self._sesiones = {}
        self._avisado = False

    def precios(self):
        from pathlib import Path
        mtime = Path(self.ruta_precios).stat().st_mtime
        if self._precios is None or mtime != self._mtime:
            self._precios, self._mtime = _precios.leer(self.ruta_precios), mtime
        dias = _precios.dias_sin_verificar(self._precios)
        if dias > 30 and not self._avisado:
            log.warning("weave: precios.yaml lleva %d días sin verificarse", dias)
            self._avisado = True
        return self._precios

    def proyecto(self, session_id):
        if session_id not in self._sesiones:
            carpeta = _proyecto.carpeta_de_sesion(session_id, self.state_db)
            if carpeta is None:
                return _proyecto.DESCONOCIDO, False  # sin caché: la sesión puede aparecer luego
            self._sesiones[session_id] = _proyecto.describir(carpeta)
        return self._sesiones[session_id]

    def registrar(self, evento):
        nombre, sensible = self.proyecto(evento.get("session_id"))
        f = fila(evento, self.precios(), nombre, sensible, self.version_hermes)
        con = _registro.conectar(self.ruta_db)
        try:
            return _registro.insertar(con, f)
        finally:
            con.close()
