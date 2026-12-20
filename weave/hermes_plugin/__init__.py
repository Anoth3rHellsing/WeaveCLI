"""Plugin de Hermes: registra cada llamada al modelo en data/weave.db.

Se instala como plugin de USUARIO: un enlace (junction) desde
%LOCALAPPDATA%\\hermes\\plugins\\weave-registro hasta esta carpeta, más
`weave-registro` en `plugins.enabled` del config.yaml de Hermes. El gateway
de Hermes no carga plugins de proyecto.

Registra todas las llamadas de Hermes, de cualquier proyecto. Ningún hook
lanza excepciones ni devuelve nada: un fallo aquí no debe romper la llamada,
y un valor devuelto en pre_llm_call se metería en el prompt.
"""

import logging
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

log = logging.getLogger("weave")
_capturador = None


def _version_hermes():
    try:
        from hermes_cli import __version__
        return str(__version__)
    except Exception:
        return None


def _extractor_hermes():
    """El extractor de Hermes para quitar el texto de una /skill del mensaje."""
    try:
        from session_rules.turns import extract_user_instruction_from_skill_message
        return extract_user_instruction_from_skill_message
    except Exception:
        return None  # captura usa su versión de respaldo


def _cap():
    global _capturador
    if _capturador is None:
        from weave.captura import Capturador
        _capturador = Capturador(version_hermes=_version_hermes(), extractor=_extractor_hermes())
    return _capturador


def _on_pre_llm_call(**evento):
    try:
        _cap().turno(evento)
    except Exception:
        log.exception("weave: no se pudo clasificar el turno")
    return None


def _on_post_api_request(**evento):
    try:
        _cap().registrar(evento)
    except Exception:
        log.exception("weave: no se pudo registrar la llamada")


from collections import OrderedDict

_carpetas = OrderedDict()
_MAX_CARPETAS = 5000


def _on_pre_tool_call(tool_name="", args=None, session_id="", **_):
    """Barrera de las ramas de tareas del cliente (weave/barrera.py) y parada de las
    sesiones que Weave cortó (weave/vida.py). Rápida: Hermes corta este hook a los 30 s
    y entonces bloquea."""
    try:
        from weave import barrera, proyecto, vida
        if vida.parada(session_id):  # Weave paró esta sesión: ninguna herramienta más
            return {"action": "block", "message": vida.MENSAJE_PARADA}
        carpeta = _carpetas.get(session_id)
        if carpeta is None:
            carpeta = proyecto.carpeta_de_sesion(session_id)
            if carpeta is not None:  # sin caché en None: la sesión puede aparecer luego en state.db
                _carpetas[session_id] = carpeta
                while len(_carpetas) > _MAX_CARPETAS:
                    _carpetas.popitem(last=False)
        return barrera.revisar(tool_name, args, carpeta)
    except Exception:
        log.exception("weave: la barrera falló; no se bloquea")
        return None


def _on_post_auxiliary_call(**evento):
    try:
        _cap().registrar(evento, auxiliar=True)
    except Exception:
        log.exception("weave: no se pudo registrar la llamada auxiliar")


def register(ctx):
    try:  # una conexión siempre abierta: sin ella, abrir la base tarda a veces segundos
        from weave import registro
        registro.ancla()
    except Exception:
        log.exception("weave: no se pudo dejar abierta la base")
    ctx.register_hook("pre_llm_call", _on_pre_llm_call)
    ctx.register_hook("pre_tool_call", _on_pre_tool_call)
    ctx.register_hook("post_api_request", _on_post_api_request)
    ctx.register_hook("post_auxiliary_call", _on_post_auxiliary_call)
