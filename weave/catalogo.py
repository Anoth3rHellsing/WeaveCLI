"""Catálogo diario de modelos de fuera de precios.yaml.

Dos fuentes públicas, sin clave:
- OpenRouter (`/api/v1/models`): sus modelos, con precio por token. Los gratuitos son los
  que anuncian precio 0 de entrada y de salida.
- models.dev (`/api.json`): el registro que usa Hermes para los metadatos; da modelos y
  precios del resto de proveedores (los que llevan `models_dev` en proveedores.yaml).

Se guarda recortado en `data/catalogo/*.json` y se refresca una vez al día (`Diario`, o
`weave catalogo --refrescar`). Nada de aquí se inventa: lo que la fuente no da queda en None,
y un coste calculado con estos precios lleva su origen (`tarifa`: «openrouter» o «models.dev»).

Lo que llega de la red no es de fiar: tamaño acotado, solo HTTPS al mismo host, y cada
identificador se valida antes de guardarse (acabará como argumento de `hermes -m`).
"""

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from weave import proveedores as _proveedores
from weave import registro as _registro

URL_OPENROUTER = "https://openrouter.ai/api/v1/models"
URL_MODELS_DEV = "https://models.dev/api.json"
FUENTES = ("openrouter", "models_dev")
CADUCA_S = 24 * 3600
MAX_BYTES = 32 * 1024 * 1024
ESPERA_S = 40
MAX_MODELOS = 4000        # por fuente y proveedor: un catálogo desbocado no llena el disco
PRECIO_MAX = 100_000.0    # USD por millón: por encima, la fuente trae un error y no un precio
ESFUERZOS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")


class ErrorCatalogo(Exception):
    pass


def carpeta(ruta_db=None):
    """Junto a la base que se use. Sin base dada, `WEAVE_CATALOGO` la cambia (los tests la
    apuntan a una carpeta vacía para no depender del catálogo de este equipo)."""
    if ruta_db is None and os.environ.get("WEAVE_CATALOGO"):
        return Path(os.environ["WEAVE_CATALOGO"])
    return Path(ruta_db or _registro.RUTA_DB).resolve().parent / "catalogo"


def _archivo(fuente, ruta_db=None):
    if fuente not in FUENTES:
        raise ErrorCatalogo(f"Fuente desconocida: {fuente}.")
    return carpeta(ruta_db) / f"{fuente}.json"


# ---------- red ----------

class _SinSalirDelHost(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        antes, despues = urlparse(req.full_url), urlparse(newurl)
        if despues.scheme != "https" or despues.hostname != antes.hostname:
            raise urllib.error.HTTPError(newurl, code, "redirección a otro sitio: no se sigue", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def bajar(url, max_bytes=MAX_BYTES, espera=ESPERA_S):
    """El cuerpo de `url` (solo https, sin salir del host, con tope de tamaño). No manda ninguna clave."""
    if urlparse(url).scheme != "https":
        raise ErrorCatalogo("Solo se baja por HTTPS.")
    pet = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "weave-catalogo"})
    try:
        with urllib.request.build_opener(_SinSalirDelHost).open(pet, timeout=espera) as r:
            datos = r.read(max_bytes + 1)
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise ErrorCatalogo(f"No pude bajar {urlparse(url).hostname}: {getattr(e, 'reason', None) or e}")
    if len(datos) > max_bytes:
        raise ErrorCatalogo(f"La respuesta de {urlparse(url).hostname} pasa de {max_bytes // 1048576} MB.")
    return datos


# ---------- normalizar ----------

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _texto(v, largo=140):
    return _CONTROL.sub(" ", str(v or "")).strip()[:largo]


def _usd_millon(v, factor=1.0):
    """Un precio en USD por millón de tokens, o None si falta o no es un precio (OpenRouter usa -1
    para los modelos que enrutan a otros y no tienen precio fijo)."""
    try:
        n = float(v) * factor
    except (TypeError, ValueError):
        return None
    if n != n or n < 0 or n > PRECIO_MAX:
        return None
    return round(n, 6)


def _entero(v):
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if 0 < n < 10 ** 9 else None


def _esfuerzos(valores):
    out = [e for e in (valores or []) if isinstance(e, str) and e in ESFUERZOS]
    return out or None


