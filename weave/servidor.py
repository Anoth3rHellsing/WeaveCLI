"""Servidor del cliente de Weave (librería estándar, solo 127.0.0.1).

Protecciones, porque esta API lanza agentes que gastan dinero y ejecutan código:
- escucha solo en 127.0.0.1 y exige un Host local (contra DNS rebinding);
- todo POST exige la cabecera `X-Weave: 1` y JSON: una web de otro origen no
  puede mandarla sin un preflight CORS, que aquí nunca se concede.

Rutas (JSON salvo las dos primeras):
  GET  /                              la página (weave/vista/panel.html)
  GET  /peli/<proyecto>               película de la comparativa
  GET  /api/resumen?excluir=a,b       gasto, comparativa, sombra y fugas
  GET  /api/modelos                   modelos y esfuerzos para elegir a mano
  GET  /api/proyectos                 POST: {ruta, comando_tests}
  POST /api/proyectos/<id>/sensible   {sensible: bool}
  POST /api/proyectos/<id>/tests      {comando}
  POST /api/enrutar                   {proyecto_id, texto} → lo que elegiría Weave
  GET  /api/tareas                    POST: {proyecto_id, texto, manual?}
  GET  /api/tareas/<id>
  GET  /api/tareas/<id>/eventos?desde=N
  GET  /api/tareas/<id>/diff
  POST /api/tareas/<id>/mensaje       {texto}
  POST /api/tareas/<id>/parar | tests | fusionar | descartar
  POST /api/paquete                   bugs y valoraciones → bugs/paquete-*.md
"""

import json
import os
import re
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from weave import ejecutor as _ejecutor
from weave import panel as _panel
from weave import precios as _precios
from weave import proyecto as _proyecto
from weave import ramas as _ramas
from weave import registro as _registro
from weave import tareas as _tareas

ESFUERZOS = ["none", "low", "medium", "high", "max"]
MAX_DIFF = 300_000


class ErrorUsuario(Exception):
    """Algo que el usuario puede arreglar: se devuelve como 400 con el mensaje."""


def _proyecto_json(p):
    ruta = Path(p["ruta"])
    d = dict(p)
    d["existe"] = ruta.is_dir()
    d["sensible"] = (ruta / _proyecto.MARCA_SENSIBLE).exists()
    try:
        d["rama_actual"] = _ramas.rama_actual(ruta) if d["existe"] else None
    except _ramas.ErrorGit:
        d["rama_actual"] = None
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


def _tarea_json(con, t, ej):
    if t["estado"] in _tareas.ABIERTAS:
        t = _rescatar(con, _tareas.tarea(con, t["id"]), ej)
    d = dict(t)
    ses = _tareas.sesiones(t)
    d.update(_tareas.coste(con, ses))
    d["trabajando"] = ej.trabajando(t["id"])
    d["ultima_llamada"] = None
    if ses:
        marcas = ", ".join("?" for _ in ses)
        f = con.execute(f"SELECT MAX(ts_utc) FROM runs WHERE sesion_id IN ({marcas}) OR sesion_madre IN ({marcas})",
                        (*ses, *ses)).fetchone()
        d["ultima_llamada"] = f[0]
    return d


