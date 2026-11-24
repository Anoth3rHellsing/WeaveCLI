"""Sonda de fase 0: vuelca cada post_api_request a muestras/sonda.jsonl.

Se instala como plugin de USUARIO (enlace en %LOCALAPPDATA%\\hermes\\plugins),
porque el gateway de Hermes no carga plugins de proyecto. Por eso registra
todas las llamadas de Hermes, no solo las de Weave: es temporal, para fase 0.
No guarda los mensajes de la petición (llevan el prompt completo), solo sus
claves. Nunca lanza excepciones: un fallo aquí no debe romper la llamada.
"""

import json
from datetime import datetime, timezone
from pathlib import Path

SALIDA = Path(__file__).resolve().parents[2] / "muestras" / "sonda.jsonl"
SECRETOS = {"api_key", "authorization", "x-api-key", "cookie"}


def _limpio(valor):
    if isinstance(valor, dict):
        return {k: ("<oculto>" if k.lower() in SECRETOS else _limpio(v))
                for k, v in valor.items()}
    if isinstance(valor, (list, tuple)):
        return [_limpio(v) for v in valor]
    return valor


def _on_post_api_request(**datos):
    try:
        peticion = datos.pop("request", None)
        if isinstance(peticion, dict):
            datos["request_claves"] = sorted(peticion)
            for k in ("model", "max_tokens", "thinking", "reasoning_effort",
                      "output_config", "extra_body"):
                if k in peticion:
                    datos["request_" + k] = peticion[k]
        datos["ts_utc"] = datetime.now(timezone.utc).isoformat()
        SALIDA.parent.mkdir(exist_ok=True)
        with SALIDA.open("a", encoding="utf-8") as f:
            f.write(json.dumps(_limpio(datos), ensure_ascii=False, default=str) + "\n")
    except Exception:
        pass


def register(ctx):
    ctx.register_hook("post_api_request", _on_post_api_request)
