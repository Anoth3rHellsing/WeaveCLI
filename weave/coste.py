"""Coste estimado de una llamada a partir de Instructions/precios.yaml.

Entrada: el diccionario `usage` que Hermes pasa a post_api_request, ya
normalizado. Ahí `input_tokens` es entrada SIN caché en todos los proveedores,
y `output_tokens` incluye el razonamiento, así que este no se suma aparte.

Casos especiales:
- lectura y escritura de caché (escritura de 5 min o de 1 hora, según
  `cache_write_by_ttl`; si no viene desglose, se asume 5 min, que es lo que
  usa Hermes por defecto);
- hora pico de DeepSeek (tarifa doble);
- escalón de Haiku 5.5 por encima de 100k tokens de prompt (cuenta toda la
  entrada: sin caché, lectura y escritura).

Todo lo que devuelve es una ESTIMACIÓN.
"""

from datetime import datetime, timezone

from weave import catalogo as _catalogo
from weave import precios as _precios

MILLON = 1_000_000


def _franjas_pico(datos):
    if datos.get("deepseek_pico_dias") != "lun-vie":
        raise ValueError("deepseek_pico_dias: solo se entiende 'lun-vie'")
    franjas = []
    for tramo in str(datos["deepseek_pico_utc"]).split(","):
        ini, fin = tramo.strip().split("-")
        a = [int(x) for x in ini.split(":")]
        b = [int(x) for x in fin.split(":")]
        franjas.append((a[0] * 60 + a[1], b[0] * 60 + b[1]))
    return franjas


def es_hora_pico(datos, ts):
    """True si `ts` (datetime con zona) cae en hora pico de DeepSeek.

    No conoce los festivos chinos: en esos días sobreestima el coste.
    """
    ts = ts.astimezone(timezone.utc)
    if ts.weekday() >= 5:
        return False
    minuto = ts.hour * 60 + ts.minute
    return any(a <= minuto < b for a, b in _franjas_pico(datos))


def id_limpio(modelo):
    """'anthropic/Claude-Opus-5-5' -> 'claude-opus-5-5'."""
    return (modelo or "").rsplit("/", 1)[-1].strip().lower()


def _por_ttl(valor):
    """Hermes manda pares [["5m", n], ["1h", n]]; se acepta también un dict."""
    if isinstance(valor, dict):
        return {str(k): v for k, v in valor.items()}
    return {str(par[0]): par[1] for par in (valor or []) if len(par) == 2}


def tarifa(datos, proveedor, modelo, tokens_prompt):
    """(clave, entrada de precios) para ese modelo y tamaño de prompt, o None."""
    modelo = id_limpio(modelo)
    for clave, m in _precios.modelos(datos).items():
        if m.get("proveedor") != proveedor or m.get("id_api") != modelo:
            continue
        if m.get("prompt_min", 0) <= tokens_prompt <= m.get("prompt_max", float("inf")):
            return clave, m
    return None


def _del_catalogo(proveedor, modelo, catalogo):
    """(origen, precios) del catálogo diario para un modelo que no está en precios.yaml, o None.
    OpenRouter nombra sus modelos «casa/modelo»: se busca el id entero antes que el recortado."""
    if catalogo is None:
        return None
    for mid in dict.fromkeys([(modelo or "").strip(), id_limpio(modelo)]):
        try:
            t = catalogo(proveedor, mid) if mid else None
        except Exception:   # un catálogo dañado no puede tumbar el registro de una llamada
            t = None
        if t:
            return t
    return None


def coste(datos, proveedor, modelo, usage, ts=None, catalogo=_catalogo.tarifa):
    """Devuelve {coste_usd, hora_pico, tarifa}. Los precios salen de precios.yaml; si el modelo
    no está ahí, del catálogo diario (OpenRouter o models.dev), y entonces `tarifa` dice de
    dónde: «openrouter» o «models.dev». coste_usd es None si no está en ninguno de los dos
    (no se inventa un precio). `catalogo=None` deja solo precios.yaml."""
    ts = ts or datetime.now(timezone.utc)
    u = usage or {}
    entrada = int(u.get("input_tokens") or 0)
    lect = int(u.get("cache_read_tokens") or 0)
    escr = int(u.get("cache_write_tokens") or 0)
    salida = int(u.get("output_tokens") or 0)
    por_ttl = _por_ttl(u.get("cache_write_by_ttl"))
    escr_1h = min(int(por_ttl.get("1h", 0)), escr)
    escr_5m = escr - escr_1h

    pico = proveedor == "deepseek" and es_hora_pico(datos, ts)
    t = tarifa(datos, proveedor, modelo, entrada + lect + escr)
    if t is None:
        t = _del_catalogo(proveedor, modelo, catalogo)
        if t is not None:
            pico = False   # la tarifa de hora pico solo está en precios.yaml
    if t is None:
        return {"coste_usd": None, "hora_pico": pico, "tarifa": None,
                "escr_5m": escr_5m, "escr_1h": escr_1h}
    clave, m = t
    suf = "_pico" if pico else ""
    p_entrada = m["entrada" + suf]
    usd = (
        entrada * p_entrada
        + lect * m["cache_lect" + suf]
        + escr_5m * m.get("cache_escr_5m", p_entrada)
        + escr_1h * m.get("cache_escr_1h", p_entrada)
        + salida * m["salida" + suf]
    ) / MILLON
    return {"coste_usd": usd, "hora_pico": pico, "tarifa": clave,
            "escr_5m": escr_5m, "escr_1h": escr_1h}
