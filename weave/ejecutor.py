"""Lanza Hermes para una tarea y guarda lo que pasa, en vivo.

Cada vuelta es `hermes chat --query-file F --format stream-json` en el
worktree de la tarea (la primera crea la sesión; las siguientes la continúan
con --resume). Los eventos JSON se guardan en la tabla `eventos`; los
trozos de texto se juntan para no escribir uno por palabra.

Sin terminal, Hermes aprueba solo los comandos peligrosos, y por eso se
trabaja siempre en la rama paralela. La barrera del plugin
(hermes_plugin) bloquea push, merge y cambios de rama allí.
"""

import json
import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from weave import enrutado as _enrutado
from weave import precios as _precios
from weave import proyecto as _proyecto
from weave import ramas as _ramas
from weave import tareas as _tareas

HERMES = os.environ.get("WEAVE_HERMES") or str(Path(os.environ.get("LOCALAPPDATA", "")) / "hermes" / "bin" / "hermes.exe")
AUTOR = "Weave <weave@localhost>"
JUNTAR_TEXTO_S = 0.4


def elegir_modelo(texto, sensible, enrutado=None, datos_precios=None, manual=None):
    """Lo que Weave elige para la tarea (o la elección manual, validada)."""
    enrutado = enrutado or _enrutado.leer()
    datos_precios = datos_precios or _precios.leer()
    clase, motivo = _enrutado.clasificar(enrutado, texto)
    if manual:
        modelo = manual["modelo"]
        proveedor = _enrutado._proveedor(datos_precios, modelo)
        if sensible and proveedor == "deepseek":
            raise ValueError("Este proyecto es sensible: no puede ir a DeepSeek.")
        return {"clase": clase, "motivo": motivo, "proveedor": proveedor, "modelo": modelo,
                "esfuerzo": manual.get("esfuerzo") or "medium", "origen": "manual"}
    proveedor, modelo, esfuerzo = _enrutado.elegir(enrutado, datos_precios, clase, 0, sensible)
    return {"clase": clase, "motivo": motivo, "proveedor": proveedor, "modelo": modelo,
            "esfuerzo": esfuerzo, "origen": "weave"}


def nota_rama(rama, base, proyecto):
    """Reglas que se anteponen a la primera vuelta de cada tarea. Sin palabras
    clave del clasificador (ver enrutado.md) para no cambiar la clase de la tarea."""
    return (f"[Weave] Trabajas en la rama {rama} del proyecto {proyecto}, en una carpeta aparte. "
            f"Cuando el usuario dé el visto bueno, todo se fusionará en {base}.\n"
            "Reglas:\n"
            "- Deja en esta carpeta todo lo que produzcas: código, builds, ejecutables, datos. "
            "Weave lo guarda todo en la rama, también lo que esté en .gitignore.\n"
            f"- No hagas commit, push ni merge, y no cambies de rama: Weave guarda tu trabajo en {rama}.\n"
            "- Al acabar, di qué hiciste y cómo se prueba.\n\n"
            "Encargo del usuario:\n")


MAX_RELEVO = 12_000


