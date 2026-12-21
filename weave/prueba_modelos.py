"""Prueba de los modelos gratuitos: un «hola» a cada uno, de uno en uno y con pausa.

Sirve para saber cuáles contestan hoy (un gratuito de OpenRouter puede estar caído o saturado
sin que sea cosa de Weave). Va directo a la API del proveedor (`weave/directo.py`), sin Hermes:
no abre ninguna sesión ni tarea, y no toca ningún proyecto. Nunca dos a la vez: entre un modelo
y el siguiente se espera `PAUSA_S`, para no chocar con los límites del proveedor.

Lo último que salió queda en `data/prueba_modelos.json`.
"""
import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from weave import catalogo as _catalogo
from weave import directo as _directo
from weave import proveedores as _proveedores
from weave import registro as _registro

PROVEEDOR = "openrouter"
SALUDO = "hola"
PAUSA_S = 30          # entre un modelo y el siguiente
ESPERA_S = 60         # sin datos de un modelo durante este tiempo, se da por caído
ARCHIVO = "prueba_modelos.json"
LARGO_DETALLE = 240


class ErrorPrueba(Exception):
    """Algo que se le cuenta al usuario tal cual."""


def _ahora():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _una_linea(texto, largo=LARGO_DETALLE):
    return " ".join(str(texto).split())[:largo]


class Prueba:
    """Una prueba a la vez. `llamar`, `modelos` y `con_clave` se cambian en los tests, que no
    salen a internet."""

    def __init__(self, ruta_db=None, llamar=_directo.llamar, pausa=PAUSA_S, modelos=None, con_clave=None):
        self.ruta_db = Path(ruta_db or _registro.RUTA_DB)
        self.llamar = llamar
        self.pausa = pausa
        self._modelos = modelos or (lambda: _catalogo.gratuitos(self.ruta_db))
        self._con_clave = con_clave or self._hay_clave
        self._candado = threading.Lock()
        self._alto = threading.Event()
        self._hilo = None
        self._e = None

    # ---------- estado ----------
    @property
    def archivo(self):
        return self.ruta_db.parent / ARCHIVO

    @staticmethod
    def _hay_clave():
        variable = (_proveedores.leer().get(PROVEEDOR) or {}).get("clave_env")
        return bool(variable and _directo.clave(variable))

    def _guardado(self):
        try:
            e = json.loads(self.archivo.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(e, dict) or not isinstance(e.get("resultados"), list):
            return None
        # lo que quedó a medias al cerrar Weave ya no está en marcha
        e["activa"], e["ahora"] = False, None
        return e

    def _guardar(self):
        try:
            self.archivo.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.archivo.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._e, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.archivo)
        except OSError:
            pass   # la prueba sigue: solo se pierde el recuerdo para la próxima vez

    def estado(self):
        """{activa, empezo, acabo, parada, aviso, pausa, total, hechos, ahora, restante_s,
        resultados: [{modelo, nombre, estado: pendiente|ok|fallo, detalle, segundos, ts}]}"""
        with self._candado:
            e = json.loads(json.dumps(self._e)) if self._e else self._guardado()
        if not e:
            return {"activa": False, "empezo": None, "acabo": None, "parada": False, "aviso": None, "pausa": self.pausa,
                    "total": 0, "hechos": 0, "ahora": None, "restante_s": 0, "resultados": []}
        hechos = sum(1 for r in e["resultados"] if r.get("estado") != "pendiente")
        e.update(pausa=self.pausa, total=len(e["resultados"]), hechos=hechos,
                 restante_s=(len(e["resultados"]) - hechos) * self.pausa if e.get("activa") else 0)
        return e

    # ---------- empezar y parar ----------
    def empezar(self):
        with self._candado:
            if self._hilo is not None and self._hilo.is_alive():
                raise ErrorPrueba("Ya hay una prueba de modelos en marcha.")
            lista = [m for m in self._modelos() if m.get("id")]
            if not lista:
                raise ErrorPrueba("No hay modelos gratuitos en el catálogo: refresca el catálogo primero.")
            if not self._con_clave():
                raise ErrorPrueba("Falta la clave de OpenRouter (OPENROUTER_API_KEY) en el .env de Hermes: "
                                  "sin ella no se puede probar ningún modelo.")
            self._alto = threading.Event()
            self._e = {"activa": True, "empezo": _ahora(), "acabo": None, "parada": False, "aviso": None, "ahora": None,
                       "resultados": [{"modelo": m["id"], "nombre": str(m.get("nombre") or m["id"]), "estado": "pendiente",
                                       "detalle": "", "segundos": None, "ts": None} for m in lista]}
            self._guardar()
            self._hilo = threading.Thread(target=self._correr, args=(self._alto,), name="weave-prueba-modelos", daemon=True)
            self._hilo.start()
        return self.estado()

    def parar(self):
        self._alto.set()
        return self.estado()

    def esperar(self, segundos=None):
        """Para los tests: espera a que la prueba acabe."""
        if self._hilo is not None:
            self._hilo.join(segundos)

    # ---------- la prueba ----------
    def _uno(self, modelo):
        """(estado, detalle, segundos, cortar) de un «hola» a ese modelo."""
        desde = time.monotonic()
        try:
            r = self.llamar(PROVEEDOR, modelo, [{"role": "user", "content": SALUDO}], "none", espera=ESPERA_S)
        except _directo.ErrorDirecto as e:
            texto = _una_linea(e)
            # una clave rechazada falla igual en todos: no tiene sentido seguir
            return "fallo", texto, time.monotonic() - desde, "rechazó la clave" in texto
        except Exception as e:   # un fallo raro en un modelo no corta la prueba de los demás
            return "fallo", f"error inesperado ({type(e).__name__})", time.monotonic() - desde, False
        segundos = r.get("duracion") or (time.monotonic() - desde)
        texto = _una_linea(r.get("texto") or "", 80)
        if not texto:
            return "fallo", "contestó sin texto", segundos, False
        return "ok", texto, segundos, False

    def _correr(self, alto):
        total = len(self._e["resultados"])
        for i in range(total):
            if alto.is_set():
                break
            with self._candado:
                fila = self._e["resultados"][i]
                self._e["ahora"] = fila["modelo"]
            estado, detalle, segundos, cortar = self._uno(fila["modelo"])
            with self._candado:
                fila.update(estado=estado, detalle=detalle, segundos=round(segundos, 1), ts=_ahora())
                self._e["ahora"] = None
                if cortar:
                    self._e["aviso"] = "OpenRouter rechazó la clave: la prueba se cortó en el primer modelo."
                self._guardar()
            if cortar:
                break
            if i < total - 1 and alto.wait(self.pausa):
                break
        with self._candado:
            self._e.update(activa=False, ahora=None, acabo=_ahora(),
                           parada=alto.is_set() and any(r["estado"] == "pendiente" for r in self._e["resultados"]))
            self._guardar()
