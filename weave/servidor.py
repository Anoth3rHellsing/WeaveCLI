"""Servidor del cliente de Weave (librería estándar, solo 127.0.0.1).

Protecciones, porque esta API lanza agentes que gastan dinero y ejecutan código:
- escucha solo en 127.0.0.1 y exige un Host local (contra DNS rebinding);
- todo POST exige la cabecera `X-Weave: 1` y JSON: una web de otro origen no
  puede mandarla sin un preflight CORS, que aquí nunca se concede.

Rutas (JSON salvo la primera):
  GET  /                              la página (weave/vista/panel.html)
  GET  /api/resumen?excluir=a,b       gasto, sombra y fugas
  GET  /api/modelos                   modelos, proveedores (con su color) y esfuerzos para elegir a mano
  GET  /api/ajustes                   POST: {seleccion_automatica?, modelo_code?, modelo_chat?, orquestador?, escalada?, favoritos?}
  GET  /api/exito?dias=N              tasa de éxito (tests en verde) por clase, modelo y esfuerzo
  GET  /api/catalogo?proveedor=&q=&gratis=1   modelos del catálogo diario (OpenRouter y models.dev)
  POST /api/catalogo/refrescar        vuelve a bajar el catálogo ya
  GET  /api/modelos/prueba            POST: manda un «hola» a cada gratuito, de uno en uno · POST .../parar
  GET  /api/proyectos                 POST: {ruta, comando_tests}
  POST /api/proyectos/<id>/sensible   {sensible: bool}
  POST /api/proyectos/<id>/autorizar  {proveedor, autorizar: bool, confirmo: true} → el usuario deja (o deja de dejar) que
                                      un proyecto sensible salga también a ese proveedor
  POST /api/proyectos/<id>/tests      {comando}
  POST /api/enrutar                   {proyecto_id, texto} → lo que elegiría Weave
  GET  /api/tareas                    POST: {proyecto_id, texto, manual?: {proveedor?, modelo, esfuerzo?}, orquestar?}
  GET  /api/tareas/<id>
  GET  /api/tareas/<id>/eventos?desde=N
  GET  /api/tareas/<id>/diff
  POST /api/tareas/<id>/mensaje       {texto}
  POST /api/tareas/<id>/parar | tests | fusionar | descartar
  POST /api/tareas/<id>/presupuesto   {usd?, vueltas?} (null quita el tope) → cómo va la tarea contra sus topes
  GET  /api/cola                      la cola en su orden de salida, qué la retiene y cuánto puede costar (rango)
  POST /api/tareas/<id>/lanzar        saca la tarea de la cola y la arranca ya
  GET  /api/pico                      ¿hora pico de DeepSeek ahora?: hasta cuándo y qué usar en su lugar (Claude, gratuitos de OpenRouter)
  GET  /api/progreso                  por proyecto: tareas verificadas por tests (lo único que cuenta), sin tests, en rojo y pendientes
  GET  /api/tutorial                  los pasos de «crea tu primer proyecto», cuál toca y lo que cuesta (estimación)
  GET  /api/kanban                    el tablero de Hermes (su kanban); POST: {titulo, cuerpo?, asignado?} crea una tarjeta
  POST /api/paquete                   bugs y valoraciones → bugs/paquete-*.md
"""

import hashlib
import json
import mimetypes
import os
import re
import socket
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

from weave import actualizar as _actualizar
from weave import ajustes as _ajustes
from weave import autorizacion as _autorizacion
from weave import catalogo as _catalogo
from weave import prueba_modelos as _prueba_modelos
from weave import chat as _chat
from weave import cine as _cine
from weave import cola as _cola
from weave import ejecutor as _ejecutor
from weave import entrevista as _entrevista
from weave import exito as _exito
from weave import github as _github
from weave import kanban as _kanban
from weave import modulos as _modulos
from weave import orquestador as _orquestador
from weave import panel as _panel
from weave import pico as _pico
from weave import precios as _precios
from weave import presupuesto as _presupuesto
from weave import progreso as _progreso
from weave import proveedores as _proveedores
from weave import proyecto as _proyecto
from weave import ramas as _ramas
from weave import registro as _registro
from weave import reinicio as _reinicio
from weave import salud as _salud
from weave import tareas as _tareas
from weave import visor as _visor
from weave import workshop as _workshop

ESFUERZOS = ["none", "low", "medium", "high", "max"]
MAX_DIFF = 300_000
MAX_CUERPO = 1_200_000  # los datos de un módulo llegan a 1 MB
MAX_CUERPO_BACKEND = 8 * 1024 * 1024  # una llamada al backend de un módulo: un trozo de archivo de ~5 MB en base64
MAX_DESCARTE = 64 * 1024 * 1024       # hasta aquí se lee una petición rechazada, para poder contestarla
COMANDO_TESTS_NUCLEO = "python -m unittest discover -s tests -t ."
DIR_CAPTURAS = _panel.RAIZ / "data" / "capturas"
TIPOS = {".html": "text/html", ".htm": "text/html", ".js": "text/javascript", ".mjs": "text/javascript",
         ".css": "text/css", ".json": "application/json", ".svg": "image/svg+xml", ".png": "image/png",
         ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
         ".ico": "image/x-icon", ".wasm": "application/wasm", ".txt": "text/plain", ".md": "text/plain",
         ".woff2": "font/woff2", ".woff": "font/woff", ".ttf": "font/ttf", ".mp3": "audio/mpeg",
         ".wav": "audio/wav", ".ogg": "audio/ogg", ".mp4": "video/mp4", ".webm": "video/webm"}


def _tipo(ruta):
    t = TIPOS.get(Path(ruta).suffix.lower()) or mimetypes.guess_type(str(ruta))[0] or "application/octet-stream"
    return t + "; charset=utf-8" if t.startswith("text/") or t in ("application/json", "image/svg+xml") else t


def _base_origen(con, origen):
    """Carpeta de un origen del visor: «p3» = el proyecto 3, «t5» = la rama de la tarea 5 (o su proyecto si ya cerró)."""
    m = re.fullmatch(r"([pt])(\d+)", origen or "")
    if not m:
        raise ErrorUsuario("Origen no válido (p<proyecto> o t<tarea>).")
    if m[1] == "p":
        p = _tareas.proyecto(con, int(m[2]))
        if p is None:
            raise ErrorUsuario("No existe ese proyecto.")
        return Path(p["ruta"])
    t = _tareas.tarea(con, int(m[2]))
    if t is None:
        raise ErrorUsuario("No existe esa tarea.")
    return Path(t["worktree"]) if t["worktree"] and Path(t["worktree"]).is_dir() else Path(t["proyecto_ruta"])


def _es_de_modulos(ruta, mods):
    try:
        return Path(ruta).resolve() == mods.ruta.resolve()
    except OSError:
        return False


def _base_tarea_modulos(con, tid, mods):
    """La carpeta de la rama de una tarea del proyecto de módulos (vista previa antes de fusionar)."""
    if tid in (None, ""):
        return None
    t = _tareas.tarea(con, int(tid))
    if t is None or not _es_de_modulos(t["proyecto_ruta"], mods):
        raise ErrorUsuario("Esa tarea no es del proyecto de módulos.")
    return Path(t["worktree"]) if t["worktree"] and Path(t["worktree"]).is_dir() else Path(t["proyecto_ruta"])


class ErrorUsuario(Exception):
    """Algo que el usuario puede arreglar: se devuelve como 400 con el mensaje."""


def _proyecto_json(p, con=None):
    """`con`: con ella, también lo que el usuario autorizó a mano si el proyecto es sensible."""
    ruta = Path(p["ruta"])
    d = dict(p)
    d["existe"] = ruta.is_dir()
    d["sensible"] = (ruta / _proyecto.MARCA_SENSIBLE).exists()
    d["autorizados"] = _autorizacion.detalle(con, ruta) if con is not None and d["sensible"] else []
    try:
        d["rama_actual"] = _ramas.rama_actual(ruta) if d["existe"] else None
    except _ramas.ErrorGit:
        d["rama_actual"] = None
    d["cine"] = d["existe"] and _cine.es_cine(ruta)   # un proyecto de películas: sus tareas viven en la sección CINE
    d["github"] = d["remoto"] = None
    d["con_remoto"] = False
    if d["existe"] and d["rama_actual"]:
        try:  # solo lo que ya sabe git en local, sin red. La URL del remoto no sale de aquí: puede llevar credenciales.
            d["con_remoto"] = bool(_github.remoto(ruta))
            if d["con_remoto"]:
                d["github"] = _github.remoto_github(ruta)
                d["remoto"] = _github.estado_remoto(ruta, d["rama_actual"])
        except (_github.ErrorGitHub, ValueError):
            pass
    return d


def _rescatar(con, t, ej, gracia=20):
    """Una tarea 'trabajando' sin hilo ni proceso vivo se colgó (p. ej. murió al arrancar):
    se marca parada para poder seguirla. La gracia cubre el instante entre marcarla y lanzar el hilo."""
    if t["estado"] not in _tareas.ABIERTAS or ej.trabajando(t["id"]):
        return t
    from datetime import datetime, timezone
    edad = (datetime.now(timezone.utc) - datetime.fromisoformat(t["actualizada"])).total_seconds()
    if edad < gracia:
        return t
    msg = "La vuelta se cortó sin terminar: no hay ningún proceso trabajando en ella. Escribe de nuevo para continuar."
    _tareas.actualizar(con, t["id"], estado="parada", error=msg)
    _tareas.evento(con, t["id"], "error", msg)
    return _tareas.tarea(con, t["id"])


_ULTIMA_PURGA = [0.0]


def _purgar_si_toca(con, cada=3600):
    """Limpieza automática de las archivadas de más de DIAS_ARCHIVO días; como mucho una vez por hora."""
    if time.monotonic() - _ULTIMA_PURGA[0] < cada and _ULTIMA_PURGA[0]:
        return 0
    _ULTIMA_PURGA[0] = time.monotonic()
    return _tareas.purgar_archivadas(con)


_LINEAS = {}          # tarea → (clave, último evento, cuándo, (más, menos))
LINEAS_TRABAJANDO_S = 4   # mientras trabaja, el diff se recuenta como mucho cada tantos segundos
LINEAS_QUIETA_S = 30      # y quieta, solo si hay eventos nuevos o pasó este rato (un commit a mano)


def _lineas_de(con, t, trabajando):
    """(añadidas, quitadas) de la rama de la tarea. El cliente pide la tarea abierta cada segundo y
    cada cuenta es un `git diff`: se guarda y solo se repite cuando puede haber cambiado."""
    ultimo = con.execute("SELECT MAX(id) FROM eventos WHERE tarea_id = ?", (t["id"],)).fetchone()[0]
    clave, ahora = (t["rama"], t["base"], t["estado"]), time.monotonic()
    v = _LINEAS.get(t["id"])
    if v and v[0] == clave:
        edad = ahora - v[2]
        if edad < LINEAS_TRABAJANDO_S if trabajando else (v[1] == ultimo and edad < LINEAS_QUIETA_S):
            return v[3]
    r = _ramas.lineas_cambiadas(t["proyecto_ruta"], t["rama"], t["base"])
    if len(_LINEAS) > 500:
        _LINEAS.clear()
    _LINEAS[t["id"]] = (clave, ultimo, ahora, r)
    return r