class Manejador(BaseHTTPRequestHandler):
    server_version = "Weave/0.2"
    ruta_db = _registro.RUTA_DB
    dir_peliculas = _panel.DIR_PELICULAS
    dir_bugs = _panel.DIR_BUGS
    ejecutor = None  # se pone en servir(); los tests ponen uno con un Hermes falso

    def log_message(self, *_):
        pass

    # ---------- respuesta ----------
    def _enviar(self, codigo, cuerpo, tipo="application/json; charset=utf-8"):
        datos = cuerpo if isinstance(cuerpo, bytes) else cuerpo.encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(datos)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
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

    def _cuerpo(self):
        largo = int(self.headers.get("Content-Length") or 0)
        if largo > 200_000:
            raise ErrorUsuario("demasiado grande")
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

    def _despachar(self, metodo):
        if not self._host_local():
            return self._texto(403, "Host no permitido.")
        url = urlparse(self.path)
        for m, patron, nombre in RUTAS:
            if m != metodo:
                continue
            r = re.fullmatch(patron, url.path)
            if not r:
                continue
            try:
                cuerpo = self._cuerpo() if metodo == "POST" else None
                con = _tareas.conectar(self.ruta_db)
                try:
                    return getattr(self, nombre)(con, url, cuerpo, *r.groups())
                finally:
                    con.close()
            except PermissionError as e:
                return self._json(403, {"error": str(e)})
            except (ErrorUsuario, ValueError, _ramas.ErrorGit) as e:
                return self._json(400, {"error": str(e)})
        return self._texto(404, "No encontrado.")

    # ---------- páginas ----------
    def pagina(self, con, url, _):
        return self._enviar(200, _panel.VISTA.read_bytes(), "text/html; charset=utf-8")

    def pelicula(self, con, url, _, nombre):
        nombre = unquote(nombre).strip("/")
        archivo = Path(self.dir_peliculas) / nombre / "dist" / "pelicula.html"
        if _panel.NOMBRE_VALIDO.match(nombre) and archivo.is_file():
            return self._enviar(200, archivo.read_bytes(), "text/html; charset=utf-8")
        return self._texto(404, "No hay película para ese proyecto.")

    # ---------- gasto y paquete ----------
    def api_resumen(self, con, url, _):
        excluir = [p for p in parse_qs(url.query).get("excluir", [""])[0].split(",") if p]
        return self._json(200, _panel.resumen(con, excluir, self.dir_peliculas))

    def api_paquete(self, con, url, datos):
        ruta = _panel.escribir_paquete(datos, self.dir_bugs)
        rel = ruta.relative_to(_panel.RAIZ) if ruta.is_relative_to(_panel.RAIZ) else ruta
        return self._json(200, {"ok": True, "paquete": rel.as_posix()})

    def api_modelos(self, con, url, _):
        d = _precios.leer()
        vistos, modelos = set(), []
        for m in _precios.modelos(d).values():
            if m.get("id_api") and m["id_api"] not in vistos:
                vistos.add(m["id_api"])
                modelos.append({"id": m["id_api"], "proveedor": m["proveedor"],
                                "nombre": m["nombre"].split(",")[0]})
        return self._json(200, {"modelos": modelos, "esfuerzos": ESFUERZOS})

    # ---------- proyectos ----------
    def api_proyectos(self, con, url, _):
        return self._json(200, [_proyecto_json(p) for p in _tareas.proyectos(con)])

    def api_proyecto_alta(self, con, url, datos):
        """Alta automática: crea la carpeta si se pide, git init, identidad,
        .gitignore, commit inicial y comando de tests detectado; solo lo que falte."""
        ruta = str(datos.get("ruta") or "").strip().strip('"')
        if not ruta:
            raise ErrorUsuario("Falta la ruta del proyecto.")
        if ".weave-ramas" in Path(ruta).parts:
            raise ErrorUsuario("Esa carpeta es una rama de tarea; da de alta el repo principal.")
        raiz, pasos = _ramas.preparar_repo(ruta, crear=bool(datos.get("crear")))
        if _proyecto.carpeta_principal(raiz) != raiz:
            raise ErrorUsuario("Esa carpeta es una rama de tarea; da de alta el repo principal.")
        comando = str(datos.get("comando_tests") or "").strip() or _ramas.detectar_tests(raiz)
        if comando and not datos.get("comando_tests"):
            pasos.append(f"Comando de tests detectado: {comando}")
        p = _tareas.alta_proyecto(con, raiz, comando)
        return self._json(200, dict(_proyecto_json(p), pasos=pasos))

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
            marca.write_text("Proyecto sensible: Weave nunca lo envía a DeepSeek.\n", encoding="utf-8")
        elif marca.exists():
            marca.unlink()
        return self._json(200, _proyecto_json(p))

    def api_proyecto_tests(self, con, url, datos, pid):
        self._proyecto_o_404(con, pid)
        _tareas.cambiar_tests(con, int(pid), str(datos.get("comando") or "").strip())
        return self._json(200, _proyecto_json(_tareas.proyecto(con, int(pid))))

    # ---------- tareas ----------
    def api_enrutar(self, con, url, datos):
        p = self._proyecto_o_404(con, datos.get("proyecto_id"))
        _, sensible = _proyecto.describir(p["ruta"])
        e = _ejecutor.elegir_modelo(str(datos.get("texto") or ""), sensible)
        return self._json(200, dict(e, sensible=sensible))

    def api_tareas(self, con, url, _):
        return self._json(200, [_tarea_json(con, t, self.ejecutor) for t in _tareas.lista(con)])

    def api_tarea_nueva(self, con, url, datos):
        texto = str(datos.get("texto") or "").strip()
        if not texto:
            raise ErrorUsuario("Escribe qué hay que hacer.")
        self._proyecto_o_404(con, datos.get("proyecto_id"))
        manual = datos.get("manual") or None
        tid = self.ejecutor.nueva(int(datos["proyecto_id"]), texto, manual=manual)
        return self._json(200, {"id": tid})

    def _tarea_o_404(self, con, tid):
        t = _tareas.tarea(con, int(tid))
        if t is None:
            raise ErrorUsuario("No existe esa tarea.")
        return t

    def api_tarea(self, con, url, _, tid):
        t = self._tarea_o_404(con, tid)
        d = _tarea_json(con, t, self.ejecutor)
        d["diff_mas"] = d["diff_menos"] = 0
        if t["rama"] and t["estado"] not in _tareas.CERRADAS:
            d["diff_mas"], d["diff_menos"] = _ramas.lineas_cambiadas(t["proyecto_ruta"], t["rama"], t["base"])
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
        self.ejecutor.continuar(int(tid), texto)
        return self._json(200, {"ok": True})

    def api_escalar(self, con, url, datos, tid):
        self._tarea_o_404(con, tid)
        texto = str(datos.get("texto") or "").strip() or None
        antes, despues = self.ejecutor.escalar(int(tid), datos.get("modelo") or None,
                                               datos.get("esfuerzo") or None, texto)
        return self._json(200, {"de": antes, "a": despues, "mensaje_enviado": bool(texto)})

    def api_parar(self, con, url, _, tid):
        self._tarea_o_404(con, tid)
        return self._json(200, {"ok": self.ejecutor.parar(int(tid))})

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
    ("GET", r"/peli/(.+)", "pelicula"),
    ("GET", r"/api/resumen", "api_resumen"),
    ("GET", r"/api/modelos", "api_modelos"),
    ("GET", r"/api/proyectos", "api_proyectos"),
    ("POST", r"/api/proyectos", "api_proyecto_alta"),
    ("POST", r"/api/proyectos/(\d+)/sensible", "api_proyecto_sensible"),
    ("POST", r"/api/proyectos/(\d+)/tests", "api_proyecto_tests"),
    ("POST", r"/api/proyectos/(\d+)/limpiar", "api_proyecto_limpiar"),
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
    ("POST", r"/api/tareas/(\d+)/escalar", "api_escalar"),
    ("POST", r"/api/tareas/(\d+)/tests", "api_tests"),
    ("POST", r"/api/tareas/(\d+)/fusionar", "api_fusionar"),
    ("POST", r"/api/tareas/(\d+)/descartar", "api_descartar"),
    ("POST", r"/api/paquete", "api_paquete"),
]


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


