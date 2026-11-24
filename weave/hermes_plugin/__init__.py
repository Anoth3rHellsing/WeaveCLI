"""Plugin de Hermes: registra cada post_api_request en data/weave.db.

Se instala como plugin de USUARIO: un enlace (junction) desde
%LOCALAPPDATA%\\hermes\\plugins\\weave-registro hasta esta carpeta, más
`weave-registro` en `plugins.enabled` del config.yaml de Hermes. El gateway
de Hermes no carga plugins de proyecto.

Registra todas las llamadas de Hermes, de cualquier proyecto. Nunca lanza
excepciones: un fallo aquí no debe romper la llamada al modelo.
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


def _on_post_api_request(**evento):
    global _capturador
    try:
        if _capturador is None:
            from weave.captura import Capturador
            _capturador = Capturador(version_hermes=_version_hermes())
        _capturador.registrar(evento)
    except Exception:
        log.exception("weave: no se pudo registrar la llamada")


def register(ctx):
    ctx.register_hook("post_api_request", _on_post_api_request)
