"""Motor directo: el chat de solo texto sin Hermes, hablando con la API del proveedor.

Es el primer paso para que Weave no dependa de Hermes (PLAN.md, fase 8). Solo cubre lo que no
necesita herramientas: una conversación de texto. CODE, el orquestador, las skills y los
horarios siguen siendo de Hermes.

Se lanza como proceso aparte y habla el mismo protocolo que `hermes chat --format stream-json`
(una línea `session_id: …`, eventos JSON de texto y un `result` al final), así que el ejecutor
lo lee, lo para y lo presupuesta igual:

    python -m weave.directo chat --query-file F --provider P -m M --reasoning E --db BASE

- Proveedores: los que en `Instructions/proveedores.yaml` llevan `api` y `url` (la API de
  mensajes de Anthropic, una compatible con «chat completions» o `streamGenerateContent` de
  Google Gemini).
- La clave sale del entorno o del mismo `.env` de siempre, por el nombre de `clave_env`. Va
  solo en la cabecera de la petición: nunca se imprime, y si un proveedor la devolviera en un
  mensaje de error, se tacha antes de enseñarlo.
- La conversación se guarda en `data/directo/<sesión>.json`, junto a la base (no se versiona).
- Cada llamada queda en la tabla `runs` con los tokens que devuelve el proveedor, como las que
  registra el plugin dentro de Hermes. El coste sigue siendo una estimación.
- Solo librería estándar (`urllib`): sin SDK de ningún proveedor.
"""

import argparse
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import quote

from weave import captura as _captura
from weave import enrutado as _enrutado
from weave import precios as _precios
from weave import proveedores as _proveedores
from weave import registro as _registro

MOTOR = "directo"
PREFIJO = "weave-"
SESION = re.compile(r"weave-[0-9a-f]{32}")
PROTOCOLOS = ("anthropic", "openai", "gemini")
VERSION_API_ANTHROPIC = "2026-10-21"
MAX_SALIDA = 16000          # tokens de salida por respuesta: de sobra para un chat
ESPERA_S = 600              # sin datos del proveedor durante este tiempo, se da por caída
MAX_HISTORIA = 400          # mensajes que se guardan de una conversación
PRUEBAS_URL = "WEAVE_DIRECTO_URL"   # solo tests: manda las peticiones a un servidor de este equipo
EFUERZOS_ANTHROPIC = {"none": "low", "minimal": "low", "low": "low", "medium": "medium", "high": "high",
                      "xhigh": "xhigh", "max": "max"}