def _modelo(mid, nombre, entrada, salida, cache_lect, escr_5m, escr_1h, contexto, herramientas, esfuerzos, texto=True,
            abierto=None):
    """`abierto`: True si la fuente dice que es de pesos abiertos, False si dice que no, None si no lo dice."""
    return {"id": mid, "nombre": _texto(nombre) or mid, "entrada": entrada, "salida": salida, "cache_lect": cache_lect,
            "cache_escr_5m": escr_5m, "cache_escr_1h": escr_1h, "contexto": contexto,
            "gratis": entrada == 0 and salida == 0, "herramientas": herramientas, "esfuerzos": esfuerzos,
            "texto": bool(texto), "abierto": abierto if isinstance(abierto, bool) else None}


def normalizar_openrouter(crudo):
    """La respuesta de /api/v1/models → lista de modelos. Los precios vienen por token."""
    if not isinstance(crudo, dict) or not isinstance(crudo.get("data"), list):
        raise ErrorCatalogo("OpenRouter no devolvió una lista de modelos.")
    out, vistos = [], set()
    for m in crudo["data"]:
        if not isinstance(m, dict) or not _proveedores.modelo_valido(m.get("id")) or m["id"] in vistos:
            continue
        pr = m.get("pricing") if isinstance(m.get("pricing"), dict) else {}
        arq = m.get("architecture") if isinstance(m.get("architecture"), dict) else {}
        salidas = arq.get("output_modalities")
        params = m.get("supported_parameters") if isinstance(m.get("supported_parameters"), list) else None
        raz = m.get("reasoning") if isinstance(m.get("reasoning"), dict) else {}
        por_peticion = _usd_millon(pr.get("request"))
        entrada, salida = _usd_millon(pr.get("prompt"), 1e6), _usd_millon(pr.get("completion"), 1e6)
        if por_peticion:      # cobra además por petición: no es gratis aunque los tokens salgan a 0
            entrada = entrada or None
        vistos.add(m["id"])
        out.append(_modelo(m["id"], m.get("name"), entrada, salida,
                           _usd_millon(pr.get("input_cache_read"), 1e6), _usd_millon(pr.get("input_cache_write"), 1e6),
                           _usd_millon(pr.get("input_cache_write_1h"), 1e6), _entero(m.get("context_length")),
                           ("tools" in params) if params is not None else None,
                           _esfuerzos(raz.get("supported_efforts")),
                           texto=not isinstance(salidas, list) or "text" in salidas, abierto=m.get("is_open_weight")))
        if len(out) >= MAX_MODELOS:
            break
    return out


def normalizar_models_dev(crudo, mapa):
    """api.json de models.dev → {proveedor de Hermes: [modelos]}. `mapa`: {id de Hermes: id en
    models.dev}. Los precios ya vienen por millón."""
    if not isinstance(crudo, dict):
        raise ErrorCatalogo("models.dev no devolvió un objeto.")
    out = {}
    for hermes, origen in mapa.items():
        p = crudo.get(origen)
        modelos = p.get("models") if isinstance(p, dict) else None
        if not isinstance(modelos, dict):
            continue
        lista = []
        for mid, m in modelos.items():
            if not isinstance(m, dict) or not _proveedores.modelo_valido(mid):
                continue
            c = m.get("cost") if isinstance(m.get("cost"), dict) else {}
            mods = m.get("modalities") if isinstance(m.get("modalities"), dict) else {}
            salidas = mods.get("output")
            esf = None
            for op in m.get("reasoning_options") or []:
                if isinstance(op, dict) and op.get("type") == "effort":
                    esf = _esfuerzos(op.get("values"))
            lista.append(_modelo(mid, m.get("name"), _usd_millon(c.get("input")), _usd_millon(c.get("output")),
                                 _usd_millon(c.get("cache_read")), _usd_millon(c.get("cache_write")), None,
                                 _entero((m.get("limit") or {}).get("context") if isinstance(m.get("limit"), dict) else None),
                                 m.get("tool_call") if isinstance(m.get("tool_call"), bool) else None, esf,
                                 texto=not isinstance(salidas, list) or "text" in salidas, abierto=m.get("open_weights")))
            if len(lista) >= MAX_MODELOS:
                break
        if lista:
            out[hermes] = lista
    return out