def texto_relevo(con, t, mensaje):
    """Lo que necesita un modelo que toma una tarea a medias: qué pidió el usuario,
    qué contestó cada vuelta y qué hay en la rama. Sin palabras clave del
    clasificador en el texto fijo (el mensaje del usuario va al final y es el que clasifica)."""
    evs = _tareas.eventos(con, t["id"])
    partes, total = [], 0
    for e in evs[:-1] if evs and evs[-1]["tipo"] == "usuario" else evs:  # el último mensaje va aparte
        if e["tipo"] == "usuario":
            trozo = f"\n[usuario]\n{e['texto'].strip()[:2000]}\n"
        elif e["tipo"] == "fin" and (e["texto"] or "").strip():
            trozo = f"\n[respuesta del modelo anterior]\n{e['texto'].strip()[:2500]}\n"
        elif e["tipo"] == "sistema" and (e["texto"] or "").startswith("Escalada:"):
            trozo = f"\n[{e['texto'].split('.')[0]}]\n"
        else:
            continue
        partes.append(trozo)
        total += len(trozo)
    texto_hist = "".join(partes)
    if total > MAX_RELEVO:  # se queda con lo más reciente
        texto_hist = "…(lo más antiguo, recortado)…\n" + texto_hist[-MAX_RELEVO:]
    try:
        commits = _ramas.commits(t["proyecto_ruta"], t["rama"], t["base"])
        stat, _ = _ramas.resumen_diff(t["proyecto_ruta"], t["rama"], t["base"])
    except _ramas.ErrorGit:
        commits, stat = [], ""
    return ("Relevo: otro modelo empezó esta tarea y ahora la sigues tú, en la misma carpeta y la misma rama. "
            "El código ya está aquí: léelo antes de cambiar nada.\n\n"
            "Conversación hasta ahora (mensajes del usuario y respuestas finales de cada vuelta):\n"
            f"{texto_hist.strip() or '(vacía)'}\n\n"
            f"Commits de la rama:\n{chr(10).join(commits) or '(ninguno)'}\n\n"
            f"Archivos que cambió la rama:\n{stat.strip() or '(ninguno)'}\n\n"
            "Mensaje nuevo del usuario:\n" + mensaje)


def texto_eleccion(e):
    if e["origen"] != "weave":
        return f"Elegido a mano: {e['modelo']} · {e['esfuerzo']}"
    porque = ("ninguna palabra clave: clase por defecto" if e["motivo"] == "por defecto"
              else f"por «{e['motivo']}»")
    return f"Weave elige {e['modelo']} · {e['esfuerzo']} (clase {e['clase']}; {porque})"


def comando(tarea, archivo_prompt, hermes=HERMES):
    base = list(hermes) if isinstance(hermes, (list, tuple)) else [hermes]
    cmd = [*base, "chat", "--query-file", str(archivo_prompt), "--provider", tarea["proveedor"],
           "-m", tarea["modelo"], "--reasoning", tarea["esfuerzo"], "--format", "stream-json"]
    if tarea["sesion_id"]:
        cmd += ["--resume", tarea["sesion_id"]]
    return cmd


def interpretar(linea):
    """Una línea de la salida de Hermes → (tipo, texto, datos) o None si no aporta."""
    linea = linea.rstrip("\r\n")
    if not linea.strip():
        return None
    if linea.startswith("Session: ") or linea.startswith("session_id: "):
        return ("sesion", linea.split(": ", 1)[1].strip(), None)
    try:
        ev = json.loads(linea)
    except json.JSONDecodeError:
        return ("sistema", linea[:2000], None)
    tipo = ev.get("type")
    if tipo == "text":
        return ("texto", ev.get("text", ""), None)
    if tipo == "tool_use":
        return ("herramienta", ev.get("name", ""), {"input": ev.get("input"), "id": ev.get("tool_call_id")})
    if tipo == "tool_result":
        salida = ev.get("output")
        salida = salida if isinstance(salida, str) else json.dumps(salida, ensure_ascii=False)
        return ("resultado", ev.get("name", ""), {"output": salida[:6000], "id": ev.get("tool_call_id")})
    if tipo == "result":
        return ("fin", ev.get("text", ""), {k: ev.get(k) for k in ("session_id", "exit_code", "tokens", "duration_ms")})
    if tipo == "system":
        return ("sistema", f"{ev.get('subtype', '')} · {ev.get('model', '')}".strip(" ·"), None)
    return ("sistema", linea[:2000], None)