_GEMINI_SIN_LEVEL = re.compile(r"^gemini-[12]\.", re.IGNORECASE)
# Niveles de `thinkingLevel` que admite cada modelo, de la tabla «Thinking levels» de
# https://aistudio.google.com/docs/thinking?generate-content=true (leída el 20-12-2026).
# De menor a mayor. Un modelo de texto `gemini-…` que no esté aquí recibe solo los tres que
# admiten casi todos (_NIVELES_GEMINI_COMUNES); a lo que no es de texto o no es Gemini (Gemma,
# imagen, voz, embeddings) no se le manda ninguno.
_ORDEN_GEMINI = ("minimal", "low", "medium", "high", "xhigh")
_NIVELES_GEMINI = {
    "gemini-4-carbon": ("low", "medium", "high"),
    "gemini-4-neon": ("low", "medium", "high", "xhigh"),
    "gemini-4-hydrogen": ("low", "medium", "high", "xhigh"),
    "gemini-helium": ("minimal", "low", "medium", "high", "xhigh"),
    "gemini-3.8-flash": ("low", "medium", "high"),
    "gemini-3.6-flash": ("minimal", "low", "medium", "high"),
    "gemini-3.5-flash-lite": ("minimal", "low", "medium", "high"),
    "gemini-3.1-pro-preview": ("low", "medium", "high"),
    "gemini-3.1-flash-lite": ("minimal", "low", "medium", "high"),
    "gemini-3-flash-preview": ("minimal", "low", "medium", "high"),
    "gemini-3-pro-preview": ("low", "high"),
}
_NIVELES_GEMINI_COMUNES = ("low", "medium", "high")
_GEMINI_NO_TEXTO = re.compile(r"image|banana|embedding|live|tts|audio|robotics", re.IGNORECASE)
_GEMINI_RECHAZO = frozenset({"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "IMAGE_SAFETY"})


class ErrorDirecto(Exception):
    """Algo que se le cuenta al usuario tal cual (sin traza)."""


# ---------- qué proveedores y qué tareas ----------

def api_de(proveedor, datos=None):
    """(protocolo, url) si ese proveedor se puede llamar sin Hermes, o None."""
    p = (datos if datos is not None else _proveedores.leer()).get(str(proveedor or "")) or {}
    protocolo, url = p.get("api"), str(p.get("url") or "")
    if protocolo in PROTOCOLOS and url.startswith("https://") and p.get("clave_env"):
        return protocolo, url
    return None


def es_sesion(sesion_id):
    """True si esa sesión es del motor directo (no existe dentro de Hermes)."""
    return bool(sesion_id) and bool(SESION.fullmatch(str(sesion_id)))


def toca(tarea, ajustes, imagen=None, datos=None):
    """¿Esta vuelta la hace el motor directo? Solo chats de texto de un proveedor con API
    conocida. Una conversación sigue con el motor con el que empezó."""
    try:
        if tarea["tipo"] != "chat" or imagen or api_de(tarea["proveedor"], datos) is None:
            return False
        if tarea["sesion_id"]:
            return es_sesion(tarea["sesion_id"])
    except (KeyError, IndexError, TypeError):
        return False
    return (ajustes or {}).get("motor_chat") == MOTOR


def comando(tarea, archivo_prompt, ruta_db=None, sensible=False, python=None):
    """La línea de comandos de una vuelta, con las mismas opciones que la de Hermes."""
    cmd = [python or sys.executable, "-m", "weave.directo", "chat", "--query-file", str(archivo_prompt),
           "--provider", tarea["proveedor"], "-m", tarea["modelo"], "--reasoning", _enrutado.razonamiento(tarea["esfuerzo"]),
           "--format", "stream-json", "--db", str(ruta_db or _registro.RUTA_DB), "--proyecto", str(tarea["proyecto"])]
    if sensible:
        cmd.append("--sensible")
    if tarea["sesion_id"]:
        cmd += ["--resume", tarea["sesion_id"]]
    return cmd


# ---------- clave ----------

def clave(nombre, env_file=None, entorno=None):
    """El valor de la variable `nombre`: del entorno o del .env de siempre. Solo para ponerlo
    en la cabecera de la petición."""
    entorno = os.environ if entorno is None else entorno
    if entorno.get(nombre):
        return entorno[nombre].strip()
    ruta = _proveedores._env_hermes(env_file)
    try:
        lineas = ruta.read_text(encoding="utf-8", errors="replace").splitlines() if ruta.is_file() else []
    except OSError:
        lineas = []
    for linea in lineas:
        k, sep, v = linea.strip().removeprefix("export ").partition("=")
        if sep and k.strip() == nombre and v.strip().strip("\"'"):
            return v.strip().strip("\"'")
    return None


def tachar(texto, secreto):
    """`texto` sin el secreto dentro, por si un proveedor lo devuelve en un error."""
    texto = str(texto)
    return texto.replace(secreto, "***") if secreto else texto


# ---------- sesiones ----------

def _carpeta(ruta_db):
    return Path(ruta_db or _registro.RUTA_DB).resolve().parent / "directo"


def _ruta_sesion(ruta_db, sesion_id):
    if not es_sesion(sesion_id):   # el id acaba en un nombre de archivo
        raise ErrorDirecto("Sesión no válida para el motor directo.")
    return _carpeta(ruta_db) / f"{sesion_id}.json"


def leer_sesion(ruta_db, sesion_id):
    try:
        datos = json.loads(_ruta_sesion(ruta_db, sesion_id).read_text(encoding="utf-8"))
        mensajes = [m for m in datos["mensajes"] if m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str)]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise ErrorDirecto("No encuentro esa conversación del motor directo. Empieza un chat nuevo.") from None
    return mensajes


def guardar_sesion(ruta_db, sesion_id, mensajes):
    destino = _ruta_sesion(ruta_db, sesion_id)
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_suffix(f".tmp{os.getpid()}")
    tmp.write_text(json.dumps({"mensajes": mensajes[-MAX_HISTORIA:]}, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, destino)


# ---------- peticiones ----------

def id_api(modelo, proveedor, datos_precios=None):
    """El identificador que espera la API: el `id_api` de precios.yaml si el modelo está ahí."""
    m = _precios.modelos(datos_precios if datos_precios is not None else _precios.leer()).get(modelo)
    return str(m["id_api"]) if m and m.get("proveedor") == proveedor and m.get("id_api") else modelo


def _modelo_gemini(modelo):
    """Quita un prefijo opcional `models/` para construir la ruta de streamGenerateContent."""
    return str(modelo or "").strip().removeprefix("models/")


def _url_peticion(protocolo, url, modelo):
    """La URL final del proveedor. En Gemini el modelo viaja en la ruta y `alt=sse` activa el flujo."""
    if protocolo == "gemini":
        return f"{url.rstrip('/')}/{quote(_modelo_gemini(modelo), safe='')}:streamGenerateContent?alt=sse"
    return url


def _niveles_gemini(modelo):
    """Los niveles de razonamiento que se le pueden pedir a ese modelo, de menor a mayor; () si
    no se le manda ninguno (Gemini 1.x/2.x no tienen `thinkingLevel`)."""
    m = _modelo_gemini(modelo).lower()
    if m in _NIVELES_GEMINI:
        return _NIVELES_GEMINI[m]
    if not m.startswith("gemini-") or _GEMINI_SIN_LEVEL.match(m) or _GEMINI_NO_TEXTO.search(m):
        return ()
    return _NIVELES_GEMINI_COMUNES


def _thinking_gemini(modelo, esfuerzo):
    """`thinkingConfig` para Gemini 3 y 4, o None si a ese modelo no se le manda.

    Sin él, Gemini razona con su nivel por defecto, que en los modelos grandes es `high`: por
    eso «none» pide el nivel más bajo que el modelo admite (como en Anthropic) en vez de callar,
    y «max» el más alto. Un nivel que el modelo no admite baja al más cercano que sí, nunca sube.
    """
    niveles = _niveles_gemini(modelo)
    if not niveles:
        return None
    if esfuerzo in ("none", "", None):
        return {"thinkingLevel": niveles[0]}
    if esfuerzo == "max":
        return {"thinkingLevel": niveles[-1]}
    if esfuerzo not in _ORDEN_GEMINI:
        return None
    tope = _ORDEN_GEMINI.index(esfuerzo)
    debajo = [n for n in niveles if _ORDEN_GEMINI.index(n) <= tope]
    return {"thinkingLevel": debajo[-1] if debajo else niveles[0]}


def peticion(protocolo, proveedor, modelo, mensajes, esfuerzo, secreto):
    """(cabeceras, cuerpo) de una petición con respuesta en directo. Lo que no se sabe cómo
    pedirle a un proveedor (el esfuerzo en DeepSeek o en Gemini 2.x) no se manda."""
    if protocolo == "gemini":
        contenidos = []
        for m in mensajes:
            parte = {"text": m["content"]}
            if m.get("role") == "assistant" and isinstance(m.get("thought_signature"), str) and m["thought_signature"]:
                parte["thoughtSignature"] = m["thought_signature"]
            contenidos.append({"role": "model" if m["role"] == "assistant" else "user", "parts": [parte]})
        gen = {"maxOutputTokens": MAX_SALIDA}
        tc = _thinking_gemini(modelo, esfuerzo)
        if tc:
            gen["thinkingConfig"] = tc
        return {"x-goog-api-key": secreto}, {"contents": contenidos, "generationConfig": gen}
    limpios = [{"role": m["role"], "content": m["content"]} for m in mensajes]
    if protocolo == "anthropic":
        cuerpo = {"model": modelo, "max_tokens": MAX_SALIDA, "stream": True, "messages": limpios,
                  "cache_control": {"type": "ephemeral"}}   # la conversación anterior se relee de caché
        if esfuerzo in EFUERZOS_ANTHROPIC:
            cuerpo["output_config"] = {"effort": EFUERZOS_ANTHROPIC[esfuerzo]}
        return {"x-api-key": secreto, "anthropic-version": VERSION_API_ANTHROPIC}, cuerpo
    cuerpo = {"model": modelo, "max_tokens": MAX_SALIDA, "stream": True, "messages": limpios,
              "stream_options": {"include_usage": True}}
    if proveedor == "openrouter" and esfuerzo in ("low", "medium", "high"):
        cuerpo["reasoning"] = {"effort": esfuerzo}
    return {"Authorization": f"Bearer {secreto}"}, cuerpo


def esfuerzo_aplicado(protocolo, proveedor, esfuerzo, modelo="m"):
    """True si el esfuerzo pedido viaja en la petición."""
    cuerpo = peticion(protocolo, proveedor, modelo, [], esfuerzo, "x")[1]
    return "output_config" in cuerpo or "reasoning" in cuerpo or "thinkingConfig" in (cuerpo.get("generationConfig") or {})


def _url(url, entorno=None):
    """La URL de la petición. En los tests, `WEAVE_DIRECTO_URL` la cambia por un servidor de
    este mismo equipo; cualquier otro destino se ignora, para que no sirva de desvío."""
    prueba = (os.environ if entorno is None else entorno).get(PRUEBAS_URL, "")
    if re.fullmatch(r"http://127\.0\.0\.1:\d{2,5}", prueba):
        return prueba + "/" + url.split("://", 1)[1]
    return url


def _eventos_sse(respuesta):
    """Los `data:` de una respuesta en directo, ya como objetos."""
    for cruda in respuesta:
        linea = cruda.decode("utf-8", errors="replace").strip()
        if not linea.startswith("data:"):
            continue
        dato = linea[5:].strip()
        if dato == "[DONE]":
            return
        try:
            yield json.loads(dato)
        except ValueError:
            continue


def _uso_anthropic(u):
    escr = u.get("cache_creation") or {}
    return {"input_tokens": u.get("input_tokens"), "output_tokens": u.get("output_tokens"),
            "cache_read_tokens": u.get("cache_read_input_tokens"), "cache_write_tokens": u.get("cache_creation_input_tokens"),
            "cache_write_by_ttl": {"5m": escr.get("ephemeral_5m_input_tokens") or 0, "1h": escr.get("ephemeral_1h_input_tokens") or 0}
            if escr else None}


def _uso_openai(u):
    detalle = u.get("prompt_tokens_details") or {}
    en_cache = u.get("prompt_cache_hit_tokens", detalle.get("cached_tokens")) or 0
    total = u.get("prompt_tokens")
    return {"input_tokens": None if total is None else max(int(total) - int(en_cache), 0),
            "output_tokens": u.get("completion_tokens"), "cache_read_tokens": en_cache or None,
            "reasoning_tokens": (u.get("completion_tokens_details") or {}).get("reasoning_tokens")}


def _uso_gemini(u):
    """Normaliza `usageMetadata` de Gemini al convenio de coste.py: `input_tokens` sin caché y
    `output_tokens` incluyendo `thoughtsTokenCount` (se cobra a tarifa de salida)."""
    en_cache = int(u.get("cachedContentTokenCount") or 0)
    prompt = u.get("promptTokenCount")
    razon = int(u.get("thoughtsTokenCount") or 0)
    cand = u.get("candidatesTokenCount")
    salida = (int(cand or 0) + razon) if (cand is not None or razon) else None
    return {"input_tokens": None if prompt is None else max(int(prompt) - en_cache, 0),
            "output_tokens": salida, "cache_read_tokens": en_cache or None,
            "reasoning_tokens": razon or None}


def _fin_gemini(razon):
    if not razon:
        return None
    r = str(razon).upper()
    if r == "STOP":
        return "stop"
    if r == "MAX_TOKENS":
        return "max_tokens"
    if r in _GEMINI_RECHAZO:
        return "refusal"
    return r.lower()


def leer_respuesta(protocolo, respuesta, al_texto):
    """Lee la respuesta en directo, pasa cada trozo de texto a `al_texto` y devuelve
    {texto, uso, fin, modelo, id}."""
    trozos, uso, fin, modelo, ident, firma = [], {}, None, None, None, None
    for ev in _eventos_sse(respuesta):
        if protocolo == "anthropic":
            tipo = ev.get("type")
            if tipo == "message_start":
                m = ev.get("message") or {}
                modelo, ident = m.get("model"), m.get("id")
                uso.update({k: v for k, v in (m.get("usage") or {}).items() if v is not None})
            elif tipo == "content_block_delta" and (ev.get("delta") or {}).get("type") == "text_delta":
                trozos.append(ev["delta"].get("text") or "")
                al_texto(trozos[-1])
            elif tipo == "message_delta":
                fin = (ev.get("delta") or {}).get("stop_reason") or fin
                uso.update({k: v for k, v in (ev.get("usage") or {}).items() if v is not None})
            elif tipo == "error":
                raise ErrorDirecto(str((ev.get("error") or {}).get("message") or "el proveedor cortó la respuesta")[:500])
        elif protocolo == "gemini":
            if ev.get("error"):
                e = ev["error"]
                raise ErrorDirecto(str(e.get("message") if isinstance(e, dict) else e)[:500])
            modelo = ev.get("modelVersion") or modelo
            ident = ev.get("responseId") or ident
            if ev.get("usageMetadata"):
                uso = ev["usageMetadata"]
            bloqueo = (ev.get("promptFeedback") or {}).get("blockReason")
            if bloqueo and not fin:
                fin = "refusal"
            for cand in ev.get("candidates") or []:
                for parte in (cand.get("content") or {}).get("parts") or []:
                    if not isinstance(parte, dict):
                        continue
                    if isinstance(parte.get("thoughtSignature"), str) and parte["thoughtSignature"]:
                        firma = parte["thoughtSignature"]
                    if parte.get("thought"):
                        continue
                    texto = parte.get("text")
                    if texto:
                        trozos.append(texto)
                        al_texto(texto)
                if cand.get("finishReason"):
                    fin = _fin_gemini(cand["finishReason"]) or fin
        else:
            if ev.get("error"):
                e = ev["error"]
                raise ErrorDirecto(str(e.get("message") if isinstance(e, dict) else e)[:500])
            modelo, ident = ev.get("model") or modelo, ev.get("id") or ident
            if ev.get("usage"):
                uso = ev["usage"]
            for opcion in ev.get("choices") or []:
                texto = (opcion.get("delta") or {}).get("content")
                if texto:
                    trozos.append(texto)
                    al_texto(texto)
                fin = opcion.get("finish_reason") or fin
    normalizador = _uso_anthropic if protocolo == "anthropic" else (_uso_gemini if protocolo == "gemini" else _uso_openai)
    salida = {"texto": "".join(trozos), "uso": normalizador(uso) if uso else {},
              "fin": fin, "modelo": modelo, "id": ident}
    if firma:
        salida["thought_signature"] = firma
    return salida


def _error_http(e, secreto):
    """El motivo de un error HTTP, en una línea y sin la clave."""
    try:
        cuerpo = e.read(4000).decode("utf-8", errors="replace")
    except OSError:
        cuerpo = ""
    try:
        obj = json.loads(cuerpo)
        if isinstance(obj, list) and obj and isinstance(obj[0], dict):
            obj = obj[0]
        err = obj.get("error")
        cuerpo = err.get("message") if isinstance(err, dict) else (err or cuerpo)
    except (ValueError, AttributeError):
        pass
    return tachar(" ".join(str(cuerpo).split())[:400], secreto)


class _SinRedireccion(urllib.request.HTTPRedirectHandler):
    """Nunca sigue una redirección HTTP: así la cabecera con la clave no sale a otro host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "redirección bloqueada por seguridad", headers, fp)


def llamar(proveedor, modelo, mensajes, esfuerzo="none", al_texto=lambda t: None, datos=None, env_file=None, entorno=None,
           espera=None):
    """Una llamada al proveedor con la conversación entera. Devuelve lo de `leer_respuesta`
    más `duracion` (s). `espera`: segundos sin datos antes de darlo por caído (`ESPERA_S`)."""
    datos = datos if datos is not None else _proveedores.leer()
    api = api_de(proveedor, datos)
    if api is None:
        raise ErrorDirecto(f"El motor directo no sabe hablar con {_proveedores.nombre(proveedor, datos)}: "
                           "ese proveedor sigue yendo por Hermes.")
    protocolo, url = api
    variable = datos[proveedor]["clave_env"]
    secreto = clave(variable, env_file, entorno)
    if not secreto:
        raise ErrorDirecto(f"Falta la clave {variable}: ponla en el .env ({_proveedores._env_hermes(env_file)}) "
                           "o en el entorno.")
    cabeceras, cuerpo = peticion(protocolo, proveedor, modelo, mensajes, esfuerzo, secreto)
    destino = _url(_url_peticion(protocolo, url, modelo), entorno)
    pet = urllib.request.Request(destino, data=json.dumps(cuerpo).encode("utf-8"), method="POST",
                                 headers={"content-type": "application/json", "accept": "text/event-stream", **cabeceras})
    desde = time.monotonic()
    try:
        with urllib.request.build_opener(_SinRedireccion).open(pet, timeout=espera or ESPERA_S) as respuesta:
            r = leer_respuesta(protocolo, respuesta, al_texto)
    except ErrorDirecto as e:
        raise ErrorDirecto(tachar(e, secreto)) from None
    except urllib.error.HTTPError as e:
        detalle = _error_http(e, secreto)
        if e.code in (401, 403):
            raise ErrorDirecto(f"{_proveedores.nombre(proveedor, datos)} rechazó la clave {variable} "
                               f"(HTTP {e.code}). {detalle}".strip()) from None
        raise ErrorDirecto(f"{_proveedores.nombre(proveedor, datos)} contestó HTTP {e.code}. {detalle}".strip()) from None
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as e:
        motivo = getattr(e, "reason", e)
        raise ErrorDirecto(f"No pude hablar con {_proveedores.nombre(proveedor, datos)}: {tachar(motivo, secreto)}") from None
    r["duracion"] = time.monotonic() - desde
    return r


# ---------- registro ----------

def registrar(ruta_db, proveedor, modelo_pedido, r, sesion_id, proyecto, sensible, esfuerzo):
    """Apunta la llamada en `runs`, con la misma cuenta de coste que el plugin de Hermes."""
    evento = {"usage": r.get("uso") or {}, "provider": proveedor, "model": modelo_pedido,
              "response_model": r.get("modelo") or modelo_pedido, "session_id": sesion_id,
              "api_request_id": f"directo-{r.get('id') or uuid.uuid4().hex}-{uuid.uuid4().hex[:8]}",
              "api_duration": r.get("duracion"), "finish_reason": r.get("fin")}
    fila = _captura.fila(evento, _precios.leer(), proyecto=proyecto, sensible=sensible, version_hermes=MOTOR, clase="chat")
    fila["esfuerzo"] = esfuerzo
    con = _registro.conectar(ruta_db or _registro.RUTA_DB)
    try:
        _registro.insertar(con, fila)
    finally:
        con.close()
    return fila


# ---------- la vuelta ----------

def _emitir(obj):
    print(json.dumps(obj, ensure_ascii=False), flush=True)


def vuelta(a, datos=None, env_file=None, entorno=None):
    """Una vuelta de chat: lee el mensaje, llama al proveedor, guarda la conversación y el
    uso. Devuelve el código de salida."""
    datos = datos if datos is not None else _proveedores.leer()
    try:
        _proveedores.validar(a.provider, a.m, datos)
        # la última barrera: aunque el ejecutor ya lo mira, un proyecto sensible no sale de aquí
        # a un proveedor que no esté en la lista de permitidos ni autorizado a mano
        if a.sensible and a.provider not in _proveedores.SENSIBLES and a.provider not in a.autorizado:
            raise ErrorDirecto(f"Proyecto sensible: {_proveedores.nombre(a.provider, datos)} no está autorizado.")
        texto = Path(a.query_file).read_text(encoding="utf-8")
        sesion = a.resume or PREFIJO + uuid.uuid4().hex
        mensajes = leer_sesion(a.db, sesion) if a.resume else []
        mensajes.append({"role": "user", "content": texto})
        modelo = id_api(a.m, a.provider)
        api = api_de(a.provider, datos)
        print(f"session_id: {sesion}", flush=True)
        nota = "" if api is None or a.reasoning in ("none", "", None) or esfuerzo_aplicado(api[0], a.provider, a.reasoning, modelo) \
            else f" · el esfuerzo «{a.reasoning}» no se aplica por esta vía"
        _emitir({"type": "system", "subtype": "motor directo, sin Hermes" + nota, "model": modelo})
        r = llamar(a.provider, modelo, mensajes, a.reasoning, lambda t: _emitir({"type": "text", "text": t}),
                   datos, env_file, entorno)
    except (ErrorDirecto, ValueError, OSError) as e:
        print(f"Motor directo: {e}", flush=True)
        return 1
    if r["texto"]:
        turno = {"role": "assistant", "content": r["texto"]}
        if r.get("thought_signature"):
            turno["thought_signature"] = r["thought_signature"]
        mensajes.append(turno)
        guardar_sesion(a.db, sesion, mensajes)
    try:
        fila = registrar(a.db, a.provider, a.m, r, sesion, a.proyecto, a.sensible, a.reasoning)
    except Exception as e:   # no registrar no puede tapar una respuesta que ya se dio
        fila = {}
        print(f"Motor directo: la respuesta llegó, pero no pude apuntar su uso ({type(e).__name__}).", flush=True)
    if not r.get("uso"):
        print("Motor directo: el proveedor no devolvió los tokens de esta respuesta; su coste no se pudo estimar.", flush=True)
    if r.get("fin") == "refusal":
        print("Motor directo: el modelo declinó responder a esto.", flush=True)
    elif r.get("fin") in ("max_tokens", "length"):
        print("Motor directo: la respuesta se cortó al llegar al máximo de salida. Pide que siga.", flush=True)
    elif r["texto"] and not r.get("fin"):
        print("Motor directo: la conexión se cerró antes de que el proveedor diera la respuesta por acabada: puede "
              "estar incompleta.", flush=True)
    tokens = {k: fila.get(k) for k in ("tokens_entrada", "tokens_salida", "tokens_cache_lect")}
    _emitir({"type": "result", "text": r["texto"][:2000], "session_id": sesion, "exit_code": 0 if r["texto"] or r.get("fin") else 1,
             "tokens": tokens, "duration_ms": int(r["duracion"] * 1000)})
    return 0 if r["texto"] or r.get("fin") else 1


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m weave.directo", description="Chat de solo texto sin Hermes.")
    p.add_argument("cmd", choices=["chat"])
    p.add_argument("--query-file", required=True)
    p.add_argument("--provider", required=True)
    p.add_argument("-m", required=True)
    p.add_argument("--reasoning", default="none")
    p.add_argument("--format", default="stream-json")
    p.add_argument("--resume")
    p.add_argument("--db")
    p.add_argument("--proyecto", default="chat")
    p.add_argument("--sensible", action="store_true")
    p.add_argument("--autorizado", action="append", default=[])
    a = p.parse_args(argv)
    for flujo in (sys.stdout, sys.stderr):
        try:
            flujo.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    return vuelta(a)


if __name__ == "__main__":
    sys.exit(main())
