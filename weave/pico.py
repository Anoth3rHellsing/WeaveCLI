"""Alerta de hora pico: cuando lo que se va a usar es DeepSeek y está en su franja de tarifa doble.

No decide por el usuario: dice hasta cuándo dura la franja y qué hay en su lugar. Por defecto,
Claude (el modelo de Anthropic que la tabla de enrutado da a esa clase de tarea); y, si el
proyecto no es sensible, los modelos gratuitos de OpenRouter que trae el catálogo diario. Los
nombres salen de enrutado.md, precios.yaml y el catálogo: aquí no hay ninguno escrito a mano.
"""

from datetime import datetime, timezone

from weave import catalogo as _catalogo
from weave import chat as _chat
from weave import cola as _cola
from weave import enrutado as _enrutado
from weave import precios as _precios
from weave import proveedores as _proveedores

MAX_GRATIS = 8
CLASE_POR_DEFECTO = "principal"


def _claude(clase, chat, datos_precios, enrutado):
    """El modelo de Anthropic para esa clase: el que la tabla reserva a los proyectos sensibles."""
    if chat:
        modelo, esfuerzo = _chat.MODELO_SENSIBLE, _chat.ESFUERZO_SENSIBLE
        return {"proveedor": _enrutado._proveedor(datos_precios, modelo), "modelo": modelo, "esfuerzo": esfuerzo}
    enrutado = enrutado or _enrutado.leer()
    clase = clase if clase in enrutado["reglas"] else CLASE_POR_DEFECTO
    proveedor, modelo, esfuerzo = _enrutado.elegir(enrutado, datos_precios, clase, 0, True)
    return {"proveedor": proveedor, "modelo": modelo, "esfuerzo": esfuerzo}


def _gratis(chat, sensible, ruta_db):
    """Gratuitos de OpenRouter del catálogo (los que admiten herramientas primero). Para una tarea
    con herramientas no valen los que el catálogo marca sin ellas. Un proyecto sensible, ninguno
    (salvo que su dueño haya autorizado OpenRouter a mano)."""
    if not _proveedores.conocido("openrouter") or not _proveedores.permitido("openrouter", sensible):
        return []
    lista = [m for m in _catalogo.gratuitos(ruta_db) if chat or m.get("herramientas") is not False]
    return [{"proveedor": "openrouter", "modelo": m["id"], "nombre": m.get("nombre") or m["id"],
             "contexto": m.get("contexto"), "herramientas": m.get("herramientas"), "abierto": m.get("abierto")}
            for m in lista[:MAX_GRATIS]]


def alerta(proveedor, clase=None, sensible=False, chat=False, ruta_db=None, ahora=None, datos_precios=None, enrutado=None):
    """None si ese proveedor no está ahora en hora pico. Si lo está, lo que enseña el cliente:
    {proveedor, hasta_utc, minutos, texto, claude, gratis, sensible}."""
    if proveedor != _cola.PROVEEDOR_CON_PICO:
        return None
    datos_precios = datos_precios or _precios.leer()
    ahora = (ahora or datetime.now(timezone.utc)).astimezone(timezone.utc)
    fin = _cola.fin_del_pico(ahora, datos_precios)
    if fin is None:
        return None
    minutos = max(1, round((fin - ahora).total_seconds() / 60))
    return {"proveedor": proveedor, "hasta_utc": fin.isoformat(timespec="minutes"), "minutos": minutos,
            "texto": (f"{_proveedores.nombre(proveedor)} está en hora pico: cobra tarifa doble hasta las {fin:%H:%M} UTC "
                      f"(faltan {minutos} min). Mejor no usarlo ahora."),
            "claude": _claude(clase, chat, datos_precios, enrutado), "gratis": _gratis(chat, sensible, ruta_db),
            "sensible": bool(sensible)}


def estado(ruta_db=None, ahora=None, datos_precios=None):
    """Para los avisos fijos del cliente (tablero, ajustes): si hay hora pico ahora, de quién y qué usar."""
    a = alerta(_cola.PROVEEDOR_CON_PICO, ruta_db=ruta_db, ahora=ahora, datos_precios=datos_precios)
    return dict(a, activo=True) if a else {"activo": False, "proveedor": _cola.PROVEEDOR_CON_PICO}
