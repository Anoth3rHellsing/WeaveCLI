"""Convierte los eventos de Hermes en filas de `runs`.

Lo usa el plugin (weave/hermes_plugin). Separado del plugin para poder
probarlo sin Hermes.

- pre_llm_call (una vez por turno): clasifica el mensaje del usuario y guarda
  la clase en memoria por turn_id. No devuelve nada: si devolviera algo,
  Hermes lo metería en el prompt y rompería la caché.
- post_api_request y post_auxiliary_call: una fila por llamada, con la clase
  de su turno y la elección sombra.
"""

import logging
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path

from weave import coste as _coste
from weave import enrutado as _enrutado
from weave import precios as _precios
from weave import proyecto as _proyecto
from weave import registro as _registro

log = logging.getLogger("weave")

CLASE_SIN_CLASIFICAR = "sin_clasificar"
MAX_TURNOS = 5000


def _ts(evento):
    marca = evento.get("ended_at") or evento.get("started_at")
    if isinstance(marca, (int, float)):
        return datetime.fromtimestamp(marca, timezone.utc)
    return datetime.now(timezone.utc)


# Marcas con las que Hermes envuelve una invocación /skill (session_rules/turns.py,
# v0.23.4). Si el usuario invoca una skill, user_message lleva TODO el texto de la
# skill delante de su instrucción, y clasificar eso clasificaría la skill.
_SKILL_PREFIJO = "[IMPORTANT: The user has invoked the "
_SKILL_MARCA = "The full skill content is loaded below.]"
_SKILL_INSTRUCCION = "The user has provided the following instruction alongside the skill invocation: "
_SKILL_NOTA = "\n\n[Runtime note:"


def instruccion_de_skill(texto):
    """Versión de respaldo del extractor de Hermes: la instrucción del usuario
    dentro de una invocación /skill; el texto tal cual si no es una; "" si es
    una invocación sin instrucción."""
    if not texto.startswith(_SKILL_PREFIJO):
        return texto
    if _SKILL_MARCA not in texto:
        return ""  # p. ej. un lote de skills: mejor sin clase que con la de la skill
    i = texto.rfind(_SKILL_INSTRUCCION)  # la última: el cuerpo de la skill puede citarla
    if i < 0:
        return ""
    return texto[i + len(_SKILL_INSTRUCCION):].split(_SKILL_NOTA, 1)[0].strip()


def texto_usuario(mensaje, extractor=None):
    """El texto que escribió el usuario: sin el envoltorio de una /skill y sea
    str o lista de partes multimodales. `extractor` es el de Hermes si está."""
    if isinstance(mensaje, str):
        if extractor is not None:
            try:
                return extractor(mensaje) or ""
            except Exception:
                pass
        return instruccion_de_skill(mensaje)
    if isinstance(mensaje, list):
        partes = []
        for p in mensaje:
            if isinstance(p, str):
                partes.append(p)
            elif isinstance(p, dict) and isinstance(p.get("text"), str):
                partes.append(p["text"])
        return " ".join(partes)
    return ""


def fila(evento, datos_precios, proyecto=_proyecto.DESCONOCIDO, sensible=False,
         version_hermes=None, clase=None, motivo=None, enrutado=None, auxiliar=False,
         sesion_madre=None):
    usage = evento.get("usage") or {}
    proveedor = (evento.get("provider") or "").lower() or "desconocido"
    modelo = evento.get("response_model") or evento.get("model") or "desconocido"
    ts = _ts(evento)
    c = _coste.coste(datos_precios, proveedor, modelo, usage, ts)
    pedido = evento.get("model")
    if c["coste_usd"] is None and pedido and pedido != modelo:
        # algunos proveedores (OpenRouter) contestan con el nombre del modelo que sirvió la
        # llamada, que no es el que se pidió: el precio que se conoce es el del pedido
        c_pedido = _coste.coste(datos_precios, proveedor, pedido, usage, ts)
        if c_pedido["coste_usd"] is not None:
            c = c_pedido
    duracion = evento.get("api_duration")
    clase = clase or CLASE_SIN_CLASIFICAR
    s = None
    if enrutado is not None and clase != CLASE_SIN_CLASIFICAR:
        s = _enrutado.sombra(enrutado, datos_precios, clase, usage, ts, sensible)
    return {
        "ts_utc": ts.isoformat(timespec="milliseconds"),
        "proyecto": proyecto,
        "clase_tarea": clase,
        "motivo_clase": motivo,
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
        "eleccion_sombra": s["eleccion"] if s else None,
        "coste_sombra": s["coste_usd"] if s else None,
        "duracion_s": float(duracion) if duracion is not None else None,
        "sensible": int(bool(sensible)),
        "sesion_id": evento.get("session_id") or None,
        "sesion_madre": sesion_madre,
        "turno_id": evento.get("turn_id") or None,
        "api_request_id": evento.get("api_request_id") or None,
        "tarea_aux": (evento.get("aux_task") or None) if auxiliar else None,
        "version_hermes": version_hermes,
        "finish_reason": evento.get("finish_reason"),
    }