def servir(puerto=8765, dir_peliculas=_panel.DIR_PELICULAS):
    try:  # primero el puerto: si ya hay un cliente abierto, este no toca nada
        srv = Servidor(("127.0.0.1", puerto), Manejador)
    except OSError:
        print(f"Weave ya está abierto en http://127.0.0.1:{puerto} (u otro programa usa el puerto).")
        return 3
    Manejador.dir_peliculas = Path(dir_peliculas)
    Manejador.ejecutor = _ejecutor.Ejecutor(Manejador.ruta_db)
    con = _tareas.conectar(Manejador.ruta_db)
    try:  # una tarea que trabajaba cuando se cerró el servidor ya no trabaja
        for t in con.execute("SELECT id FROM tareas WHERE estado IN ('preparando', 'trabajando')").fetchall():
            _tareas.actualizar(con, t["id"], estado="parada", error="El servidor se reinició mientras trabajaba.")
            _tareas.evento(con, t["id"], "error", "El servidor se reinició mientras trabajaba.")
        for p in _tareas.proyectos(con):  # restos de ramas que no se pudieron borrar antes
            if Path(p["ruta"]).is_dir():
                borradas, fallidas = _ramas.barrer(p["ruta"])
                for x in borradas:
                    print(f"Limpiada: {x}")
                for x in fallidas:
                    print(f"No se pudo limpiar (en uso): {x}")
    finally:
        con.close()
    print(f"Weave en http://127.0.0.1:{puerto}  (Ctrl+C para parar)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
