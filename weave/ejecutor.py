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
import re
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

def _hermes_por_defecto():
    """WEAVE_HERMES manda; si no, el instalador de Windows (%LOCALAPPDATA%\\hermes\\bin) o el de
    macOS/Linux (en el PATH o en ~/.local/bin)."""
    if os.environ.get("WEAVE_HERMES"):
        return os.environ["WEAVE_HERMES"]
    if os.name == "nt":
        return str(Path(os.environ.get("LOCALAPPDATA", "")) / "hermes" / "bin" / "hermes.exe")
    import shutil
    return shutil.which("hermes") or str(Path.home() / ".local" / "bin" / "hermes")


HERMES = _hermes_por_defecto()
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
            "- Tests obligatorios: cada cambio lleva sus tests automáticos y los dejas pasando. Ponlos donde el "
            "proyecto ya los tenga; si no hay, en una carpeta tests/ (Python: unittest). Weave los corre solo al "
            "terminar cada vuelta.\n"
            "- Al acabar, di qué hiciste y el comando exacto de los tests.\n\n"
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


MAX_ASUNTO = 72
MAX_CUERPO_COMMIT = 1500


def mensaje_commit(tarea_id, titulo, resumen):
    """Mensaje del commit de una vuelta: el resumen del agente dice qué cambió; el encargo
    va al final. Sin resumen (vuelta parada o con error), el título de la tarea, como antes."""
    lineas = []
    for l in (resumen or "").replace("\r\n", "\n").split("\n"):
        l = re.sub(r"\*\*|`", "", re.sub(r"^\s*(#+|>|[-*•]|\d+[.)])\s+", "", l)).strip()
        if l:
            lineas.append(l)
    if not lineas:
        return f"Weave t{tarea_id}: {titulo}"
    asunto = f"Weave t{tarea_id}: {lineas[0]}"
    if len(asunto) > MAX_ASUNTO:
        corte = asunto[:MAX_ASUNTO - 1].rsplit(" ", 1)[0]
        asunto = (corte if len(corte) > 20 else asunto[:MAX_ASUNTO - 1]) + "…"
    cuerpo = "\n".join(lineas[1:])
    if len(cuerpo) > MAX_CUERPO_COMMIT:
        cuerpo = cuerpo[:MAX_CUERPO_COMMIT].rsplit("\n", 1)[0] + "\n…"
    return "\n\n".join(x for x in (asunto, cuerpo, f"Encargo: {titulo}") if x)


def texto_eleccion(e):
    if e["origen"] != "weave":
        return f"Elegido a mano: {e['modelo']} · {e['esfuerzo']}"
    porque = ("ninguna palabra clave: clase por defecto" if e["motivo"] == "por defecto"
              else f"por «{e['motivo']}»")
    return f"Weave elige {e['modelo']} · {e['esfuerzo']} (clase {e['clase']}; {porque})"