class Ejecutor:
    def __init__(self, ruta_db=None, hermes=HERMES, autor=AUTOR):
        self.ruta_db = ruta_db
        self.hermes = hermes
        self.autor = autor
        self.procesos = {}
        self.parar_pedido = set()
        self.cerrojo = threading.Lock()

    def _con(self):
        return _tareas.conectar(self.ruta_db)

    # ----- API -----
    def nueva(self, proyecto_id, texto, manual=None, esperar=False):
        con = self._con()
        try:
            p = _tareas.proyecto(con, proyecto_id)
            if p is None:
                raise ValueError("No existe ese proyecto.")
            _, sensible = _proyecto.describir(p["ruta"])
            eleccion = elegir_modelo(texto, sensible, manual=manual)
            tid = _tareas.crear(con, proyecto_id, texto, eleccion, sensible)
            _tareas.evento(con, tid, "usuario", texto)
            _tareas.evento(con, tid, "sistema", texto_eleccion(eleccion))
        finally:
            con.close()
        self._lanzar(tid, texto, esperar)
        return tid

    def continuar(self, tarea_id, texto, esperar=False):
        con = self._con()
        try:
            t = _tareas.tarea(con, tarea_id)
            if t is None:
                raise ValueError("No existe esa tarea.")
            if t["estado"] in _tareas.ABIERTAS:
                raise ValueError("La tarea sigue trabajando: espera a que termine o párala.")
            if t["estado"] in _tareas.CERRADAS:
                raise ValueError(f"La tarea ya está {t['estado']}.")
            _tareas.evento(con, tarea_id, "usuario", texto)
            # ya, no cuando arranque el hilo: si no, la interfaz la ve "lista" un instante
            _tareas.actualizar(con, tarea_id, estado="trabajando", error=None)
        finally:
            con.close()
        self._lanzar(tarea_id, texto, esperar)

    def escalar(self, tarea_id, destino=None, esfuerzo=None, texto=None, esperar=False):
        """Cambia el modelo de la tarea (la sesión de Hermes sigue: el modelo nuevo
        ve todo lo anterior). Si viene `texto`, lo manda ya con el modelo nuevo.
        Devuelve (antes, después) como textos 'modelo · esfuerzo'."""
        con = self._con()
        try:
            t = _tareas.tarea(con, tarea_id)
            if t is None:
                raise ValueError("No existe esa tarea.")
            if t["estado"] in _tareas.CERRADAS:
                raise ValueError(f"La tarea ya está {t['estado']}.")
            if self.trabajando(tarea_id) or t["estado"] in _tareas.ABIERTAS:
                raise ValueError("La tarea sigue trabajando: párala antes de escalar.")
            if destino and not _enrutado.modelo_de_alias(destino):
                raise ValueError(f"No conozco el modelo «{destino}». Prueba: opus, sonnet, haiku, fable, pro, flash.")
            modelo, nuevo_esf = _enrutado.escalar(t["modelo"], t["esfuerzo"], bool(t["sensible"]),
                                                  _enrutado.modelo_de_alias(destino) if destino else None, esfuerzo)
            proveedor = _enrutado._proveedor(_precios.leer(), modelo)
            antes, despues = f"{t['modelo']} · {t['esfuerzo']}", f"{modelo} · {nuevo_esf}"
            # Hermes no deja retomar una sesión con otro -m/--reasoning (solo /model en el chat
            # interactivo). Se abre una sesión nueva con un relevo: además sale más barato que
            # hacer releer al modelo nuevo todo el historial.
            previas = _tareas.sesiones(t)
            _tareas.actualizar(con, tarea_id, modelo=modelo, proveedor=proveedor, esfuerzo=nuevo_esf,
                               eleccion="escalada", sesion_id=None, relevo=1,
                               sesiones_previas=json.dumps(previas))
            _tareas.evento(con, tarea_id, "sistema",
                           f"Escalada: {antes} → {despues}. El modelo nuevo empieza sesión con un relevo: "
                           "tus mensajes, las respuestas de cada vuelta y lo que hay en la rama.",
                           {"escalada": {"de": antes, "a": despues}})
        finally:
            con.close()
        if texto:
            self.continuar(tarea_id, texto, esperar=esperar)
        return antes, despues

    def parar(self, tarea_id):
        with self.cerrojo:
            proc = self.procesos.get(tarea_id)
            self.parar_pedido.add(tarea_id)
        if proc and proc.poll() is None:
            proc.terminate()
            return True
        return False

    def trabajando(self, tarea_id):
        with self.cerrojo:
            p = self.procesos.get(tarea_id)
        return p is not None and p.poll() is None

    # ----- interno -----
    def _lanzar(self, tarea_id, texto, esperar):
        h = threading.Thread(target=self._vuelta, args=(tarea_id, texto), daemon=True, name=f"weave-t{tarea_id}")
        h.start()
        if esperar:
            h.join()

    def _vuelta(self, tarea_id, texto):
        con = self._con()
        try:
            self._vuelta_con(con, tarea_id, texto)
        except Exception as e:  # cualquier fallo queda visible en la tarea
            _tareas.evento(con, tarea_id, "error", f"{type(e).__name__}: {e}")
            _tareas.actualizar(con, tarea_id, estado="error", error=str(e))
        finally:
            with self.cerrojo:
                self.procesos.pop(tarea_id, None)
                self.parar_pedido.discard(tarea_id)
            con.close()

    def _vuelta_con(self, con, tarea_id, texto):
        t = _tareas.tarea(con, tarea_id)
        if not t["worktree"]:
            _tareas.actualizar(con, tarea_id, estado="preparando")
            ruta, rama, base = _ramas.crear(t["proyecto_ruta"], tarea_id)
            _tareas.actualizar(con, tarea_id, worktree=str(ruta), rama=rama, base=base)
            _tareas.evento(con, tarea_id, "sistema", f"Rama {rama} desde {base}, en {ruta}")
            t = _tareas.tarea(con, tarea_id)
        primera = not (t["vueltas"] or 0)
        relevo = bool(t["relevo"]) and not primera
        prompt = texto
        if relevo:
            prompt = nota_rama(t["rama"], t["base"], t["proyecto"]) + texto_relevo(con, t, texto)
        elif primera:
            prompt = nota_rama(t["rama"], t["base"], t["proyecto"]) + texto
        _tareas.actualizar(con, tarea_id, estado="trabajando", error=None, relevo=0,
                           vueltas=(t["vueltas"] or 0) + 1)

        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as f:
            f.write(prompt)
            archivo = f.name
        entorno = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        try:
            proc = subprocess.Popen(comando(t, archivo, self.hermes), cwd=t["worktree"], stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True,
                                    encoding="utf-8", errors="replace", bufsize=1, env=entorno)
            with self.cerrojo:
                self.procesos[tarea_id] = proc
            try:
                resultado = self._leer(con, tarea_id, proc)
            finally:
                codigo = proc.wait()
                proc.stdout.close()
        finally:
            try:
                os.unlink(archivo)
            except OSError:
                pass

        with self.cerrojo:
            parada = tarea_id in self.parar_pedido
        h = _ramas.guardar(t["worktree"], f"Weave t{tarea_id}: {t['titulo']}", autor=self.autor)
        if h:
            _tareas.evento(con, tarea_id, "sistema", f"Cambios guardados en la rama: commit {h}")
        if parada:
            estado, error = "parada", "Parada por el usuario."
        elif codigo != 0 or (resultado and resultado.get("exit_code")):
            estado, error = "error", f"Hermes terminó con código {codigo or resultado.get('exit_code')}."
        else:
            estado, error = "lista", None
        _tareas.actualizar(con, tarea_id, estado=estado, error=error, ultimo_commit=h or t["ultimo_commit"])
        if error:
            _tareas.evento(con, tarea_id, "error", error)

    def _leer(self, con, tarea_id, proc):
        """Lee la salida de Hermes hasta que termina; devuelve los datos del evento final."""
        buffer, desde, resultado = [], time.monotonic(), None

        def volcar():
            nonlocal buffer
            if buffer:
                _tareas.evento(con, tarea_id, "texto", "".join(buffer))
                buffer = []

        for linea in proc.stdout:
            r = interpretar(linea)
            if r is None:
                continue
            tipo, texto, datos = r
            if tipo == "texto":
                if not buffer:
                    desde = time.monotonic()
                buffer.append(texto)
                if time.monotonic() - desde > JUNTAR_TEXTO_S:
                    volcar()
                continue
            volcar()
            if tipo == "sesion":
                if not _tareas.tarea(con, tarea_id)["sesion_id"]:
                    _tareas.actualizar(con, tarea_id, sesion_id=texto)
                continue
            if tipo == "fin":
                resultado = datos or {}
                if resultado.get("session_id"):
                    _tareas.actualizar(con, tarea_id, sesion_id=resultado["session_id"])
            _tareas.evento(con, tarea_id, tipo, texto, datos)
        volcar()
        return resultado