def mapa_models_dev(datos_proveedores=None):
    datos = datos_proveedores if datos_proveedores is not None else _proveedores.leer()
    return {pid: str(p["models_dev"]) for pid, p in datos.items() if p.get("models_dev")}


# ---------- guardar y leer ----------

_cerrojo = threading.Lock()
_memoria = {}   # ruta → (mtime, contenido)


def _escribir(ruta, contenido):
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(f".tmp{os.getpid()}")
    tmp.write_text(json.dumps(contenido, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, ruta)


def _leer(fuente, ruta_db=None):
    ruta = _archivo(fuente, ruta_db)
    try:
        mtime = ruta.stat().st_mtime
    except OSError:
        return None
    with _cerrojo:
        c = _memoria.get(str(ruta))
        if c is not None and c[0] == mtime:
            return c[1]
    try:
        contenido = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(contenido, dict) or not isinstance(contenido.get("proveedores"), dict):
        return None
    for lista in contenido["proveedores"].values():   # índice por id: el coste se mira en cada llamada
        if not isinstance(lista, list):
            return None
    contenido["_indice"] = {p: {m["id"]: m for m in lista if isinstance(m, dict) and "id" in m}
                            for p, lista in contenido["proveedores"].items()}
    with _cerrojo:
        _memoria[str(ruta)] = (mtime, contenido)
    return contenido


def _ahora():
    return datetime.now(timezone.utc)


def refrescar(ruta_db=None, fuentes=FUENTES, bajar=bajar, ahora=None):
    """Baja y guarda las fuentes pedidas. Un fallo en una no toca lo que ya había guardado de
    ella. Devuelve {fuente: {ok, modelos, error}}."""
    ahora = (ahora or _ahora()).isoformat(timespec="seconds")
    res = {}
    for fuente in fuentes:
        try:
            if fuente == "openrouter":
                crudo = json.loads(bajar(URL_OPENROUTER))
                provs = {"openrouter": normalizar_openrouter(crudo)}
                url = URL_OPENROUTER
            else:
                crudo = json.loads(bajar(URL_MODELS_DEV))
                provs = normalizar_models_dev(crudo, mapa_models_dev())
                url = URL_MODELS_DEV
            n = sum(len(v) for v in provs.values())
            if not n:
                raise ErrorCatalogo("la fuente contestó sin ningún modelo válido")
            _escribir(_archivo(fuente, ruta_db), {"ts": ahora, "fuente": url, "proveedores": provs})
            res[fuente] = {"ok": True, "modelos": n, "error": None}
        except (ErrorCatalogo, ValueError, OSError) as e:
            res[fuente] = {"ok": False, "modelos": 0, "error": str(e)[:300]}
            _anotar_fallo(fuente, ruta_db, ahora, res[fuente]["error"])
    return res


def _anotar_fallo(fuente, ruta_db, ahora, error):
    """El último intento fallido, aparte: así el reintento espera y el catálogo bueno no se pisa."""
    try:
        _escribir(carpeta(ruta_db) / f"{fuente}.fallo.json", {"ts": ahora, "error": error})
    except OSError:
        pass


def _edad_s(ts, ahora=None):
    try:
        return max(0.0, ((ahora or _ahora()) - datetime.fromisoformat(ts)).total_seconds())
    except (TypeError, ValueError):
        return None


def estado(ruta_db=None, ahora=None):
    """{fuente: {ts, modelos, gratis, caducado, error}} de lo que hay guardado."""
    out = {}
    for fuente in FUENTES:
        c = _leer(fuente, ruta_db)
        fallo = None
        try:
            fallo = json.loads((carpeta(ruta_db) / f"{fuente}.fallo.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        edad = _edad_s(c["ts"], ahora) if c else None
        modelos = [m for lista in c["proveedores"].values() for m in lista] if c else []
        # un fallo más viejo que el último catálogo bueno ya no cuenta
        error = fallo.get("error") if isinstance(fallo, dict) and (not c or str(fallo.get("ts")) > str(c["ts"])) else None
        out[fuente] = {"ts": c["ts"] if c else None, "modelos": len(modelos),
                       "gratis": sum(1 for m in modelos if m.get("gratis") and m.get("texto")),
                       "caducado": edad is None or edad > CADUCA_S, "error": error,
                       "ultimo_intento": fallo.get("ts") if isinstance(fallo, dict) and error else None}
    return out


def _fuente_de(proveedor):
    return "openrouter" if proveedor == "openrouter" else "models_dev"


def modelos(proveedor, ruta_db=None):
    """Los modelos guardados de ese proveedor de Hermes ([] si no hay catálogo)."""
    c = _leer(_fuente_de(proveedor), ruta_db)
    return list(c["proveedores"].get(proveedor) or []) if c else []


def modelo(proveedor, mid, ruta_db=None):
    c = _leer(_fuente_de(proveedor), ruta_db)
    return c["_indice"].get(proveedor, {}).get(mid) if c else None


def buscar(proveedor=None, q="", gratis=False, ruta_db=None, limite=300, abiertos=False):
    """Modelos de texto que casan con todas las palabras de `q` (en el id o el nombre). `abiertos`
    deja solo los que la fuente marca como de pesos abiertos."""
    palabras = [p for p in str(q or "").lower().split() if p]
    out = []
    for fuente in FUENTES:
        c = _leer(fuente, ruta_db)
        for prov, lista in (c["proveedores"].items() if c else ()):
            if proveedor and prov != proveedor:
                continue
            for m in lista:
                if not m.get("texto") or (gratis and not m.get("gratis")) or (abiertos and m.get("abierto") is not True):
                    continue
                donde = (m["id"] + " " + m.get("nombre", "")).lower()
                if all(p in donde for p in palabras):
                    out.append(dict(m, proveedor=prov))
    out.sort(key=lambda m: (not m["gratis"], m["proveedor"], m["id"]))
    return out[:limite]


def gratuitos(ruta_db=None):
    """Los modelos gratuitos de OpenRouter (texto), con los que admiten herramientas primero."""
    lista = [dict(m, proveedor="openrouter") for m in modelos("openrouter", ruta_db) if m.get("gratis") and m.get("texto")]
    lista.sort(key=lambda m: (m.get("herramientas") is not True, m["id"]))
    return lista


def tarifa(proveedor, mid, ruta_db=None):
    """(origen, precios) con las claves que usa weave/coste.py, o None si el catálogo no trae
    ese modelo o no trae su precio de entrada y de salida."""
    m = modelo(proveedor, mid, ruta_db)
    if not m or m.get("entrada") is None or m.get("salida") is None:
        return None
    t = {"entrada": m["entrada"], "salida": m["salida"],
         "cache_lect": m["cache_lect"] if m.get("cache_lect") is not None else m["entrada"]}
    for k in ("cache_escr_5m", "cache_escr_1h"):
        if m.get(k) is not None:
            t[k] = m[k]
    if "cache_escr_1h" not in t and "cache_escr_5m" in t:
        t["cache_escr_1h"] = t["cache_escr_5m"]
    return ("openrouter" if proveedor == "openrouter" else "models.dev"), t


# ---------- el refresco diario ----------

class Diario(threading.Thread):
    """Refresca el catálogo cuando pasa de un día. Mira cada hora; tras un fallo espera a la
    siguiente hora (no insiste). `activo()` deja apagarlo desde los ajustes."""

    def __init__(self, ruta_db=None, activo=lambda: True, cada=3600, refrescar=refrescar, arranque=5):
        super().__init__(daemon=True, name="weave-catalogo")
        self.ruta_db, self.activo, self.cada, self._refrescar = ruta_db, activo, cada, refrescar
        self.arranque = arranque   # la primera pasada, poco después de abrir: no retrasa el arranque
        self.fin = threading.Event()

    def pendientes(self, ahora=None):
        """Las fuentes que toca bajar: caducadas y sin un intento fallido en la última hora."""
        ahora = ahora or _ahora()
        out = []
        for fuente, e in estado(self.ruta_db, ahora).items():
            reciente = _edad_s(e["ultimo_intento"], ahora) if e["ultimo_intento"] else None
            if e["caducado"] and not (reciente is not None and reciente < self.cada):
                out.append(fuente)
        return out

    def una_pasada(self):
        try:
            if not self.activo():
                return {}
            toca = self.pendientes()
            return self._refrescar(self.ruta_db, toca) if toca else {}
        except Exception as e:   # el hilo no muere por un día malo
            return {"error": str(e)}

    def run(self):
        espera = self.arranque
        while not self.fin.wait(espera):
            self.una_pasada()
            espera = self.cada

    def parar(self):
        self.fin.set()