def comando(tarea, archivo_prompt, hermes=HERMES, imagen=None):
    base = list(hermes) if isinstance(hermes, (list, tuple)) else [hermes]
    cmd = [*base, "chat", "--query-file", str(archivo_prompt), "--provider", tarea["proveedor"],
           "-m", tarea["modelo"], "--reasoning", tarea["esfuerzo"], "--format", "stream-json"]
    if tarea["sesion_id"]:
        cmd += ["--resume", tarea["sesion_id"]]
    if imagen:  # p. ej. una captura del visor de webs
        cmd += ["--image", str(imagen)]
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
        self.hilos = {}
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

    def continuar(self, tarea_id, texto, esperar=False, imagen=None):
        con = self._con()
        try:
            t = _tareas.tarea(con, tarea_id)
            if t is None:
                raise ValueError("No existe esa tarea.")
            if t["estado"] in _tareas.ABIERTAS:
                raise ValueError("La tarea sigue trabajando: espera a que termine o párala.")
            if t["estado"] in _tareas.CERRADAS:
                raise ValueError(f"La tarea ya está {t['estado']}.")
            _tareas.evento(con, tarea_id, "usuario", texto, {"imagen": str(imagen)} if imagen else None)
            # ya, no cuando arranque el hilo: si no, la interfaz la ve "lista" un instante
            _tareas.actualizar(con, tarea_id, estado="trabajando", error=None)
        finally:
            con.close()
        self._lanzar(tarea_id, texto, esperar, imagen)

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
        """Para la vuelta. Si Hermes aún no arrancó, la orden queda anotada y se aplica en
        cuanto el proceso exista (ver _vuelta_con)."""
        with self.cerrojo:
            proc = self.procesos.get(tarea_id)
            hilo = self.hilos.get(tarea_id)
            self.parar_pedido.add(tarea_id)
        if proc and proc.poll() is None:
            proc.terminate()
            return True
        return hilo is not None and hilo.is_alive()

    def trabajando(self, tarea_id):
        """True si la tarea tiene una vuelta viva: su hilo (aunque Hermes aún no arrancó) o su proceso."""
        with self.cerrojo:
            p = self.procesos.get(tarea_id)
            h = self.hilos.get(tarea_id)
        return (p is not None and p.poll() is None) or (h is not None and h.is_alive())

    # ----- interno -----
    def _lanzar(self, tarea_id, texto, esperar, imagen=None):
        h = threading.Thread(target=self._vuelta, args=(tarea_id, texto, imagen), daemon=True, name=f"weave-t{tarea_id}")
        with self.cerrojo:
            self.hilos[tarea_id] = h
        h.start()
        if esperar:
            h.join()

    def _vuelta(self, tarea_id, texto, imagen=None):
        con = None
        try:
            con = self._con()
            self._vuelta_con(con, tarea_id, texto, imagen=imagen)
        except Exception as e:  # cualquier fallo, también al conectar, queda visible en la tarea
            self._marcar_error(con, tarea_id, f"{type(e).__name__}: {e}")
        finally:
            with self.cerrojo:
                self.procesos.pop(tarea_id, None)
                self.hilos.pop(tarea_id, None)
                self.parar_pedido.discard(tarea_id)
            if con is not None:
                con.close()

    def _marcar_error(self, con, tarea_id, mensaje, intentos=10):
        """Deja la tarea en error aunque la base esté ocupada: nunca debe quedar 'trabajando' sin vuelta."""
        for i in range(intentos):
            try:
                c = con or self._con()
                _tareas.evento(c, tarea_id, "error", mensaje)
                _tareas.actualizar(c, tarea_id, estado="error", error=mensaje)
                if c is not con:
                    c.close()
                return
            except Exception:
                time.sleep(0.5 * (i + 1))
                con = None

    def _vuelta_con(self, con, tarea_id, texto, automatica=False, imagen=None):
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
            proc = subprocess.Popen(comando(t, archivo, self.hermes, imagen), cwd=t["worktree"], stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True,
                                    encoding="utf-8", errors="replace", bufsize=1, env=entorno)
            with self.cerrojo:
                self.procesos[tarea_id] = proc
                if tarea_id in self.parar_pedido:  # pidieron parar mientras arrancaba
                    proc.terminate()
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
        h, fallo_guardar = self._guardar_rama(con, t, (resultado or {}).get("texto"))
        if parada:
            estado, error = "parada", "Parada por el usuario."
        elif codigo != 0 or (resultado and resultado.get("exit_code")):
            estado, error = "error", f"Hermes terminó con código {codigo or resultado.get('exit_code')}."
        else:
            estado, error = "lista", None
        if fallo_guardar:  # el trabajo sigue en la carpeta: que no parezca que hay que repetir la vuelta
            estado = "error" if estado == "lista" else estado
            error = f"{error} {fallo_guardar}" if error else fallo_guardar
        _tareas.actualizar(con, tarea_id, estado=estado, error=error, ultimo_commit=h or t["ultimo_commit"])
        if error:
            _tareas.evento(con, tarea_id, "error", error)
        elif estado == "lista":
            self._tests_tras_vuelta(con, tarea_id, automatica)

    def _guardar_rama(self, con, t, resumen=None):
        """Guarda la carpeta de la tarea en su rama. Devuelve (hash o None, fallo o None).
        Un fallo de git aquí no puede tumbar la vuelta: el trabajo está en la carpeta y se
        puede guardar después sin llamar al modelo (guardar_pendiente)."""
        avisos = []
        try:
            h = _ramas.guardar(t["worktree"], mensaje_commit(t["id"], t["titulo"], resumen), autor=self.autor,
                               avisos=avisos)
        except (_ramas.ErrorGit, subprocess.TimeoutExpired, OSError) as e:
            h = None
            fallo = (f"No pude guardar los cambios en la rama ({e}). El trabajo sigue en la carpeta de la tarea: "
                     "pulsa [G] «guardar y probar» para guardarlo sin gastar otra vuelta.")
        else:
            fallo = None
        for a in avisos:
            _tareas.evento(con, t["id"], "sistema", a)
        if h:
            _tareas.evento(con, t["id"], "sistema", f"Cambios guardados en la rama: commit {h}")
        return h, fallo

    def guardar_pendiente(self, tarea_id):
        """Guarda en la rama lo que quedó en la carpeta y corre los tests, sin llamar a ningún
        modelo. Para una vuelta que terminó (o se cortó) y no se llegó a guardar."""
        con = self._con()
        try:
            t = _tareas.tarea(con, tarea_id)
            if t is None:
                raise ValueError("No existe esa tarea.")
            if self.trabajando(tarea_id) or t["estado"] in _tareas.ABIERTAS:
                raise ValueError("La tarea sigue trabajando: espera a que termine o párala.")
            if t["estado"] in _tareas.CERRADAS:
                raise ValueError(f"La tarea ya está {t['estado']}.")
            if not t["worktree"] or not Path(t["worktree"]).is_dir():
                raise ValueError("La tarea no tiene carpeta de trabajo que guardar.")
            resumen = next((e["texto"] for e in reversed(_tareas.eventos(con, tarea_id))
                            if e["tipo"] == "fin" and (e["texto"] or "").strip()), None)
            h, fallo = self._guardar_rama(con, t, resumen)
            if fallo:
                raise ValueError(fallo)
            _tareas.actualizar(con, tarea_id, estado="lista", error=None, ultimo_commit=h or t["ultimo_commit"])
            _tareas.evento(con, tarea_id, "sistema", "Guardado sin llamar al modelo." if h
                           else "No había cambios sin guardar en la carpeta.")
            self._tests_tras_vuelta(con, tarea_id, automatica=True)  # automatica: no lanza otra vuelta
            t = _tareas.tarea(con, tarea_id)
            return {"commit": h, "estado": t["estado"], "tests_ok": t["tests_ok"]}
        finally:
            con.close()

    def comando_tests(self, con, t):
        """El del proyecto o, si no tiene, el que se detecte en la rama (y se guarda en el proyecto)."""
        if t["comando_tests"]:
            return t["comando_tests"]
        detectado = _ramas.detectar_tests(t["worktree"]) if t["worktree"] else None
        if detectado:
            _tareas.cambiar_tests(con, t["proyecto_id"], detectado)
            _tareas.evento(con, t["id"], "sistema", f"Comando de tests detectado en la rama y guardado en el proyecto: {detectado}")
        return detectado

    def _tests_tras_vuelta(self, con, tarea_id, automatica):
        """Tests obligatorios: se corren solos al acabar cada vuelta. Si no hay o están en
        rojo, se le pide al agente que lo arregle, una sola vez por mensaje del usuario."""
        t = _tareas.tarea(con, tarea_id)
        comando = self.comando_tests(con, t)
        if comando:
            ok, salida = _ramas.correr_tests(t["worktree"], comando)
            _tareas.actualizar(con, tarea_id, tests_ok=int(ok), tests_salida=salida)
            _tareas.evento(con, tarea_id, "tests", ("Tests en verde" if ok else "Tests en rojo") + f" ({comando})",
                           {"ok": ok, "salida": salida, "automatico": True})
            if ok or automatica:
                return
            pedido = ("(Weave) Los tests están en rojo. Arréglalos —el código o el test, lo que esté mal— y déjalos "
                      f"pasando. Comando: {comando}\n\nÚltimas líneas:\n{salida[-1500:]}")
        else:
            _tareas.actualizar(con, tarea_id, tests_ok=None)
            if automatica:
                _tareas.evento(con, tarea_id, "error", "La tarea sigue sin tests que Weave pueda correr.")
                return
            pedido = ("(Weave) No encuentro tests que pueda correr en esta rama, y son obligatorios. Escribe tests "
                      "automáticos para lo que hiciste (Python: unittest en una carpeta tests/), córrelos y déjalos "
                      "pasando. Termina diciendo el comando exacto.")
        with self.cerrojo:
            if tarea_id in self.parar_pedido:
                return
        _tareas.evento(con, tarea_id, "usuario", pedido, {"automatico": True})
        _tareas.actualizar(con, tarea_id, estado="trabajando")
        self._vuelta_con(con, tarea_id, pedido, automatica=True)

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
                resultado = dict(datos or {}, texto=texto)  # el resumen de la vuelta: da el mensaje del commit
                if resultado.get("session_id"):
                    _tareas.actualizar(con, tarea_id, sesion_id=resultado["session_id"])
            _tareas.evento(con, tarea_id, tipo, texto, datos)
        volcar()
        return resultado