class _Cacheado:
    """Archivo leído de nuevo solo cuando cambia su fecha de modificación."""

    def __init__(self, ruta, lector):
        self.ruta, self.lector, self.valor, self.mtime = Path(ruta), lector, None, None

    def __call__(self):
        mtime = self.ruta.stat().st_mtime
        if self.valor is None or mtime != self.mtime:
            self.valor, self.mtime = self.lector(self.ruta), mtime
        return self.valor


class Capturador:
    """Estado de larga vida del plugin: precios, enrutado, proyectos y turnos."""

    def __init__(self, ruta_db=None, ruta_precios=None, ruta_enrutado=None, state_db=None,
                 version_hermes=None, extractor=None):
        self.extractor = extractor
        self.ruta_db = ruta_db or _registro.RUTA_DB
        self._precios = _Cacheado(ruta_precios or _precios.RUTA, _precios.leer)
        self._enrutado = _Cacheado(ruta_enrutado or _enrutado.RUTA, _enrutado.leer)
        self.state_db = state_db
        self.version_hermes = version_hermes
        self._sesiones = {}
        self._turnos = OrderedDict()
        self._madres = OrderedDict()  # session_id del subagente -> sesión madre
        self._avisado = False

    def precios(self):
        datos = self._precios()
        dias = _precios.dias_sin_verificar(datos)
        if dias > 30 and not self._avisado:
            log.warning("weave: precios.yaml lleva %d días sin verificarse", dias)
            self._avisado = True
        return datos

    def proyecto(self, session_id):
        if session_id not in self._sesiones:
            carpeta = _proyecto.carpeta_de_sesion(session_id, self.state_db)
            if carpeta is None:
                return _proyecto.DESCONOCIDO, False  # sin caché: la sesión puede aparecer luego
            self._sesiones[session_id] = _proyecto.describir(carpeta)
        return self._sesiones[session_id]

    def turno(self, evento):
        """pre_llm_call: clasifica el turno. Devuelve None a propósito."""
        madre, sesion = evento.get("parent_session_id"), evento.get("session_id")
        if madre and sesion:
            self._madres[sesion] = madre
        turn_id = evento.get("turn_id")
        if turn_id:
            self._turnos[turn_id] = _enrutado.clasificar(
                self._enrutado(), texto_usuario(evento.get("user_message"), self.extractor))
        for d in (self._turnos, self._madres):
            while len(d) > MAX_TURNOS:
                d.popitem(last=False)
        return None

    def registrar(self, evento, auxiliar=False):
        if auxiliar and not evento.get("usage"):
            return False  # streaming o error: Hermes no da tokens, no se inventan
        nombre, sensible = self.proyecto(evento.get("session_id"))
        if auxiliar:
            clase, motivo = _enrutado.clasificar(None, "", auxiliar=True)
        else:
            clase, motivo = self._turnos.get(evento.get("turn_id"), (None, None))
        f = fila(evento, self.precios(), nombre, sensible, self.version_hermes,
                 clase, motivo, self._enrutado(), auxiliar,
                 sesion_madre=self._madres.get(evento.get("session_id")))
        con = _registro.conectar(self.ruta_db)
        try:
            return _registro.insertar(con, f)
        finally:
            con.close()