def _tarea_json(con, t, ej, ids_upgrades=(), ids_cine=(), costes=None):
    """`costes`: lo que devuelve tareas.costes() para la lista entera (una consulta para todas);
    sin él, se calcula el de esta tarea."""
    if t["estado"] in _tareas.ABIERTAS:
        t = _rescatar(con, _tareas.tarea(con, t["id"]), ej)
    d = dict(t)
    d["seccion"] = _tareas.seccion_de(t, ids_upgrades, ids_cine)
    d.update((costes if costes is not None else _tareas.costes(con, [t]))[t["id"]])
    d["trabajando"] = ej.trabajando(t["id"])
    # proveedores que el usuario autorizó a mano para su proyecto sensible (los ofrece «escalar»)
    # (solo en el detalle de una tarea: la lista no trae ni la marca ni la ruta del proyecto)
    d["autorizados"] = _autorizacion.vigentes(con, d["proyecto_ruta"]) if d.get("sensible") and d.get("proyecto_ruta") else []
    return d


class Manejador(BaseHTTPRequestHandler):
    server_version = "Weave/0.2"
    ruta_db = _registro.RUTA_DB
    dir_bugs = _panel.DIR_BUGS
    dir_capturas = DIR_CAPTURAS
    ejecutor = None  # se pone en servir(); los tests ponen uno con un Hermes falso
    despachador = None  # el de la cola (weave/cola.py); se pone en servir()
    modulos = _modulos.Modulos()
    # El propio repo de Weave: el proyecto «núcleo» de la automejora. En una copia de rescate
    # (guardian.py), el núcleo es la instalación rota que hay que reparar, no la copia.
    raiz_weave = Path(os.environ.get("WEAVE_REPARAR") or _panel.RAIZ)
    puerto_contenido = None  # el segundo origen (módulos y visor); None si no arrancó
    navegador = None  # para las capturas; None: se busca Edge o Chrome

    def log_message(self, *_):
        pass

    # ---------- respuesta ----------
    def _enviar(self, codigo, cuerpo, tipo="application/json; charset=utf-8", csp=None):
        datos = cuerpo if isinstance(cuerpo, bytes) else cuerpo.encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(datos)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        # nadie enmarca el cliente (otra web abierta en el navegador podría ponerlo en un iframe
        # invisible y llevar los clics del usuario a sus botones)
        self.send_header("Content-Security-Policy", csp or "frame-ancestors 'self'")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.end_headers()
        self.wfile.write(datos)

    def _json(self, codigo, obj):
        self._enviar(codigo, json.dumps(obj, ensure_ascii=False, default=str))

    def _texto(self, codigo, texto):
        self._enviar(codigo, texto, "text/plain; charset=utf-8")

    # ---------- seguridad ----------
    def _host_local(self):
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
        return host in ("127.0.0.1", "localhost", "::1")

    def _cuerpo(self, maximo=MAX_CUERPO):
        try:
            largo = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            largo = -1
        if largo < 0:   # leer «-1» esperaría hasta que el cliente cerrara la conexión
            self.close_connection = True
            raise ErrorUsuario("Content-Length no válido.")
        if largo > maximo:
            # Hay que leer lo que el cliente está mandando antes de contestar: si no, la conexión
            # se corta a media subida y el navegador solo ve «Failed to fetch», sin el motivo.
            queda = largo
            if largo > MAX_DESCARTE:
                self.close_connection = True
                queda = 0
            while queda > 0:
                trozo = self.rfile.read(min(queda, 1 << 16))
                if not trozo:
                    break
                queda -= len(trozo)
            raise ErrorUsuario(f"La petición pesa {largo / 1048576:.1f} MB y el máximo aquí es "
                               f"{maximo / 1048576:.1f} MB.")
        crudo = self.rfile.read(largo)  # se lee siempre: si no, Windows corta la conexión al rechazar
        if self.headers.get("X-Weave") != "1":
            raise PermissionError("falta la cabecera X-Weave")
        if "application/json" not in (self.headers.get("Content-Type") or ""):
            raise PermissionError("solo se acepta JSON")
        try:
            return json.loads(crudo or b"{}")
        except json.JSONDecodeError:
            raise ErrorUsuario("JSON no válido")

    # ---------- enrutado ----------
    def do_GET(self):
        self._despachar("GET")

    def do_POST(self):
        self._despachar("POST")

    def do_PUT(self):
        self._despachar("PUT")

    def do_DELETE(self):
        self._despachar("DELETE")

    def _despachar(self, metodo):
        if not self._host_local():
            return self._texto(403, "Host no permitido.")
        url = urlparse(self.path)
        for m, patron, nombre in RUTAS:
            if m != metodo and not (m == "*" and metodo in ("GET", "POST", "PUT", "DELETE")):
                continue
            r = re.fullmatch(patron, url.path)
            if not r:
                continue
            try:
                # el backend de un módulo recibe archivos por trozos: su tope es mayor
                maximo = MAX_CUERPO_BACKEND if nombre == "api_modulo_b" else MAX_CUERPO
                cuerpo = self._cuerpo(maximo) if metodo != "GET" else None
                if metodo != "GET" and nombre != "api_modulo_b" and not isinstance(cuerpo, dict):
                    raise ErrorUsuario("Se esperaba un objeto JSON.")
                if nombre in RUTAS_DE_CINE and not self.modulos.integrado_instalado("cine"):
                    return self._json(404, {"error": "El módulo Cine está desinstalado. Se instala otra vez desde [≡ módulos]."})
                con = _tareas.conectar(self.ruta_db)
                try:
                    return getattr(self, nombre)(con, url, cuerpo, *r.groups())
                finally:
                    con.close()
            except PermissionError as e:
                return self._json(403, {"error": str(e)})
            except (ErrorUsuario, ValueError, _ramas.ErrorGit) as e:
                return self._json(400, {"error": str(e)})
            except ConnectionError:
                raise  # el cliente se fue: no hay a quién contestar
            except Exception as e:
                # Un fallo inesperado contesta con su motivo: cortar la conexión dejaba al panel
                # con un «Failed to fetch» que no decía nada.
                traceback.print_exc()
                return self._json(500, {"error": f"Fallo interno de Weave ({type(e).__name__}: {e})."})
        return self._texto(404, "No encontrado.")

    # ---------- páginas ----------
    def pagina(self, con, url, _):
        return self._enviar(200, _panel.VISTA.read_bytes(), "text/html; charset=utf-8")

    # ---------- gasto y paquete ----------
    def api_resumen(self, con, url, _):
        excluir = [p for p in parse_qs(url.query).get("excluir", [""])[0].split(",") if p]
        return self._json(200, _panel.resumen(con, excluir))

    def api_gasto(self, con, url, _):
        """Gasto por día (hora local), proyecto y modelo de los últimos N días, hoy incluido. Es una estimación."""
        from datetime import datetime, timedelta, timezone
        dias = max(1, min(int(parse_qs(url.query).get("dias", ["7"])[0] or 7), 366))
        inicio = (datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
                  - timedelta(days=dias - 1)).astimezone(timezone.utc)
        filas = [dict(r) for r in _registro.gasto_por_dia(con, inicio.isoformat())]
        return self._json(200, {"dias": dias, "desde_utc": inicio.isoformat(), "estimacion": True,
                                "total": sum(f["coste_usd"] or 0 for f in filas), "filas": filas})

    def api_exito(self, con, url, _):
        """Intentos y tasa de éxito suavizada, (éxitos + 1) / (intentos + 2), por clase, modelo y esfuerzo."""
        from datetime import datetime, timedelta, timezone
        dias = max(0, min(int(parse_qs(url.query).get("dias", ["0"])[0] or 0), 3660))
        desde = (datetime.now(timezone.utc) - timedelta(days=dias)).isoformat(timespec="milliseconds") if dias else None
        return self._json(200, {"dias": dias, "min_intentos": _exito.MIN_INTENTOS, "filas": _exito.tasas(con, desde)})

    def api_paquete(self, con, url, datos):
        ruta = _panel.escribir_paquete(datos, self.dir_bugs)
        rel = ruta.relative_to(_panel.RAIZ) if ruta.is_relative_to(_panel.RAIZ) else ruta
        return self._json(200, {"ok": True, "paquete": rel.as_posix()})

    def _modelos_a_mano(self, aj):
        """Los modelos que se ofrecen para elegir: los de precios.yaml, los favoritos del usuario y
        los gratuitos de OpenRouter del catálogo de hoy. `origen` dice de dónde sale cada uno."""
        vistos, modelos = set(), []

        def poner(proveedor, mid, nombre, origen, entrada=None, salida=None, herramientas=None, abierto=None):
            if (proveedor, mid) in vistos:
                return
            vistos.add((proveedor, mid))
            modelos.append({"id": mid, "proveedor": proveedor, "nombre": nombre, "origen": origen,
                            "entrada": entrada, "salida": salida, "gratis": entrada == 0 and salida == 0,
                            "herramientas": herramientas, "abierto": abierto})

        for m in _precios.modelos(_precios.leer()).values():
            if m.get("id_api"):
                poner(m["proveedor"], m["id_api"], m["nombre"].split(",")[0], "precios", m.get("entrada"), m.get("salida"), True)
        for f in aj["favoritos"]:
            c = _catalogo.modelo(f["proveedor"], f["modelo"], self.ruta_db) or {}
            poner(f["proveedor"], f["modelo"], f["nombre"], "favorito", c.get("entrada"), c.get("salida"), c.get("herramientas"),
                  c.get("abierto"))
        for g in _catalogo.gratuitos(self.ruta_db):
            poner("openrouter", g["id"], g["nombre"], "gratis", g["entrada"], g["salida"], g.get("herramientas"), g.get("abierto"))
        return modelos

    def api_modelos(self, con, url, _):
        """Lo que hace falta para elegir modelo y pintarlo. Sin nada de las claves ni de los ajustes:
        esta ruta la pueden leer los módulos."""
        aj = _ajustes.leer(self.ruta_db)
        provs = [{"id": p["id"], "nombre": p["nombre"], "color": p["color"], "sensible_ok": p["sensible_ok"]} for p in _proveedores.lista(entorno={}, env_file=os.devnull)]
        return self._json(200, {"modelos": self._modelos_a_mano(aj), "esfuerzos": ESFUERZOS, "proveedores": provs})

    # ---------- ajustes y catálogo de modelos ----------
    env_hermes = None          # None: el .env de Hermes de este equipo (solo se miran los nombres de las variables)
    catalogo_bajar = staticmethod(_catalogo.bajar)   # los tests ponen uno que no sale a la red

    def _ajustes_json(self, aj=None):
        aj = aj or _ajustes.leer(self.ruta_db)
        orq = aj["orquestador"]
        return {"ajustes": aj, "esfuerzos": ESFUERZOS, "interfaces": _ajustes.INTERFACES, "rendimientos": _ajustes.RENDIMIENTOS,
                "proveedores": _proveedores.lista(self.env_hermes),
                "catalogo": _catalogo.estado(self.ruta_db),
                # lo que haría hoy el orquestador en un proyecto normal: quién dirige y a quién reparte
                "orquestador": {"director": _orquestador.director(False, orq["director"]),
                                "equipo": _orquestador.equipo(False, orq["equipo"])}}

    def api_ajustes(self, con, url, _):
        return self._json(200, self._ajustes_json())

    def api_ajustes_guardar(self, con, url, datos):
        return self._json(200, self._ajustes_json(_ajustes.guardar(datos, self.ruta_db)))

    def api_catalogo(self, con, url, _):
        qs = parse_qs(url.query)
        prov = qs.get("proveedor", [""])[0].strip()
        if prov and not _proveedores.conocido(prov):
            raise ErrorUsuario("No conozco ese proveedor.")
        gratis = qs.get("gratis", ["0"])[0] in ("1", "true")
        abiertos = qs.get("abiertos", ["0"])[0] in ("1", "true")
        return self._json(200, {"estado": _catalogo.estado(self.ruta_db), "estimacion": True,
                                "modelos": _catalogo.buscar(prov or None, qs.get("q", [""])[0], gratis, self.ruta_db,
                                                            abiertos=abiertos)})

    def api_catalogo_refrescar(self, con, url, _):
        """Baja el catálogo ahora (OpenRouter y models.dev). Tarda unos segundos; no manda ninguna clave."""
        r = _catalogo.refrescar(self.ruta_db, bajar=self.catalogo_bajar)
        return self._json(200, {"resultado": r, "estado": _catalogo.estado(self.ruta_db)})

    # ---------- prueba de los modelos gratuitos ----------
    pruebas = None             # la prueba de modelos de este servidor (los tests ponen una que no sale a la red)

    def _pruebas(self):
        cls = type(self)
        if cls.pruebas is None or cls.pruebas.ruta_db != Path(self.ruta_db):
            cls.pruebas = _prueba_modelos.Prueba(self.ruta_db)
        return cls.pruebas

    def api_prueba_modelos(self, con, url, _):
        return self._json(200, self._pruebas().estado())

    def api_prueba_modelos_empezar(self, con, url, _):
        """Un «hola» a cada gratuito de OpenRouter, de uno en uno. Contesta en el acto: la prueba
        sigue sola y se mira con el GET."""
        try:
            return self._json(200, self._pruebas().empezar())
        except _prueba_modelos.ErrorPrueba as e:
            raise ErrorUsuario(str(e)) from None

    def api_prueba_modelos_parar(self, con, url, _):
        return self._json(200, self._pruebas().parar())

    # ---------- proyectos ----------
    def api_proyectos(self, con, url, _):
        # el proyecto interno del chat no sale entre los del usuario
        return self._json(200, [_proyecto_json(p, con) for p in _tareas.proyectos(con)
                                if not _chat.es_carpeta_de_chat(p["ruta"])])

    def api_proyecto_alta(self, con, url, datos):
        """Alta automática: crea la carpeta si se pide, git init, identidad,
        .gitignore, commit inicial y comando de tests detectado; solo lo que falte."""
        ruta = str(datos.get("ruta") or "").strip().strip('"')
        clonado = None
        if datos.get("github"):  # un repositorio de GitHub: se clona y se da de alta la copia
            try:
                repo = str(datos["github"]).strip()
                origen = _github.url(repo, local=self.github_local)
                destino = Path(ruta).expanduser() if ruta else self.carpeta_clones / _github.nombre(origen)
                if (destino / ".git").exists() and _github.remoto(destino) == origen:
                    clonado = "ya estaba clonado en " + str(destino)
                else:
                    _github.clonar(origen, destino)
                    clonado = "Clonado de " + (_github.pagina(origen) or origen) + " en " + str(destino)
            except _github.ErrorGitHub as e:
                raise ErrorUsuario(str(e))
            ruta = str(destino)
        if not ruta:
            raise ErrorUsuario("Falta la ruta del proyecto.")
        if ".weave-ramas" in Path(ruta).parts:
            raise ErrorUsuario("Esa carpeta es una rama de tarea; da de alta el repo principal.")
        raiz, pasos = _ramas.preparar_repo(ruta, crear=bool(datos.get("crear")))
        if _proyecto.carpeta_principal(raiz) != raiz:
            raise ErrorUsuario("Esa carpeta es una rama de tarea; da de alta el repo principal.")
        comando = str(datos.get("comando_tests") or "").strip() or None
        ya = con.execute("SELECT comando_tests FROM proyectos WHERE ruta = ?", (str(Path(raiz).resolve()),)).fetchone()
        if not comando and not (ya and ya["comando_tests"]):   # el que puso el usuario no se cambia por el detectado
            comando = _ramas.detectar_tests(raiz)
        if comando and not datos.get("comando_tests"):
            pasos.append(f"Comando de tests detectado: {comando}")
        p = _tareas.alta_proyecto(con, raiz, comando)
        return self._json(200, dict(_proyecto_json(p), pasos=([clonado] if clonado else []) + pasos))

    # ---------- proyectos con GitHub ----------
    github_local = False        # solo los tests clonan de una carpeta
    carpeta_clones = _panel.RAIZ.parent   # donde se clona si no se dice carpeta: junto a Weave

    def _proyecto_github(self, con, pid):
        p = self._proyecto_o_404(con, pid)
        ruta = Path(p["ruta"])
        if not ruta.is_dir() or not (_github.remoto(ruta)):
            raise ErrorUsuario("Ese proyecto no tiene un remoto «origin»: no hay de dónde traer ni adónde subir.")
        filas = con.execute("SELECT id FROM tareas WHERE proyecto_id = ? AND estado IN ('preparando', 'trabajando')", (p["id"],)).fetchall()
        if filas:
            raise ErrorUsuario("Hay tareas trabajando en ese proyecto: espera a que acaben.")
        return p, ruta, _ramas.rama_actual(ruta)

    def api_proyecto_traer(self, con, url, _, pid):
        """git fetch y avance directo de la rama actual. Nunca fusiona ni pisa cambios."""
        p, ruta, rama = self._proyecto_github(con, pid)
        try:
            r = _github.traer(ruta, rama)
        except _github.ErrorGitHub as e:
            raise ErrorUsuario(str(e))
        return self._json(200, dict(r, ok=True, proyecto=_proyecto_json(p)))

    def api_proyecto_subir(self, con, url, _, pid):
        """git push de la rama actual a origin. Nunca fuerza. Lo pide el usuario, no un agente."""
        p, ruta, rama = self._proyecto_github(con, pid)
        try:
            _github.subir(ruta, rama)
        except _github.ErrorGitHub as e:
            raise ErrorUsuario(str(e))
        return self._json(200, {"ok": True, "rama": rama, "proyecto": _proyecto_json(p)})

    def api_carpetas(self, con, url, _):
        """Explorador de carpetas para elegir proyecto. Sin ruta: las unidades (Windows) o la carpeta personal."""
        ruta = parse_qs(url.query).get("ruta", [""])[0].strip()
        if not ruta:
            import string
            unidades = [f"{l}:\\" for l in string.ascii_uppercase if Path(f"{l}:\\").exists()] if os.name == "nt" else ["/"]
            return self._json(200, {"ruta": "", "padre": None, "carpetas": [
                {"nombre": u, "ruta": u, "repo": False} for u in unidades] + [
                {"nombre": "~ (carpeta personal)", "ruta": str(Path.home()), "repo": False}]})
        p = Path(ruta).expanduser()
        if not p.is_dir():
            raise ErrorUsuario(f"'{ruta}' no es una carpeta.")
        p = p.resolve()
        hijas = []
        try:
            for h in sorted(p.iterdir(), key=lambda x: x.name.lower()):
                if h.is_dir() and not h.name.startswith(".") and h.name not in ("node_modules", "__pycache__", "$RECYCLE.BIN", "System Volume Information"):
                    hijas.append({"nombre": h.name, "ruta": str(h), "repo": (h / ".git").exists()})
        except PermissionError:
            pass
        padre = str(p.parent) if p.parent != p else ""
        return self._json(200, {"ruta": str(p), "padre": padre, "repo": (p / ".git").exists(), "carpetas": hijas[:500]})

    def api_carpeta_nueva(self, con, url, datos):
        base, nombre = Path(str(datos.get("ruta") or "")), str(datos.get("nombre") or "").strip()
        if not base.is_dir():
            raise ErrorUsuario("La carpeta de destino no existe.")
        if not re.fullmatch(r"[\w .-]{1,80}", nombre) or nombre in (".", "..") or nombre.endswith((" ", ".")):
            raise ErrorUsuario("Nombre no válido: usa letras, números, espacios, puntos, guiones o _.")
        nueva = base / nombre
        if nueva.exists():
            raise ErrorUsuario("Ya existe una carpeta con ese nombre.")
        nueva.mkdir()
        return self._json(200, {"ruta": str(nueva)})

    def _proyecto_o_404(self, con, pid):
        p = _tareas.proyecto(con, int(pid))
        if p is None:
            raise ErrorUsuario("No existe ese proyecto.")
        return p

    def api_proyecto_sensible(self, con, url, datos, pid):
        p = self._proyecto_o_404(con, pid)
        marca = Path(p["ruta"]) / _proyecto.MARCA_SENSIBLE
        if datos.get("sensible"):
            if not marca.exists():   # marcarlo empieza de cero: lo autorizado en otra época no vuelve solo
                _autorizacion.revocar(con, p["ruta"])
            marca.write_text(f"Proyecto sensible: Weave solo lo envía a {_proveedores.nombres_sensibles()}, salvo a "
                             "los proveedores que su dueño autorice a mano en el cliente.\n", encoding="utf-8")
        elif marca.exists():
            marca.unlink()
            _autorizacion.revocar(con, p["ruta"])
        return self._json(200, _proyecto_json(p, con))

    def api_proyecto_autorizar(self, con, url, datos, pid):
        """El usuario autoriza (o revoca) a mano que un proyecto sensible salga a otro proveedor.
        `confirmo` tiene que venir a True: es el visto bueno explícito del diálogo del cliente."""
        p = self._proyecto_o_404(con, pid)
        proveedor = str(datos.get("proveedor") or "").strip()
        if datos.get("autorizar", True):
            if datos.get("confirmo") is not True:
                raise ErrorUsuario("Falta tu confirmación: autorizar a otro proveedor saca el proyecto de Anthropic.")
            _autorizacion.autorizar(con, p["ruta"], proveedor)
        else:
            _autorizacion.revocar(con, p["ruta"], proveedor)
        return self._json(200, _proyecto_json(p, con))

    def api_proyecto_tests(self, con, url, datos, pid):
        self._proyecto_o_404(con, pid)
        _tareas.cambiar_tests(con, int(pid), str(datos.get("comando") or "").strip())
        return self._json(200, _proyecto_json(_tareas.proyecto(con, int(pid))))

    # ---------- tareas ----------
    def api_enrutar(self, con, url, datos):
        """Lo que se usaría para ese encargo, sin lanzarlo: la elección a mano si viene, el modelo
        fijo si la selección automática está apagada, o lo que elija Weave."""
        aj = _ajustes.leer(self.ruta_db)
        manual = datos.get("manual") or None
        if datos.get("tipo") == _chat.TIPO:   # un chat nuevo: sin proyecto, el interno (que no es sensible)
            sensible = False
            if datos.get("proyecto_id"):
                sensible = _autorizacion.marca(con, self._proyecto_o_404(con, datos["proyecto_id"])["ruta"])
            try:
                e = _chat.eleccion(sensible, manual, fijo=aj.get("modelo_chat"))
            except ValueError as err:
                raise ErrorUsuario(str(err))
            return self._json(200, dict(e, sensible=bool(sensible), orquestar=False, hora_pico=_cola.retenida(e),
                                        alerta_pico=_pico.alerta(e["proveedor"], sensible=sensible, chat=True,
                                                                 ruta_db=self.ruta_db)))
        p = self._proyecto_o_404(con, datos.get("proyecto_id"))
        sensible = _autorizacion.marca(con, p["ruta"])
        e = _ejecutor.elegir_modelo(str(datos.get("texto") or ""), sensible, manual=manual, ajustes=aj,
                                    ruta_db=self.ruta_db)
        orquestar = (aj["orquestador"]["activo"] and not manual) if datos.get("orquestar") is None else bool(datos["orquestar"])
        if orquestar and not manual:
            e = dict(e, **_orquestador.director(sensible, aj["orquestador"]["director"]))
        if orquestar:
            e["origen"] = "orquestador"
        # si ese proveedor está en hora pico (tarifa doble), se avisa: la cola puede esperar al valle
        pico = _cola.retenida(e)
        # y la alerta con lo que usar en su lugar: Claude por defecto, o un gratuito de OpenRouter
        alerta = _pico.alerta(e["proveedor"], e.get("clase"), sensible, ruta_db=self.ruta_db)
        if orquestar and not manual:   # el director puede ser de Claude y aun así repartir pasos a DeepSeek
            equipo = _orquestador.equipo(sensible, aj["orquestador"]["equipo"])
            de_pico = sorted({m["proveedor"] for m in equipo} | {e["proveedor"]})
            alerta = next((a for a in (_pico.alerta(p, e.get("clase"), sensible, ruta_db=self.ruta_db) for p in de_pico) if a), None)
            if alerta:
                alerta["miembros"] = [m["clave"] for m in equipo if m["proveedor"] == alerta["proveedor"]]
        return self._json(200, dict(e, sensible=bool(sensible), orquestar=orquestar, hora_pico=pico, alerta_pico=alerta))

    def api_pico(self, con, url, _):
        """Si DeepSeek está ahora en hora pico (tarifa doble), hasta cuándo y qué usar en su lugar."""
        return self._json(200, _pico.estado(self.ruta_db))

    def api_tareas(self, con, url, _):
        """?archivadas=1 lista las archivadas; ?q=texto busca en título y proyecto; ?proyecto=id filtra;
        ?seccion=chat|code|upgrades deja solo las de esa pestaña.
        Con búsqueda o filtro el tope sube, para llegar a las tareas viejas."""
        qs = parse_qs(url.query)
        q = qs.get("q", [""])[0].strip()
        pid = qs.get("proyecto", [""])[0]
        seccion = qs.get("seccion", [""])[0]
        if seccion and seccion not in _tareas.SECCIONES:
            raise ErrorUsuario(f"Sección desconocida: {seccion}.")
        archivadas = qs.get("archivadas", ["0"])[0] in ("1", "true")
        if not archivadas:
            _purgar_si_toca(con)
        ids, cine = self._ids_upgrades(con), self._ids_cine(con)
        filas = _tareas.lista(con, 400 if (q or pid or archivadas or seccion) else 100, archivadas, q,
                              int(pid) if pid.isdigit() else None, seccion or None, ids, cine)
        costes = _tareas.costes(con, filas)   # una consulta para toda la lista, no dos por tarea
        return self._json(200, [_tarea_json(con, t, self.ejecutor, ids, cine, costes) for t in filas])

    def api_archivar(self, con, url, datos, tid):
        self._tarea_o_404(con, tid)
        if self.ejecutor.trabajando(int(tid)):
            raise ErrorUsuario("La tarea está trabajando: páralo antes de archivarla.")
        archivar = datos.get("archivar", True) is not False
        try:
            _tareas.archivar(con, int(tid), archivar)
        except ValueError as e:
            raise ErrorUsuario(str(e))
        return self._json(200, {"id": int(tid), "archivada": archivar})

    def api_tarea_nueva(self, con, url, datos):
        texto = str(datos.get("texto") or "").strip()
        if not texto:
            raise ErrorUsuario("Escribe qué hay que hacer.")
        manual = datos.get("manual") or None
        if datos.get("tipo") == _chat.TIPO:  # chat de solo texto; sin proyecto, el interno del chat
            pid = datos.get("proyecto_id") or self._asegurar_chat(con)["id"]
            self._proyecto_o_404(con, pid)
            try:
                tid = self.ejecutor.nueva(int(pid), texto, manual=manual, tipo=_chat.TIPO)
            except ValueError as e:
                raise ErrorUsuario(str(e))
            return self._json(200, {"id": tid})
        self._proyecto_o_404(con, datos.get("proyecto_id"))
        orquestar = datos.get("orquestar")
        tid = self.ejecutor.nueva(int(datos["proyecto_id"]), texto, manual=manual,
                                  orquestar=None if orquestar is None else bool(orquestar),
                                  presupuesto=self._topes(datos.get("presupuesto")), en_cola=bool(datos.get("en_cola")))
        return self._json(200, {"id": tid, "en_cola": bool(datos.get("en_cola"))})

    def api_cola(self, con, url, _):
        """La cola en el orden en que saldrá. Lo que puede costar es un rango, nunca una cifra."""
        aj = _ajustes.leer(self.ruta_db)["cola"]
        d = self.despachador
        en_orden = _cola.ordenar(_cola.pendientes(con), d.ultima if d else None, d.seguidas if d else 0)
        e = _cola.estimar(con, en_orden)
        fin = _cola.fin_del_pico()
        tareas = [{"id": t["id"], "titulo": t["titulo"], "proyecto": t["proyecto"], "clase": t["clase"],
                   "proveedor": t["proveedor"], "modelo": t["modelo"], "esfuerzo": t["esfuerzo"], "creada": t["creada"],
                   "tope_usd": t["tope_usd"], "tope_vueltas": t["tope_vueltas"],
                   "retenida": _cola.retenida(t, esperar_valle=aj["esperar_valle"]), "rango": e["por_tarea"][t["id"]]}
                  for t in en_orden]
        return self._json(200, {"tareas": tareas, "ajustes": aj, "trabajando": d.trabajando() if d else None,
                                "hora_pico": fin is not None, "fin_del_pico_utc": fin.isoformat() if fin else None,
                                "estimacion": {k: e[k] for k in ("bajo", "tipico", "alto", "tareas", "sin_historial")},
                                "texto": _cola.texto_estimacion(e), "min_historial": _cola.MIN_HISTORIAL})

    def api_progreso(self, con, url, _):
        """El progreso se cuenta sobre tareas verificadas por tests, no sobre lo que el agente dice."""
        chats = [p["id"] for p in _tareas.proyectos(con) if _chat.es_carpeta_de_chat(p["ruta"])]
        return self._json(200, _progreso.de_proyectos(con, chats))

    def api_tutorial(self, con, url, _):
        from weave import tutorial as _tutorial
        return self._json(200, _tutorial.estado(con, _ajustes.leer(self.ruta_db), self.ruta_db))

    kanban_correr = None   # los tests ponen un `hermes kanban` falso

    def _kanban(self):
        return {"hermes": self.ejecutor.hermes, **({"correr": self.kanban_correr} if self.kanban_correr else {})}

    def api_kanban(self, con, url, _):
        """El tablero es el kanban de Hermes. Si no se puede leer, se dice por qué (no es un error del cliente)."""
        try:
            tarjetas = _kanban.listar(**self._kanban())
        except _kanban.ErrorKanban as e:
            return self._json(200, {"disponible": False, "error": str(e), "estados": _kanban.ESTADOS, "columnas": {}})
        return self._json(200, {"disponible": True, "error": None, "estados": _kanban.ESTADOS,
                                "columnas": _kanban.tablero(tarjetas), "total": len(tarjetas)})

    def api_kanban_crear(self, con, url, datos):
        r = _kanban.crear(datos.get("titulo"), datos.get("cuerpo"), datos.get("asignado") or None, **self._kanban())
        return self._json(200, {"ok": True, "tarjeta": r})

    def api_lanzar(self, con, url, _, tid):
        self._tarea_o_404(con, tid)
        self.ejecutor.lanzar_de_cola(int(tid))
        return self._json(200, {"ok": True})

    @staticmethod
    def _topes(datos):
        """{usd?, vueltas?} validado, solo con lo que venga; None si no viene nada."""
        if datos is None:
            return None
        if not isinstance(datos, dict):
            raise ErrorUsuario("presupuesto: se esperaba {usd?, vueltas?}.")
        topes = {}
        if "usd" in datos:
            topes["usd"] = _presupuesto.tope_usd(datos["usd"])
        if "vueltas" in datos:
            topes["vueltas"] = _presupuesto.tope_vueltas(datos["vueltas"])
        return topes

    def api_presupuesto(self, con, url, datos, tid):
        """Cambia los topes de la tarea (lo que venga; null lo quita) y dice cómo va contra ellos."""
        t = self._tarea_o_404(con, tid)
        if t["estado"] in _tareas.CERRADAS:
            raise ErrorUsuario(f"La tarea ya está {t['estado']}.")
        return self._json(200, _presupuesto.fijar(con, t["id"], **(self._topes(datos) or {})))

    def _tarea_o_404(self, con, tid):
        t = _tareas.tarea(con, int(tid))
        if t is None:
            raise ErrorUsuario("No existe esa tarea.")
        return t

    def api_tarea(self, con, url, _, tid):
        t = self._tarea_o_404(con, tid)
        d = _tarea_json(con, t, self.ejecutor, self._ids_upgrades(con), self._ids_cine(con))
        d["diff_mas"] = d["diff_menos"] = 0
        if t["rama"] and t["estado"] not in _tareas.CERRADAS:
            d["diff_mas"], d["diff_menos"] = _lineas_de(con, t, d["trabajando"])
        return self._json(200, d)

    def api_archivo(self, con, url, _, tid):
        t = self._tarea_o_404(con, tid)
        ruta = parse_qs(url.query).get("ruta", [""])[0]
        vivo = t["worktree"] and Path(t["worktree"]).is_dir()
        base = t["worktree"] if vivo else t["proyecto_ruta"]
        if not ruta:  # sin ruta: el último archivo que cambió en la carpeta de la tarea
            ruta = _ramas.ultimo_cambiado(base, t["base"]) if vivo else None
            if not ruta:
                return self._json(200, None)
        return self._json(200, _ramas.leer_archivo(base, ruta))

    def api_eventos(self, con, url, _, tid):
        self._tarea_o_404(con, tid)
        desde = int(parse_qs(url.query).get("desde", ["0"])[0] or 0)
        return self._json(200, _tareas.eventos(con, int(tid), desde))

    def api_diff(self, con, url, _, tid):
        t = self._tarea_o_404(con, tid)
        if not t["rama"] or t["estado"] in _tareas.CERRADAS:
            return self._json(200, {"stat": "", "diff": "", "commits": [], "ignorados": []})
        stat, diff = _ramas.resumen_diff(t["proyecto_ruta"], t["rama"], t["base"])
        ign = _ramas.ignorados(t["worktree"]) if t["worktree"] and Path(t["worktree"]).is_dir() else []
        return self._json(200, {"stat": stat, "diff": diff[:MAX_DIFF], "recortado": len(diff) > MAX_DIFF,
                                "commits": _ramas.commits(t["proyecto_ruta"], t["rama"], t["base"]),
                                "ignorados": [{"ruta": r, "bytes": b} for r, b in ign]})

    def api_mensaje(self, con, url, datos, tid):
        self._tarea_o_404(con, tid)
        texto = str(datos.get("texto") or "").strip()
        if not texto:
            raise ErrorUsuario("Escribe el mensaje.")
        self.ejecutor.continuar(int(tid), texto, orquestar=bool(datos.get("orquestar")))
        return self._json(200, {"ok": True})

    def api_escalar(self, con, url, datos, tid):
        self._tarea_o_404(con, tid)
        texto = str(datos.get("texto") or "").strip() or None
        antes, despues = self.ejecutor.escalar(int(tid), datos.get("modelo") or None,
                                               datos.get("esfuerzo") or None, texto,
                                               proveedor=datos.get("proveedor") or None)
        return self._json(200, {"de": antes, "a": despues, "mensaje_enviado": bool(texto)})

    def api_parar(self, con, url, _, tid):
        self._tarea_o_404(con, tid)
        return self._json(200, {"ok": self.ejecutor.parar(int(tid))})

    def api_guardar(self, con, url, _, tid):
        """Guarda en la rama lo que quedó en la carpeta y corre los tests, sin llamar al modelo."""
        self._tarea_o_404(con, tid)
        return self._json(200, self.ejecutor.guardar_pendiente(int(tid)))

    def _revisable(self, t):
        if self.ejecutor.trabajando(t["id"]) or t["estado"] in _tareas.ABIERTAS:
            raise ErrorUsuario("La tarea sigue trabajando.")
        if t["estado"] in _tareas.CERRADAS:
            raise ErrorUsuario(f"La tarea ya está {t['estado']}.")
        if not t["worktree"]:
            raise ErrorUsuario("La tarea no llegó a crear su rama.")

    def api_tests(self, con, url, _, tid):
        t = self._tarea_o_404(con, tid)
        self._revisable(t)
        comando = self.ejecutor.comando_tests(con, t)  # el del proyecto o el que se detecte en la rama
        if not comando:
            raise ErrorUsuario("No encuentro tests en la rama. Pídeselos al agente (son obligatorios) o pon el "
                               "comando en Proyectos.")
        ok, salida = _ramas.correr_tests(t["worktree"], comando)
        _tareas.actualizar(con, t["id"], tests_ok=int(ok), tests_salida=salida)
        _tareas.evento(con, t["id"], "tests", "Tests en verde" if ok else "Tests en rojo", {"ok": ok, "salida": salida})
        self.ejecutor._anotar_tests(con, t, ok)   # cuenta para la tasa de éxito del modelo
        return self._json(200, {"ok": ok, "salida": salida})

    def api_fusionar(self, con, url, datos, tid):
        t = self._tarea_o_404(con, tid)
        self._revisable(t)
        borrar_rama = (datos or {}).get("borrar_rama", True) is not False
        # lo último que haya en la carpeta (también lo que git ignora) entra en la rama antes del merge
        h = _ramas.guardar(t["worktree"], f"Weave t{t['id']}: lo que quedaba en la carpeta", autor=self.ejecutor.autor)
        if h:
            _tareas.evento(con, t["id"], "sistema", f"Guardado lo que faltaba antes del merge: commit {h}")
        ok, texto = _ramas.fusionar(t["proyecto_ruta"], t["rama"], t["base"],
                                    f"Weave t{t['id']}: {t['titulo']} (visto bueno del usuario)")
        if not ok:
            _tareas.evento(con, t["id"], "error", texto)
            raise ErrorUsuario(texto)
        restos = _ramas.descartar(t["proyecto_ruta"], t["worktree"], t["rama"], borrar_rama=borrar_rama)
        _tareas.actualizar(con, t["id"], estado="fusionada")
        _tareas.evento(con, t["id"], "sistema",
                       f"Fusionada en {t['base']}. " + ("Rama borrada." if borrar_rama
                                                        else f"La rama {t['rama']} se conserva; su carpeta de trabajo se limpió."))
        self._avisar_restos(con, t["id"], restos)
        return self._json(200, {"ok": True, "rama_borrada": borrar_rama, "restos": restos})

    def _avisar_restos(self, con, tid, restos):
        if restos:
            _tareas.evento(con, tid, "sistema", "La carpeta " + ", ".join(restos) +
                           " sigue en uso (suele ser la terminal que Hermes mantiene abierta un rato). "
                           "Weave la vuelve a intentar borrar sola cada 30 s durante 15 min.")
            t = _tareas.tarea(con, tid)
            threading.Thread(target=_limpiar_luego, args=(t["proyecto_ruta"],), daemon=True).start()

    def api_descartar(self, con, url, _, tid):
        t = self._tarea_o_404(con, tid)
        if self.ejecutor.trabajando(t["id"]):
            raise ErrorUsuario("Para la tarea antes de descartarla.")
        if t["estado"] in _tareas.CERRADAS:
            raise ErrorUsuario(f"La tarea ya está {t['estado']}.")
        restos = _ramas.descartar(t["proyecto_ruta"], t["worktree"], t["rama"]) if t["worktree"] else []
        _tareas.actualizar(con, t["id"], estado="descartada")
        _tareas.evento(con, t["id"], "sistema", "Descartada: se borraron la rama y su carpeta.")
        self._avisar_restos(con, t["id"], restos)
        return self._json(200, {"ok": True, "restos": restos})

    def api_proyecto_limpiar(self, con, url, _, pid):
        p = self._proyecto_o_404(con, pid)
        borradas, fallidas = _ramas.barrer(p["ruta"])
        return self._json(200, {"borradas": borradas, "fallidas": fallidas})

    # ---------- reinicio (p. ej. tras fusionar una mejora del núcleo) ----------
    def api_reiniciar(self, con, url, _):
        """Lanza un cliente nuevo y apaga este. Nunca con tareas trabajando: se cortarían."""
        filas = con.execute("SELECT id FROM tareas WHERE estado IN ('preparando', 'trabajando')").fetchall()
        vivas = [f["id"] for f in filas] + [t for t in list(self.ejecutor.hilos) if self.ejecutor.trabajando(t)]
        if vivas:
            raise ErrorUsuario("Hay tareas trabajando (" + ", ".join(f"#{t}" for t in sorted(set(vivas))) +
                               "): reiniciar las cortaría. Espera a que acaben o páralas.")
        como = _reinicio.lanzar_nuevo(self.server.server_address[1])
        self._json(200, {"ok": True, "como": como})
        self._apagar_luego()

    # ---------- salud: modo seguro, post mortem y reparación ----------
    def _nucleo(self, con):
        """El proyecto del núcleo (la instalación, o la que se repara), dado de alta si faltaba."""
        p = self._proyecto_nucleo(con)
        if p is None:
            if not (Path(self.raiz_weave) / ".git").exists():
                raise ErrorUsuario("La carpeta de Weave no es un repositorio git: no hay rama donde repararla.")
            p = _tareas.alta_proyecto(con, str(Path(self.raiz_weave).resolve()), COMANDO_TESTS_NUCLEO)
        return p

    def api_salud(self, con, url, _):
        return self._json(200, _salud.estado(self.modulos))

    def api_salud_reparar(self, con, url, _):
        """Abre la sesión que repara una instalación que no arranca. Trabaja en una rama, sin borrar nada."""
        e = _salud.estado()
        if e["modo"] == "normal" and not e["rescate"]:
            raise ErrorUsuario("Weave arrancó con normalidad: no hay nada que reparar.")
        p = self._nucleo(con)
        abierta = con.execute("SELECT id FROM tareas WHERE proyecto_id = ? AND titulo LIKE 'Reparación de Weave%' "
                              "AND estado NOT IN ('fusionada', 'descartada') ORDER BY id DESC", (p["id"],)).fetchone()
        if abierta:   # una sola reparación a la vez: recargar la página no lanza otra
            return self._json(200, {"id": abierta["id"], "nueva": False})
        tid = self.ejecutor.nueva(p["id"], _salud.texto_reparacion(self.raiz_weave), orquestar=False)
        return self._json(200, {"id": tid, "nueva": True})

    def api_salud_descongelar(self, con, url, datos):
        mid = (datos or {}).get("id")
        return self._json(200, {"congelados": _salud.descongelar(self.modulos.datos, str(mid) if mid else None)})

    def api_salud_apartar(self, con, url, _):
        """Lo pide el usuario: los cambios sin commit de la instalación van a un post mortem y vuelve a su último commit."""
        try:
            z = _salud.apartar_cambios_sueltos(self.raiz_weave)
        except _ramas.ErrorGit as e:
            raise ErrorUsuario(str(e))
        return self._json(200, {"zip": z})

    def api_postmortem_tarea(self, con, url, datos):
        """Abre una sesión que analiza un post mortem y vuelve a implementar lo apartado."""
        try:
            texto = _salud.texto_postmortem(str((datos or {}).get("nombre") or ""))
        except (ValueError, OSError, KeyError) as e:
            raise ErrorUsuario(str(e))
        nombre = str(datos.get("nombre"))
        p = self._asegurar_modulos(con) if "-modulo-" in nombre else self._nucleo(con)
        return self._json(200, {"id": self.ejecutor.nueva(p["id"], texto, orquestar=False)})

    def api_postmortem_restaurar(self, con, url, datos):
        try:
            return self._json(200, _salud.restaurar(str((datos or {}).get("nombre") or ""), modulos=self.modulos.ruta))
        except (ValueError, OSError, KeyError) as e:
            raise ErrorUsuario(str(e))

    # ---------- workshop: la tienda de módulos y skills (GitHub) ----------
    workshop_cache = _workshop.CACHE
    workshop_hermes = None   # None: la carpeta de Hermes de este equipo
    workshop_repo = None     # None: el de weave/version.py

    def api_workshop(self, con, url, _):
        """El catálogo y qué está instalado. ?refrescar=1 vuelve a preguntar a GitHub ya."""
        refrescar = parse_qs(url.query).get("refrescar", ["0"])[0] in ("1", "true")
        return self._json(200, _workshop.catalogo(repo=self.workshop_repo, cache=self.workshop_cache, ruta_modulos=self.modulos.ruta,
                                                  hermes=self.workshop_hermes, refrescar=refrescar))

    def api_workshop_instalar(self, con, url, datos):
        tipo, art = str((datos or {}).get("tipo") or ""), str((datos or {}).get("id") or "")
        try:
            if tipo == "modulo":
                self._asegurar_modulos(con)   # el proyecto de módulos, dado de alta si hacía falta
            r = _workshop.instalar(tipo, art, self.workshop_cache, self.modulos, self.workshop_hermes)
        except (_workshop.ErrorWorkshop, _modulos.ErrorModulo, _ramas.ErrorGit) as e:
            raise ErrorUsuario(str(e))
        return self._json(200, dict(r, ok=True))

    # ---------- actualizaciones (GitHub) ----------
    def api_actualizacion(self, con, url, _):
        """Versión propia y última publicada. No espera a la red salvo con ?forzar=1."""
        forzar = parse_qs(url.query).get("forzar", ["0"])[0] in ("1", "true")
        return self._json(200, _actualizar.estado(self.raiz_weave, forzar=forzar))

    def api_actualizar(self, con, url, _):
        """Trae la última versión, la fusiona en main y reinicia. Nunca con tareas trabajando."""
        filas = con.execute("SELECT id FROM tareas WHERE estado IN ('preparando', 'trabajando')").fetchall()
        vivas = [f["id"] for f in filas] + [t for t in list(self.ejecutor.hilos) if self.ejecutor.trabajando(t)]
        if vivas:
            raise ErrorUsuario("Hay tareas trabajando (" + ", ".join(f"#{t}" for t in sorted(set(vivas))) +
                               "): actualizar las cortaría. Espera a que acaben o páralas.")
        try:
            r = _actualizar.aplicar(self.raiz_weave)
        except (_ramas.ErrorGit, _github.ErrorGitHub) as e:
            raise ErrorUsuario(str(e))
        if r["como"] == "al día":
            return self._json(200, dict(r, ok=True, reinicio=None))
        if self.ejecutor.hermes == _ejecutor.HERMES:  # el plugin también cambió: que el gateway lo cargue
            try:
                import subprocess
                subprocess.Popen([self.ejecutor.hermes, "gateway", "restart"], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError:
                pass
        como = _reinicio.lanzar_nuevo(self.server.server_address[1])
        self._json(200, dict(r, ok=True, reinicio=como))
        self._apagar_luego()

    def _apagar_luego(self, espera=0.8):
        """Apaga este servidor en otro hilo, después de contestar."""
        srv = self.server
        if self.despachador:   # que no suelte una tarea que moriría con este proceso
            self.despachador.parar()
        threading.Thread(target=lambda: (time.sleep(espera), srv.shutdown()), daemon=True).start()

    # ---------- weave: automejora (núcleo y módulos) ----------
    def _proyecto_nucleo(self, con):
        for p in _tareas.proyectos(con):
            try:
                if Path(p["ruta"]).resolve() == Path(self.raiz_weave).resolve():
                    return p
            except OSError:
                pass
        return None

    # ---------- cine: películas con la skill sumi-e-canvas-film ----------
    ruta_cine = None      # None: la de weave/cine.py (Weave-peliculas, junto a Weave)
    hermes_cine = None    # None: la carpeta de Hermes de este equipo (dónde mirar si está la skill)

    def _ids_cine(self, con):
        """Los proyectos de películas (carpetas con la marca .weave-cine): sus tareas viven en la pestaña CINE."""
        if not self.modulos.integrado_instalado("cine"):   # desinstalado: sus tareas se ven en CODE, como las demás
            return []
        return [p["id"] for p in _tareas.proyectos(con) if _cine.es_cine(p["ruta"])]

    def _proyecto_cine(self, con, crear=False):
        ruta = Path(self.ruta_cine or _cine.ruta_defecto())
        for p in _tareas.proyectos(con):
            if _cine.es_cine(p["ruta"]) and Path(p["ruta"]).resolve() == ruta.resolve():
                return p
        if not crear:
            return None
        try:
            raiz, _ = _cine.preparar(ruta)
        except (_cine.ErrorCine, _ramas.ErrorGit) as e:
            raise ErrorUsuario(str(e))
        return _tareas.alta_proyecto(con, str(raiz), "")

    def _base_cine(self, con, clave):
        """(carpeta, origen del visor) de un origen de películas: p<id> el proyecto, t<id> la rama de una tarea."""
        if not _cine.CLAVE.match(str(clave or "")):
            raise ErrorUsuario("Origen no válido.")
        if clave[0] == "p":
            p = self._proyecto_o_404(con, clave[1:])
            if not _cine.es_cine(p["ruta"]):
                raise ErrorUsuario("Ese proyecto no es de películas.")
            return Path(p["ruta"])
        t = self._tarea_o_404(con, clave[1:])
        if not _cine.es_cine(t["proyecto_ruta"]):
            raise ErrorUsuario("Esa tarea no es una película.")
        return Path(t["worktree"]) if t["worktree"] and Path(t["worktree"]).is_dir() else Path(t["proyecto_ruta"])

    def api_cine(self, con, url, _):
        """El estado de la sección: el proyecto, si está la skill y la filmoteca (lo que hay en main)."""
        p = self._proyecto_cine(con)
        return self._json(200, {"proyecto": {"id": p["id"], "ruta": p["ruta"]} if p else None,
                                "ruta_defecto": str(self.ruta_cine or _cine.ruta_defecto()),
                                "skill": bool(_cine.skill_lista(self.hermes_cine)), "puerto_contenido": getattr(self, "puerto_contenido", None),
                                "peliculas": _cine.peliculas(p["ruta"]) if p else [],
                                "miniaturas": _cine.miniaturas(self.modulos.datos.parent, f"p{p['id']}") if p else []})

    def api_cine_preparar(self, con, url, _):
        p = self._proyecto_cine(con, crear=True)
        return self._json(200, {"id": p["id"], "ruta": p["ruta"]})

    def api_cine_nueva(self, con, url, datos):
        """Una película nueva: el tiquete de producción se convierte en una tarea con su rama."""
        p = self._proyecto_cine(con, crear=True)
        try:
            texto = _cine.texto_tarea((datos or {}).get("tiquete") or {}, con_skill=bool(_cine.skill_lista(self.hermes_cine)))
        except _cine.ErrorCine as e:
            raise ErrorUsuario(str(e))
        # una película carga su skill al abrir sesión: repartirla en pasos la cargaría (y cobraría) en cada uno
        tid = self.ejecutor.nueva(p["id"], texto, manual=(datos or {}).get("manual") or None, orquestar=False)
        return self._json(200, {"id": tid})

    def api_cine_origen(self, con, url, _, clave):
        """Lo que hay en la rama de una película (o en el proyecto): películas construidas, guiones y miniaturas."""
        base = self._base_cine(con, clave)
        return self._json(200, {"clave": clave, "peliculas": _cine.peliculas(base), "guiones": _cine.guiones(base),
                                "miniaturas": _cine.miniaturas(self.modulos.datos.parent, clave)})

    def api_cine_miniatura(self, con, url, datos, clave):
        self._base_cine(con, clave)
        try:
            archivo = _cine.guardar_miniatura(self.modulos.datos.parent, clave, (datos or {}).get("nombre"), (datos or {}).get("imagen"))
        except _cine.ErrorCine as e:
            raise ErrorUsuario(str(e))
        return self._json(200, {"archivo": archivo, "miniaturas": _cine.miniaturas(self.modulos.datos.parent, clave)})

    def cine_imagen(self, con, url, _, clave, archivo):
        try:
            p = _cine.archivo_miniatura(self.modulos.datos.parent, clave, archivo)
        except _cine.ErrorCine:
            p = None
        if p is None:
            return self._json(404, {"error": "No existe esa miniatura."})
        return self._enviar(200, p.read_bytes(), "image/png" if p.suffix == ".png" else "image/jpeg")

    def api_cine_titulos(self, con, url, datos):
        """Propuestas de título con un modelo barato (una llamada corta: gasta muy poco, pero gasta)."""
        try:
            hermes = self.ejecutor.hermes
            p = self._proyecto_cine(con)   # si el proyecto de películas es sensible, la idea no sale de Anthropic
            sensible = bool(p) and _autorizacion.marca(con, p["ruta"])
            return self._json(200, {"titulos": _cine.pedir_titulos((datos or {}).get("idea"), (datos or {}).get("cuantos") or 8,
                                                                   hermes=hermes, sensible=sensible)})
        except _cine.ErrorCine as e:
            raise ErrorUsuario(str(e))

    def api_cine_importar(self, con, url, datos):
        """Trae a la filmoteca una película terminada que está en otra carpeta del equipo."""
        p = self._proyecto_cine(con, crear=True)
        try:
            return self._json(200, _cine.importar((datos or {}).get("ruta"), p["ruta"]))
        except (_cine.ErrorCine, _ramas.ErrorGit) as e:
            raise ErrorUsuario(str(e))

    def _ids_upgrades(self, con):
        """Los proyectos de la automejora (núcleo y módulos): sus tareas viven en la pestaña UPGRADES."""
        return [p["id"] for p in (self._proyecto_nucleo(con), self._proyecto_modulos(con)) if p]

    def _asegurar_chat(self, con):
        """El proyecto interno del chat (una carpeta con marca junto a la base), dado de alta si falta."""
        carpeta = _chat.preparar(self.ruta_db)
        return _tareas.alta_proyecto(con, str(carpeta))

    def api_weave(self, con, url, _):
        n, m = self._proyecto_nucleo(con), self._proyecto_modulos(con)
        return self._json(200, {"raiz": str(self.raiz_weave), "nucleo": n["id"] if n else None,
                                "modulos": m["id"] if m else None, "modulos_ruta": str(self.modulos.ruta)})

    def api_weave_nucleo(self, con, url, _):
        """El repo de Weave como proyecto, para mejorarse a sí mismo (rama, tests y merge como cualquier tarea)."""
        p = self._proyecto_nucleo(con)
        if p is None:
            if not (Path(self.raiz_weave) / ".git").exists():
                raise ErrorUsuario("La carpeta de Weave no es un repositorio git.")
            p = _tareas.alta_proyecto(con, str(Path(self.raiz_weave).resolve()), COMANDO_TESTS_NUCLEO)
        elif not p["comando_tests"]:
            _tareas.cambiar_tests(con, p["id"], COMANDO_TESTS_NUCLEO)
        return self._json(200, {"id": p["id"]})

    # ---------- módulos ----------
    def _proyecto_modulos(self, con):
        for p in _tareas.proyectos(con):
            if _es_de_modulos(p["ruta"], self.modulos):
                return p
        return None

    def _estado_modulos(self, con):
        p = self._proyecto_modulos(con)
        preparado = self.modulos.preparado()
        mods = self.modulos.listar() if preparado else []
        integrados = self.modulos.integrados()
        firma = hashlib.sha1(json.dumps([[(m["id"], m.get("firma"), m.get("backend_estado"), m.get("error")) for m in mods],
                                         [(m["id"], m["instalado"]) for m in integrados]]).encode()).hexdigest()[:16]
        return {"ruta": str(self.modulos.ruta), "preparado": preparado, "proyecto_id": p["id"] if p else None,
                "sensible": bool(p) and (Path(p["ruta"]) / _proyecto.MARCA_SENSIBLE).exists(),
                "puerto_contenido": self.puerto_contenido, "firma": firma, "modulos": mods, "integrados": integrados,
                "vitales": [dict(info, id=mid) for mid, info in _modulos.VITALES.items()]}

    def _asegurar_modulos(self, con):
        """El proyecto de módulos, creado y dado de alta si aún no lo estaba."""
        if not self.modulos.preparado():
            self.modulos.preparar()
        p = self._proyecto_modulos(con)
        if p is None:
            p = _tareas.alta_proyecto(con, str(self.modulos.ruta.resolve()), _modulos.COMANDO_TESTS)
        elif not p["comando_tests"]:
            _tareas.cambiar_tests(con, p["id"], _modulos.COMANDO_TESTS)
        return p

    def api_modulos(self, con, url, _):
        return self._json(200, self._estado_modulos(con))

    def api_modulos_preparar(self, con, url, _):
        self._asegurar_modulos(con)
        return self._json(200, self._estado_modulos(con))

    def api_modulos_rama(self, con, url, _, tid):
        base = _base_tarea_modulos(con, tid, self.modulos)
        return self._json(200, {"tarea_id": int(tid), "modulos": self.modulos.listar(base)})

    def api_entrevista(self, con, url, datos):
        p = self._asegurar_modulos(con)
        sensible = _autorizacion.marca(con, p["ruta"])
        historial = [h for h in (datos.get("historial") or []) if isinstance(h, dict)][:80]
        r = _entrevista.ronda(str(datos.get("idea") or ""), historial, datos.get("ronda") or 1, sensible,
                              cwd=p["ruta"], hermes=self.ejecutor.hermes)
        return self._json(200, dict(r, sensible=bool(sensible)))

    def api_modulo_crear(self, con, url, datos):
        p = self._asegurar_modulos(con)
        espec = datos.get("especificacion") or {}
        if not isinstance(espec, dict) or not str(espec.get("especificacion") or "").strip():
            raise ErrorUsuario("Falta la especificación del módulo.")
        espec = dict(espec, id=_entrevista.slug(espec.get("id") or espec.get("nombre")))
        if (self.modulos.ruta / espec["id"]).exists():
            raise ErrorUsuario(f"Ya hay un módulo «{espec['id']}». Pide el cambio como tarea del proyecto de "
                               "módulos o elige otro nombre.")
        texto = _entrevista.texto_tarea(str(datos.get("idea") or ""), espec, datos.get("historial") or [])
        tid = self.ejecutor.nueva(p["id"], texto, manual=datos.get("manual") or None)
        return self._json(200, {"id": tid, "modulo": espec["id"]})

    def _base_query(self, con, url):
        return _base_tarea_modulos(con, parse_qs(url.query).get("t", [None])[0], self.modulos)

    def api_modulo_backend(self, con, url, _, mid):
        return self._json(200, self.modulos.backend(mid, self._base_query(con, url)))

    def api_modulo_aprobar(self, con, url, datos, mid):
        self.modulos.aprobar(mid, str(datos.get("hash") or ""), self._base_query(con, url))
        return self._json(200, {"ok": True})

    def api_modulo_retirar(self, con, url, _, mid):
        self.modulos.retirar(mid)
        return self._json(200, {"ok": True})

    def api_modulo_desinstalar(self, con, url, _, mid):
        """Quita un módulo: un integrado se apaga; uno del proyecto de módulos sale de main con un commit.
        Los vitales (chat, code, upgrades, ajustes) no se pueden quitar."""
        if mid not in _modulos.VITALES and mid not in _modulos.INTEGRADOS:
            p = self._proyecto_modulos(con)
            vivas = [t["id"] for t in (_tareas.lista(con, limite=500, proyecto_id=p["id"]) if p else [])
                     if self.ejecutor.trabajando(t["id"])]
            if vivas:
                raise ErrorUsuario("Hay tareas trabajando en el proyecto de módulos (#" + ", #".join(map(str, vivas))
                                   + "): espera a que acaben o páralas antes de desinstalar.")
        r = self.modulos.desinstalar(mid)
        return self._json(200, dict(r, ok=True, estado=self._estado_modulos(con)))

    def api_modulo_instalar(self, con, url, _, mid):
        """Vuelve a instalar un módulo integrado que se había desinstalado."""
        self.modulos.instalar_integrado(mid)
        return self._json(200, {"ok": True, "id": mid, "estado": self._estado_modulos(con)})

    def api_modulo_datos(self, con, url, _, mid):
        return self._json(200, {"datos": self.modulos.leer_datos(mid)})

    def api_modulo_guardar(self, con, url, datos, mid):
        self.modulos.guardar_datos(mid, datos.get("datos"))
        return self._json(200, {"ok": True})

    def api_modulo_b(self, con, url, cuerpo, mid, ruta):
        """El backend del módulo (solo si el usuario aprobó ese backend.py exacto)."""
        if self.headers.get("X-Weave") != "1":
            # también en GET: sin la cabecera, cualquier web abierta en el navegador podía disparar
            # el backend con una imagen o un enlace (un GET no pide permiso a nadie)
            raise PermissionError("falta la cabecera X-Weave")
        consulta = {k: v[0] for k, v in parse_qs(url.query).items() if k != "t"}
        peticion = {"metodo": self.command, "ruta": ruta or "/", "consulta": consulta,
                    "cuerpo": cuerpo if self.command != "GET" else None}
        try:
            codigo, obj = self.modulos.llamar_backend(mid, peticion, self._base_query(con, url))
        except (PermissionError, _modulos.ErrorModulo, ErrorUsuario):
            raise
        except Exception as e:  # un fallo del código del módulo no tumba nada: se le cuenta al módulo
            return self._json(500, {"error": f"{type(e).__name__}: {e}"})
        return self._json(int(codigo), obj)

    # ---------- visor de webs ----------
    def api_visor_origenes(self, con, url, _):
        proyectos = [{"origen": f"p{p['id']}", "nombre": p["nombre"]} for p in _tareas.proyectos(con)
                     if Path(p["ruta"]).is_dir() and not _chat.es_carpeta_de_chat(p["ruta"])]
        filas = con.execute("SELECT t.id, t.titulo, t.estado, t.worktree, p.nombre AS proyecto FROM tareas t "
                            "JOIN proyectos p ON p.id = t.proyecto_id ORDER BY t.id DESC LIMIT 60").fetchall()
        tareas = [{"origen": f"t{t['id']}", "titulo": t["titulo"], "proyecto": t["proyecto"], "estado": t["estado"]}
                  for t in filas
                  if t["estado"] not in _tareas.CERRADAS and t["worktree"] and Path(t["worktree"]).is_dir()]
        return self._json(200, {"proyectos": proyectos, "tareas": tareas, "puerto_contenido": self.puerto_contenido,
                                "capturas": bool(self.navegador or _visor.buscar_navegador())})

    def api_visor_firma(self, con, url, _):
        q = parse_qs(url.query)
        base = _base_origen(con, q.get("origen", [""])[0])
        archivo = _visor.ruta_segura(base, q.get("ruta", [""])[0])
        carpeta = archivo.parent if archivo else base
        return self._json(200, {"firma": _modulos.firma_carpeta(carpeta), "existe": archivo is not None})

    def api_visor_captura(self, con, url, datos):
        if not self.puerto_contenido:
            raise ErrorUsuario("El visor no tiene servidor (el puerto siguiente al del cliente está ocupado).")
        origen, ruta = str(datos.get("origen") or ""), str(datos.get("ruta") or "").lstrip("/")
        base = _base_origen(con, origen)
        if _visor.ruta_segura(base, ruta) is None:
            raise ErrorUsuario(f"No encuentro {ruta or 'index.html'} en ese origen.")
        ancho, alto = int(datos.get("ancho") or 1280), int(datos.get("alto") or 800)
        nombre = f"{time.strftime('%Y%m%d-%H%M%S')}-{origen}-{ancho}x{alto}.png"
        salida = Path(self.dir_capturas) / nombre
        url_pag = f"http://127.0.0.1:{self.puerto_contenido}/v/{origen}/{quote(ruta)}"
        _visor.capturar(url_pag, ancho, alto, salida, self.navegador)
        r = {"imagen": f"/capturas/{nombre}", "archivo": str(salida), "enviada": False}
        tid = datos.get("tarea_id")
        if tid:
            nota = str(datos.get("nota") or "").strip()
            texto = (f"(Weave) Captura de {ruta or 'index.html'} ({origen}) a {ancho}x{alto} px, adjunta como imagen "
                     f"(archivo: {salida}).") + (f"\n\n{nota}" if nota else "")
            try:
                self.ejecutor.continuar(int(tid), texto, imagen=salida)
                r["enviada"] = True
            except ValueError as e:
                r["aviso"] = f"La captura quedó guardada, pero no se mandó: {e}"
        return self._json(200, r)

    def captura(self, con, url, _, nombre):
        archivo = Path(self.dir_capturas) / nombre
        if not archivo.is_file():
            return self._texto(404, "No existe esa captura.")
        return self._enviar(200, archivo.read_bytes(), "image/png")


def _limpiar_luego(repo, intentos=30, espera=30):
    """Reintenta borrar las carpetas de ramas cerradas que seguían en uso."""
    for _ in range(intentos):
        time.sleep(espera)
        try:
            _, fallidas = _ramas.barrer(repo)
        except Exception:
            return
        if not fallidas:
            return


RUTAS = [
    ("GET", r"/(?:index\.html)?", "pagina"),
    ("GET", r"/api/resumen", "api_resumen"),
    ("GET", r"/api/gasto", "api_gasto"),
    ("GET", r"/api/exito", "api_exito"),
    ("GET", r"/api/modelos", "api_modelos"),
    ("GET", r"/api/ajustes", "api_ajustes"),
    ("POST", r"/api/ajustes", "api_ajustes_guardar"),
    ("GET", r"/api/catalogo", "api_catalogo"),
    ("POST", r"/api/catalogo/refrescar", "api_catalogo_refrescar"),
    ("GET", r"/api/modelos/prueba", "api_prueba_modelos"),
    ("POST", r"/api/modelos/prueba", "api_prueba_modelos_empezar"),
    ("POST", r"/api/modelos/prueba/parar", "api_prueba_modelos_parar"),
    ("GET", r"/api/proyectos", "api_proyectos"),
    ("POST", r"/api/proyectos", "api_proyecto_alta"),
    ("POST", r"/api/proyectos/(\d+)/sensible", "api_proyecto_sensible"),
    ("POST", r"/api/proyectos/(\d+)/autorizar", "api_proyecto_autorizar"),
    ("POST", r"/api/proyectos/(\d+)/tests", "api_proyecto_tests"),
    ("POST", r"/api/proyectos/(\d+)/limpiar", "api_proyecto_limpiar"),
    ("POST", r"/api/proyectos/(\d+)/traer", "api_proyecto_traer"),
    ("POST", r"/api/proyectos/(\d+)/subir", "api_proyecto_subir"),
    ("POST", r"/api/enrutar", "api_enrutar"),
    ("GET", r"/api/carpetas", "api_carpetas"),
    ("POST", r"/api/carpetas", "api_carpeta_nueva"),
    ("GET", r"/api/tareas", "api_tareas"),
    ("POST", r"/api/tareas", "api_tarea_nueva"),
    ("GET", r"/api/tareas/(\d+)", "api_tarea"),
    ("GET", r"/api/tareas/(\d+)/eventos", "api_eventos"),
    ("GET", r"/api/tareas/(\d+)/diff", "api_diff"),
    ("GET", r"/api/tareas/(\d+)/archivo", "api_archivo"),
    ("POST", r"/api/tareas/(\d+)/mensaje", "api_mensaje"),
    ("POST", r"/api/tareas/(\d+)/parar", "api_parar"),
    ("POST", r"/api/tareas/(\d+)/guardar", "api_guardar"),
    ("POST", r"/api/tareas/(\d+)/archivar", "api_archivar"),
    ("POST", r"/api/tareas/(\d+)/escalar", "api_escalar"),
    ("POST", r"/api/tareas/(\d+)/presupuesto", "api_presupuesto"),
    ("POST", r"/api/tareas/(\d+)/lanzar", "api_lanzar"),
    ("GET", r"/api/cola", "api_cola"),
    ("GET", r"/api/pico", "api_pico"),
    ("GET", r"/api/progreso", "api_progreso"),
    ("GET", r"/api/tutorial", "api_tutorial"),
    ("GET", r"/api/kanban", "api_kanban"),
    ("POST", r"/api/kanban", "api_kanban_crear"),
    ("POST", r"/api/tareas/(\d+)/tests", "api_tests"),
    ("POST", r"/api/tareas/(\d+)/fusionar", "api_fusionar"),
    ("POST", r"/api/tareas/(\d+)/descartar", "api_descartar"),
    ("POST", r"/api/paquete", "api_paquete"),
    ("POST", r"/api/reiniciar", "api_reiniciar"),
    ("GET", r"/api/actualizacion", "api_actualizacion"),
    ("GET", r"/api/salud", "api_salud"),
    ("GET", r"/api/cine", "api_cine"),
    ("POST", r"/api/cine/preparar", "api_cine_preparar"),
    ("POST", r"/api/cine/nueva", "api_cine_nueva"),
    ("POST", r"/api/cine/titulos", "api_cine_titulos"),
    ("POST", r"/api/cine/importar", "api_cine_importar"),
    ("GET", r"/api/cine/([pt]\d+)", "api_cine_origen"),
    ("POST", r"/api/cine/([pt]\d+)/miniatura", "api_cine_miniatura"),
    ("GET", r"/api/cine/([pt]\d+)/miniatura/([\w.-]+)", "cine_imagen"),
    ("POST", r"/api/salud/reparar", "api_salud_reparar"),
    ("POST", r"/api/salud/descongelar", "api_salud_descongelar"),
    ("POST", r"/api/salud/apartar-cambios", "api_salud_apartar"),
    ("POST", r"/api/salud/postmortem/tarea", "api_postmortem_tarea"),
    ("POST", r"/api/salud/postmortem/restaurar", "api_postmortem_restaurar"),
    ("GET", r"/api/workshop", "api_workshop"),
    ("POST", r"/api/workshop/instalar", "api_workshop_instalar"),
    ("POST", r"/api/actualizar", "api_actualizar"),
    ("GET", r"/api/weave", "api_weave"),
    ("POST", r"/api/weave/nucleo", "api_weave_nucleo"),
    ("GET", r"/api/modulos", "api_modulos"),
    ("POST", r"/api/modulos/preparar", "api_modulos_preparar"),
    ("GET", r"/api/modulos/rama/(\d+)", "api_modulos_rama"),
    ("POST", r"/api/modulos/entrevista", "api_entrevista"),
    ("POST", r"/api/modulos/crear", "api_modulo_crear"),
    ("GET", r"/api/modulos/([a-z0-9][a-z0-9-]{0,39})/backend", "api_modulo_backend"),
    ("POST", r"/api/modulos/([a-z0-9][a-z0-9-]{0,39})/aprobar", "api_modulo_aprobar"),
    ("POST", r"/api/modulos/([a-z0-9][a-z0-9-]{0,39})/retirar", "api_modulo_retirar"),
    ("POST", r"/api/modulos/([a-z0-9][a-z0-9-]{0,39})/desinstalar", "api_modulo_desinstalar"),
    ("POST", r"/api/modulos/([a-z0-9][a-z0-9-]{0,39})/instalar", "api_modulo_instalar"),
    ("GET", r"/api/modulos/([a-z0-9][a-z0-9-]{0,39})/datos", "api_modulo_datos"),
    ("POST", r"/api/modulos/([a-z0-9][a-z0-9-]{0,39})/datos", "api_modulo_guardar"),
    ("*", r"/api/modulos/([a-z0-9][a-z0-9-]{0,39})/b(/.*)?", "api_modulo_b"),
    ("GET", r"/api/visor/origenes", "api_visor_origenes"),
    ("GET", r"/api/visor/firma", "api_visor_firma"),
    ("POST", r"/api/visor/captura", "api_visor_captura"),
    ("GET", r"/capturas/([\w.-]+\.png)", "captura"),
]

# Lo que deja de contestar cuando el módulo Cine está desinstalado.
RUTAS_DE_CINE = {nombre for _, patron, nombre in RUTAS if patron.startswith("/api/cine")}


class ManejadorContenido(BaseHTTPRequestHandler):
    """El segundo origen (puerto del cliente + 1): módulos y webs del visor, aislados del panel.

    Otro puerto es otro origen: lo que se sirve aquí no puede leer la API del
    panel (no hay CORS) ni mandarle POST (exigen X-Weave, que pide preflight).
    Lo que un módulo necesita lo pide por postMessage y el panel decide.
      GET /_weave/puente.js            el puente (consola y window.weave)
      GET /m/<módulo>/...              un módulo fusionado
      GET /mt/<tarea>/<módulo>/...     un módulo en la rama de una tarea (vista previa)
      GET /v/<p3|t5>/...               una web de un proyecto o de la rama de una tarea
    """

    server_version = "Weave-contenido/0.1"
    ruta_db = _registro.RUTA_DB
    modulos = _modulos.Modulos()
    puerto_principal = 8765

    def log_message(self, *_):
        pass

    def _enviar(self, codigo, datos, tipo):
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(datos)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        p = self.puerto_principal
        self.send_header("Content-Security-Policy", f"frame-ancestors http://127.0.0.1:{p} http://localhost:{p}")
        self.end_headers()
        self.wfile.write(datos)

    def _no(self, codigo, texto):
        self._enviar(codigo, texto.encode("utf-8"), "text/plain; charset=utf-8")

    def do_GET(self):
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
        if host not in ("127.0.0.1", "localhost", "::1"):
            return self._no(403, "Host no permitido.")
        ruta = unquote(urlparse(self.path).path)
        if ruta == "/_weave/puente.js":
            return self._enviar(200, _visor.PUENTE.encode("utf-8"), "text/javascript; charset=utf-8")
        m = (re.fullmatch(r"/m/([a-z0-9][a-z0-9-]{0,39})(/.*)?", ruta)
             or re.fullmatch(r"/mt/(\d+)/([a-z0-9][a-z0-9-]{0,39})(/.*)?", ruta)
             or re.fullmatch(r"/v/([pt]\d+)(/.*)?", ruta))
        if not m:
            return self._no(404, "No encontrado.")
        if m.groups()[-1] is None:  # sin barra final, las rutas relativas de la página saldrían mal
            self.send_response(301)
            self.send_header("Location", ruta + "/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        try:
            con = _tareas.conectar(self.ruta_db)
            try:
                if ruta.startswith("/m/"):
                    archivo = self.modulos.archivo(m[1], m[2])
                elif ruta.startswith("/mt/"):
                    archivo = self.modulos.archivo(m[2], m[3], _base_tarea_modulos(con, m[1], self.modulos))
                else:
                    archivo = _visor.ruta_segura(_base_origen(con, m[1]), m[2])
            finally:
                con.close()
        except (ValueError, ErrorUsuario) as e:
            return self._no(404, str(e))
        if archivo is None:
            return self._no(404, "No existe ese archivo.")
        datos = archivo.read_bytes()
        tipo = _tipo(archivo)
        if tipo.startswith("text/html"):
            datos = _visor.inyectar(datos)
        return self._enviar(200, datos, tipo)


class Servidor(ThreadingHTTPServer):
    """Un solo cliente por puerto. En Windows, SO_REUSEADDR deja que un segundo servidor
    comparta el puerto con el primero; SO_EXCLUSIVEADDRUSE lo impide."""

    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def handle_error(self, request, client_address):
        # Que el navegador cierre la pestaña a media respuesta no es un fallo: sin traza en el registro.
        if isinstance(sys.exc_info()[1], (ConnectionAbortedError, ConnectionResetError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


def enlazar(puerto, esperar=0, manejador=None):
    """El servidor en ese puerto, reintentando hasta `esperar` segundos (un reinicio: el
    cliente viejo aún lo está soltando). None si sigue ocupado."""
    fin = time.monotonic() + max(0, esperar)
    while True:
        try:
            return Servidor(("127.0.0.1", puerto), manejador or Manejador)
        except OSError:
            if time.monotonic() >= fin:
                return None
            time.sleep(0.5)


def servir(puerto=8765, esperar=0):
    srv = enlazar(puerto, esperar)  # primero el puerto: si ya hay un cliente abierto, este no toca nada
    if srv is None:
        print(f"Weave ya está abierto en http://127.0.0.1:{puerto} (u otro programa usa el puerto).")
        return 3
    Manejador.ejecutor = _ejecutor.Ejecutor(Manejador.ruta_db)
    for mid, que in _salud.al_arrancar(Manejador.modulos):   # ¿el cliente anterior murió dentro de un módulo?
        print(f"Módulo {mid}: {que}")
    try:  # una conexión siempre abierta: sin ella, abrir la base tarda a veces segundos (ver registro.ancla)
        _registro.ancla(Manejador.ruta_db)
    except Exception as e:
        print(f"Aviso: no pude dejar abierta la base ({e}).")
    # el catálogo de modelos (OpenRouter y models.dev) se refresca solo una vez al día, salvo que se apague en ajustes
    _catalogo.Diario(Manejador.ruta_db, activo=lambda: _ajustes.leer(Manejador.ruta_db)["catalogo_diario"]).start()
    contenido = enlazar(puerto + 1, min(esperar, 10), ManejadorContenido)  # módulos y visor, en otro origen
    if contenido is None:
        print(f"Aviso: el puerto {puerto + 1} está ocupado; los módulos y el visor de webs no estarán.")
    if contenido:
        ManejadorContenido.puerto_principal = puerto
        ManejadorContenido.modulos = Manejador.modulos
        ManejadorContenido.ruta_db = Manejador.ruta_db
        Manejador.puerto_contenido = puerto + 1
        threading.Thread(target=contenido.serve_forever, daemon=True, name="weave-contenido").start()
    con = _tareas.conectar(Manejador.ruta_db)
    try:  # una tarea que trabajaba cuando se cerró el servidor ya no trabaja
        _purgar_si_toca(con)
        for t in con.execute("SELECT id FROM tareas WHERE estado IN ('preparando', 'trabajando')").fetchall():
            _tareas.actualizar(con, t["id"], estado="parada", error="El servidor se reinició mientras trabajaba.")
            _tareas.evento(con, t["id"], "error", "El servidor se reinició mientras trabajaba.")
        for p in _tareas.proyectos(con):  # restos de ramas que no se pudieron borrar antes
            if Path(p["ruta"]).is_dir() and not _chat.es_carpeta_de_chat(p["ruta"]):
                borradas, fallidas = _ramas.barrer(p["ruta"])
                for x in borradas:
                    print(f"Limpiada: {x}")
                for x in fallidas:
                    print(f"No se pudo limpiar (en uso): {x}")
    finally:
        con.close()
    # la cola: lo que quedó en ella antes de cerrar sigue ahí y va saliendo cuando le toca
    Manejador.despachador = _cola.Despachador(Manejador.ejecutor, Manejador.ruta_db)
    Manejador.despachador.start()
    print(f"Weave en http://127.0.0.1:{puerto}  (Ctrl+C para parar)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        Manejador.despachador.parar()
        srv.server_close()
        if contenido:  # suelta también el segundo puerto, para el cliente que viene detrás
            contenido.shutdown()
            contenido.server_close()
