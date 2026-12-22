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
import queue
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from weave import ajustes as _ajustes
from weave import autorizacion as _autorizacion
from weave import catalogo as _catalogo
from weave import cortar as _cortar
from weave import chat as _chat
from weave import directo as _directo
from weave import cola as _cola
from weave import enrutado as _enrutado
from weave import exito as _exito
from weave import orquestador as _orquestador
from weave import precios as _precios
from weave import presupuesto as _presupuesto
from weave import proveedores as _proveedores
from weave import ramas as _ramas
from weave import registro as _registro
from weave import tareas as _tareas
from weave import vida as _vida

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


def modelo_manual(manual, sensible, datos_precios=None, con_herramientas=True, esfuerzo="medium", ruta_db=None):
    """(proveedor, modelo, esfuerzo) de una elección hecha a mano, validada: el proveedor tiene
    que ser de Hermes, el identificador no puede colarse como opción de la línea de comandos, un
    proyecto sensible solo sale a Anthropic y, si el catálogo dice que el modelo no admite
    herramientas, no sirve para una tarea que las necesita."""
    if not isinstance(manual, dict) or not manual.get("modelo"):
        raise ValueError("Falta el modelo.")
    proveedor, modelo = _enrutado.resolver(datos_precios or _precios.leer(), str(manual["modelo"]).strip(),
                                           str(manual.get("proveedor") or "").strip() or None)
    _proveedores.exigir(proveedor, sensible)
    esfuerzo = str(manual.get("esfuerzo") or esfuerzo).lower()
    if esfuerzo not in _enrutado.ESFUERZOS:
        raise ValueError(f"Esfuerzo no válido: {esfuerzo}. Valen: {', '.join(_enrutado.ESFUERZOS)}.")
    if con_herramientas:
        m = _catalogo.modelo(proveedor, modelo, ruta_db)
        if m is not None and m.get("herramientas") is False:
            raise ValueError(f"{modelo} no admite herramientas (según el catálogo): solo sirve para CHAT.")
    return proveedor, modelo, esfuerzo


def elegir_modelo(texto, sensible, enrutado=None, datos_precios=None, manual=None, ajustes=None, ruta_db=None):
    """El modelo de una tarea, por este orden: el que el usuario eligió a mano; el fijo de ajustes,
    si la selección automática está apagada; lo que diga la tabla de enrutado.md.
    `ajustes=None` es la selección automática de siempre."""
    enrutado = enrutado or _enrutado.leer()
    datos_precios = datos_precios or _precios.leer()
    clase, motivo = _enrutado.clasificar(enrutado, texto)
    if manual:
        proveedor, modelo, esfuerzo = modelo_manual(manual, sensible, datos_precios, ruta_db=ruta_db)
        return {"clase": clase, "motivo": motivo, "proveedor": proveedor, "modelo": modelo,
                "esfuerzo": esfuerzo, "origen": "manual"}
    fijo = (ajustes or {}).get("modelo_code") if ajustes and not ajustes.get("seleccion_automatica", True) else None
    if fijo and _proveedores.permitido(fijo["proveedor"], sensible):
        return {"clase": clase, "motivo": motivo, "proveedor": fijo["proveedor"], "modelo": fijo["modelo"],
                "esfuerzo": fijo["esfuerzo"], "origen": "ajustes"}
    proveedor, modelo, esfuerzo = _enrutado.elegir(enrutado, datos_precios, clase, 0, sensible)
    e = {"clase": clase, "motivo": motivo, "proveedor": proveedor, "modelo": modelo,
         "esfuerzo": esfuerzo, "origen": "weave"}
    if fijo:   # el fijo no vale para un proyecto sensible: decide la tabla, y se dice
        e["aviso"] = f"el modelo fijo de ajustes ({fijo['modelo']}) no vale para un proyecto sensible"
    return e


def nota_rama(rama, base, proyecto):
    """Reglas que se anteponen a la primera vuelta de cada tarea. Sin palabras
    clave del clasificador (ver enrutado.md) para no cambiar la clase de la tarea."""
    return (f"[Weave] Trabajas en la rama {rama} del proyecto {proyecto}, en una carpeta aparte. "
            f"Cuando el usuario dé el visto bueno, todo se fusionará en {base}.\n"
            "Reglas:\n"
            "- Deja en esta carpeta todo lo que produzcas: código, builds, ejecutables, datos. "
            "Weave lo guarda todo en la rama, también lo que esté en .gitignore.\n"
            f"- No hagas commit, push ni merge, y no cambies de rama: Weave guarda tu trabajo en {rama}.\n"
            "- Archivos: créalos y edítalos con las herramientas de archivos (write_file, patch), de uno en uno. "
            "No generes un archivo enorme de una sola vez: escribe una primera parte y amplíala por trozos.\n"
            "- En esta terminal Hermes no deja usar `python -c`, heredocs (<<EOF) ni borrados recursivos. Si "
            "necesitas un script, guárdalo como archivo y ejecútalo.\n"
            "- Tests obligatorios: cada cambio lleva sus tests automáticos y los dejas pasando. Ponlos donde el "
            "proyecto ya los tenga; si no hay, en una carpeta tests/ (Python: unittest). Weave los corre solo al "
            "terminar cada vuelta.\n"
            "- Al acabar, di qué hiciste y el comando exacto de los tests.\n\n"
            "Encargo del usuario:\n")


MAX_RELEVO = 12_000   # la conversación posterior al encargo; se recorta por lo más antiguo
MAX_ENCARGO = 30_000  # el encargo original va entero aparte (una especificación larga cabe)


def texto_relevo(con, t, mensaje):
    """Lo que necesita un modelo que toma una tarea a medias: qué pidió el usuario,
    qué contestó cada vuelta y qué hay en la rama. Sin palabras clave del
    clasificador en el texto fijo (el mensaje del usuario va al final y es el que clasifica)."""
    evs = _tareas.eventos(con, t["id"])
    partes, total, encargo = [], 0, None
    for e in evs[:-1] if evs and evs[-1]["tipo"] == "usuario" else evs:  # el último mensaje va aparte
        if e["tipo"] == "usuario" and encargo is None:
            # El encargo va entero y aparte: recortado a 2.000 caracteres, al modelo de la tarea 8
            # le llegó la especificación de su módulo cortada en la sección 2.
            encargo = e["texto"].strip()[:MAX_ENCARGO]
            continue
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
            f"Encargo original del usuario, entero:\n{encargo or '(no consta)'}\n\n"
            "Conversación desde entonces (mensajes del usuario y respuestas finales de cada vuelta):\n"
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
    cual = f"{e['modelo']} · {e['esfuerzo']}"
    if e["origen"] == "manual":
        return f"Elegido a mano: {cual}"
    if e["origen"] == "ajustes":
        return f"Modelo fijo de ajustes: {cual} (la selección automática está apagada)"
    if e["origen"] == "orquestador":
        return f"Orquestador: dirige {cual}; repartirá el encargo entre otros modelos"
    porque = ("ninguna palabra clave: clase por defecto" if e["motivo"] == "por defecto"
              else f"por «{e['motivo']}»")
    aviso = f"; {e['aviso']}" if e.get("aviso") else ""
    return f"Weave elige {cual} (clase {e['clase']}; {porque}{aviso})"


def nota_director_rama(rama, base, proyecto):
    """La nota de rama del director: las mismas barreras, sin las reglas de quien programa."""
    return (f"[Weave] Estás en la rama {rama} del proyecto {proyecto}, en una carpeta aparte; lo que se haga se "
            f"fusionará en {base} cuando el usuario dé el visto bueno. No hagas commit, push ni merge, y no cambies "
            "de rama.\n\n")


def comando(tarea, archivo_prompt, hermes=HERMES, imagen=None):
    base = list(hermes) if isinstance(hermes, (list, tuple)) else [hermes]
    cmd = [*base, "chat", "--query-file", str(archivo_prompt), "--provider", tarea["proveedor"],
           "-m", tarea["modelo"], "--reasoning", _enrutado.razonamiento(tarea["esfuerzo"]),
           "--format", "stream-json"]
    if tarea["sesion_id"]:
        cmd += ["--resume", tarea["sesion_id"]]
    elif _chat.es_chat(tarea):  # al crear la sesión: el gateway la congela y la mantiene al retomar
        cmd += _chat.BANDERAS
    else:
        cmd += _skill_de_cine(tarea)
    if imagen:  # p. ej. una captura del visor de webs
        cmd += ["--image", str(imagen)]
    return cmd


def _skill_de_cine(tarea):
    """Una película (tarea de un proyecto de películas) arranca su sesión con la skill cargada, una
    sola vez: cargarla además con /skill en el texto la mete dos veces y se paga dos veces."""
    try:
        from weave import cine as _cine   # aquí dentro: cine importa a entrevista, que importa este módulo
        from weave import modulos as _modulos
        if not _modulos.Modulos().integrado_instalado("cine"):   # Cine desinstalado: una tarea como las demás
            return []
        if _cine.es_cine(tarea["proyecto_ruta"]) and _cine.skill_lista():
            return ["-s", _cine.SKILL]
    except (KeyError, IndexError, TypeError, OSError):
        pass
    return []


def interpretar(linea):
    """Una línea de la salida de Hermes → (tipo, texto, datos) o None si no aporta."""
    linea = linea.rstrip("\r\n")
    if not linea.strip():
        return None
    if linea.startswith("Session: ") or linea.startswith("session_id: "):
        return ("sesion", linea.split(": ", 1)[1].strip(), None)
    if "Gateway disconnected" in linea and "turn outcome is unknown" in linea:
        # el cliente perdió al gateway: la vuelta puede seguir viva allí dentro (weave/vida.py)
        return ("desconexion", linea[:500], None)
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


# Orígenes del modelo de una tarea en los que Weave puede escalar solo: lo eligió la tabla, o ya
# viene de una escalada por tests. Si lo eligió el usuario (a mano, fijo de ajustes, /escalar),
# se queda con ese modelo.
ELECCIONES_DE_WEAVE = ("weave", "tests")

INTERVALO_PRESUPUESTO = 5   # s entre dos miradas al gasto de una vuelta en marcha

ESPERA_FIN = 90    # s que se espera a que una vuelta parada termine dentro de Hermes
ESPERA_HILO = 2    # s que se da a un hilo que ya dejó su resultado para que termine de cerrar
ESPERA_CORTE = 8   # s que se espera tras cortarla, antes de rechazar una orden nueva

AVISO_VIVA = ("La vuelta anterior seguía viva dentro de Hermes. La he parado para que no haya dos agentes "
              "escribiendo en la misma carpeta, pero aún no ha terminado: vuelve a intentarlo en unos segundos.")


class Ejecutor:
    def __init__(self, ruta_db=None, hermes=HERMES, autor=AUTOR, state_db=None):
        self.ruta_db = ruta_db
        self.hermes = hermes
        self.autor = autor
        # El state.db de Hermes dice si una vuelta sigue viva. Con un Hermes que no es el
        # instalado (los tests), no hay ninguno salvo que se indique.
        self.state_db = state_db or (None if hermes == HERMES else Path("sin-state-db"))
        self.procesos = {}
        self.hilos = {}
        self.parar_pedido = set()
        self.orquestando = set()   # tareas con el orquestador en marcha: sus tests son de varios modelos
        self.sin_presupuesto = set()   # tareas cuya vuelta se cortó por llegar al tope en dólares
        self.cerrojo = threading.Lock()

    def _con(self):
        return _tareas.conectar(self.ruta_db)

    def _viva(self, sesion_id):
        return _vida.vuelta_viva(sesion_id, self.state_db)

    def _cortar(self, sesion_id, motivo):
        """Para una sesión viva dentro de Hermes: la marca (el plugin le bloquea las herramientas)
        y además pide al gateway que corte la vuelta en el acto. Devuelve (cortada, detalle)."""
        _vida.marcar_parada(sesion_id, self.ruta_db, motivo)
        return _cortar.cortar(sesion_id, self.hermes, self.state_db)

    def _exigir_sesiones_libres(self, t):
        """Nunca dos agentes en la misma carpeta: si una sesión de la tarea sigue viva dentro
        de Hermes (el cliente se cortó, pero la vuelta no), se la corta. Si en unos segundos
        no ha terminado, se rechaza la orden."""
        vivas = [s for s in _tareas.sesiones(t) if self._viva(s) is True]
        for s in vivas:
            self._cortar(s, "habia otra orden")
        if not all(_vida.esperar_fin(s, ESPERA_CORTE, self.state_db, paso=0.5) for s in vivas):
            raise ValueError(AVISO_VIVA)

    # ----- API -----
    def ajustes(self):
        return _ajustes.leer(self.ruta_db)

    def nueva(self, proyecto_id, texto, manual=None, esperar=False, tipo=None, orquestar=None, presupuesto=None,
              en_cola=False):
        """`orquestar`: True/False lo fuerza; None, lo que digan los ajustes (y nunca si el modelo
        se eligió a mano: quien elige un modelo quiere ese modelo). Un chat no se orquesta.
        `presupuesto`: {usd?, vueltas?} de esta tarea; lo que no venga, de ajustes.
        `en_cola`: no arranca ya; la suelta el despachador cuando le toque (weave/cola.py)."""
        if en_cola and tipo == _chat.TIPO:
            raise ValueError("Un chat no se pone en cola: se contesta en el momento.")
        con = self._con()
        try:
            p = _tareas.proyecto(con, proyecto_id)
            if p is None:
                raise ValueError("No existe ese proyecto.")
            sensible = _autorizacion.marca(con, p["ruta"])   # con lo que el usuario autorizó a mano, si algo
            aj = self.ajustes()
            if tipo == _chat.TIPO:
                eleccion = _chat.eleccion(sensible, manual=manual, fijo=aj["modelo_chat"])
                orquestar = False
            else:
                tipo = None
                eleccion = elegir_modelo(texto, sensible, manual=manual, ajustes=aj, ruta_db=self.ruta_db)
                orquestar = (aj["orquestador"]["activo"] and not manual) if orquestar is None else bool(orquestar)
                if orquestar and not manual:   # dirige el director; con modelo a mano, dirige ese
                    eleccion = dict(eleccion, **_orquestador.director(sensible, aj["orquestador"]["director"]))
                if orquestar:
                    eleccion["origen"] = "orquestador"
            tid = _tareas.crear(con, proyecto_id, texto, eleccion, sensible, tipo=tipo,
                                modo=_orquestador.MODO if orquestar else None)
            topes = dict(aj["presupuesto"], **(presupuesto or {})) if tipo is None else (presupuesto or {})
            if any(v is not None for v in topes.values()):
                _presupuesto.fijar(con, tid, **{k: topes[k] for k in ("usd", "vueltas") if k in topes})
            _tareas.evento(con, tid, "usuario", texto)
            _tareas.evento(con, tid, "sistema", texto_eleccion(eleccion))
            if en_cola:
                _tareas.actualizar(con, tid, estado=_cola.ESTADO)
                _tareas.evento(con, tid, "sistema", "En cola: saldrá cuando le toque. Para lanzarla ya, [Y].")
        finally:
            con.close()
        if not en_cola:
            self._lanzar(tid, texto, esperar, orquestar=orquestar)
        return tid

    def lanzar_de_cola(self, tarea_id, esperar=False):
        """Saca una tarea de la cola y la pone a trabajar (el despachador, o el usuario con [L])."""
        con = self._con()
        try:
            t = _tareas.tarea(con, tarea_id)
            if t is None:
                raise ValueError("No existe esa tarea.")
            if t["estado"] != _cola.ESTADO:
                raise ValueError("La tarea no está en cola.")
            agotado = _presupuesto.estado(con, t)["texto"]
            if agotado:
                raise ValueError(agotado)
            if not _tareas.pasar(con, tarea_id, _cola.ESTADO, "preparando"):   # otro la sacó a la vez
                raise ValueError("La tarea no está en cola.")
            _tareas.evento(con, tarea_id, "sistema", "Sale de la cola.")
        finally:
            con.close()
        self._lanzar(tarea_id, t["texto"], esperar, orquestar=t["modo"] == _orquestador.MODO)
        return tarea_id

    def continuar(self, tarea_id, texto, esperar=False, imagen=None, orquestar=False):
        """Otra vuelta con el mensaje del usuario. `orquestar`: el mensaje va al director, que lo
        reparte de nuevo (si no, lo recibe el modelo que hizo la última vuelta)."""
        con = self._con()
        try:
            t = _tareas.tarea(con, tarea_id)
            if t is None:
                raise ValueError("No existe esa tarea.")
            if t["estado"] in _tareas.ABIERTAS:
                raise ValueError("La tarea sigue trabajando: espera a que termine o párala.")
            if t["estado"] in _tareas.CERRADAS:
                raise ValueError(f"La tarea ya está {t['estado']}.")
            if t["estado"] == _cola.ESTADO:
                raise ValueError("La tarea está en cola y aún no ha empezado: espera a que salga o lánzala ya con [Y].")
            if orquestar and _chat.es_chat(t):
                raise ValueError("Un chat de solo texto no se orquesta: no hay nada que repartir.")
            if self._ocupada(tarea_id):   # ya no está «trabajando», pero sus tests siguen corriendo en la carpeta
                raise ValueError("La tarea sigue corriendo los tests: espera a que terminen o párala.")
            agotado = _presupuesto.estado(con, t)["texto"]
            if agotado:   # paró y preguntó: no sigue hasta que el usuario suba el tope
                raise ValueError(agotado)
            self._exigir_sesiones_libres(t)
            # ya, no cuando arranque el hilo: si no, la interfaz la ve "lista" un instante
            if not _tareas.pasar(con, tarea_id, t["estado"], "trabajando"):   # llegó otra orden a la vez
                raise ValueError("La tarea acaba de recibir otra orden: espera a que termine o párala.")
            _vida.quitar_parada(t["sesion_id"], self.ruta_db)  # se retoma: vuelve a poder usar herramientas
            _tareas.evento(con, tarea_id, "usuario", texto, {"imagen": str(imagen)} if imagen else None)
        finally:
            con.close()
        self._lanzar(tarea_id, texto, esperar, imagen, orquestar=orquestar)

    def escalar(self, tarea_id, destino=None, esfuerzo=None, texto=None, esperar=False, proveedor=None):
        """Cambia el modelo de la tarea: el nuevo abre sesión con un relevo de lo hecho. Si viene
        `texto`, lo manda ya con el modelo nuevo. `destino` es un alias, un modelo de precios.yaml
        o, con `proveedor` (o escrito «proveedor:modelo»), cualquier modelo de un proveedor de Hermes.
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
            datos_precios = _precios.leer()
            ref = None
            if destino and proveedor:
                ref = (str(proveedor).strip(), str(destino).strip())
            elif destino:
                ref = _enrutado.referencia(destino, datos_precios)
                if ref is None:
                    raise ValueError(f"No conozco el modelo «{destino}». Prueba: opus, sonnet, haiku, fable, pro, flash, "
                                     "o proveedor:modelo (p. ej. openrouter:casa/modelo).")
            if ref:   # validado igual que una elección a mano (proveedor de Hermes, id seguro, sensible, herramientas)
                ref = modelo_manual({"proveedor": ref[0], "modelo": ref[1]}, _autorizacion.marca_de_tarea(con, t), datos_precios,
                                    con_herramientas=not _chat.es_chat(t), ruta_db=self.ruta_db)[:2]
            self._exigir_sesiones_libres(t)
            modelo, nuevo_esf = _enrutado.escalar(t["modelo"], t["esfuerzo"], _autorizacion.marca_de_tarea(con, t),
                                                  ref[1] if ref else None, esfuerzo, ref[0] if ref else None)
            proveedor = ref[0] if ref else _enrutado._proveedor(datos_precios, modelo)
            antes, despues = f"{t['modelo']} · {t['esfuerzo']}", f"{modelo} · {nuevo_esf}"
            # Hermes no deja retomar una sesión con otro -m/--reasoning (solo /model en el chat
            # interactivo). Se abre una sesión nueva con un relevo: además sale más barato que
            # hacer releer al modelo nuevo todo el historial.
            previas = _tareas.sesiones(t)
            _tareas.actualizar(con, tarea_id, modelo=modelo, proveedor=proveedor, esfuerzo=nuevo_esf,
                               eleccion="escalada", sesion_id=None, relevo=1,
                               sesiones_previas=json.dumps(previas))
            # un chat no tiene rama: el relevo es solo la conversación
            lleva = "tus mensajes y sus respuestas." if _chat.es_chat(t) else \
                "tus mensajes, las respuestas de cada vuelta y lo que hay en la rama."
            _tareas.evento(con, tarea_id, "sistema",
                           f"Escalada: {antes} → {despues}. El modelo nuevo empieza sesión con un relevo: {lleva}",
                           {"escalada": {"de": antes, "a": despues}})
        finally:
            con.close()
        if texto:
            self.continuar(tarea_id, texto, esperar=esperar)
        return antes, despues

    def parar(self, tarea_id):
        """Para la vuelta. Si Hermes aún no arrancó, la orden queda anotada y se aplica en
        cuanto el proceso exista (ver _vuelta_con).

        Matar el cliente no basta: la vuelta corre dentro del gateway y seguiría hasta el
        final. Por eso además se marca la sesión como parada (weave/vida.py): el plugin le
        bloquea las herramientas y la vuelta termina."""
        with self.cerrojo:
            proc = self.procesos.get(tarea_id)
            hilo = self.hilos.get(tarea_id)
            self.parar_pedido.add(tarea_id)
        cliente_vivo = bool(proc and proc.poll() is None)
        huerfana = False
        try:
            con = self._con()
            try:
                t = _tareas.tarea(con, tarea_id)
                con_vuelta = cliente_vivo or (hilo is not None and hilo.is_alive())
                for s in (_tareas.sesiones(t) if t is not None else []):
                    viva = self._viva(s) is True
                    if con_vuelta and s == t["sesion_id"]:
                        # la vuelta que Weave está siguiendo: se marca ya y, en cuanto muera el
                        # cliente, _vuelta_con la corta en el gateway (un solo corte, en su hilo)
                        _vida.marcar_parada(s, self.ruta_db, "usuario")
                    elif viva:  # una huérfana: nadie más la va a cortar
                        huerfana = True
                        self._cortar(s, "usuario")
            finally:
                con.close()
        except sqlite3.Error:
            pass  # la parada del cliente sigue adelante; _vuelta_con vuelve a marcar la sesión
        if cliente_vivo:
            proc.terminate()
            return True
        if not (hilo is not None and hilo.is_alive()):
            with self.cerrojo:  # no había vuelta de Weave que parar: la orden no queda pendiente
                self.parar_pedido.discard(tarea_id)
            return huerfana
        return True

    def trabajando(self, tarea_id):
        """True si la tarea tiene una vuelta viva: su hilo (aunque Hermes aún no arrancó) o su proceso."""
        with self.cerrojo:
            p = self.procesos.get(tarea_id)
            h = self.hilos.get(tarea_id)
        return (p is not None and p.poll() is None) or (h is not None and h.is_alive())

    # ----- interno -----
    def _ocupada(self, tarea_id):
        """Como `trabajando`, pero da un momento al hilo que ya acabó y solo está cerrando."""
        with self.cerrojo:
            h = self.hilos.get(tarea_id)
        if h is not None and h is not threading.current_thread():
            h.join(ESPERA_HILO)
        return self.trabajando(tarea_id)

    def _lanzar(self, tarea_id, texto, esperar, imagen=None, orquestar=False):
        h = threading.Thread(target=self._vuelta, args=(tarea_id, texto, imagen, orquestar), daemon=True,
                             name=f"weave-t{tarea_id}")
        with self.cerrojo:
            self.hilos[tarea_id] = h
        h.start()
        if esperar:
            h.join()

    def _vuelta(self, tarea_id, texto, imagen=None, orquestar=False):
        con = None
        try:
            con = self._con()
            if orquestar:
                self.orquestando.add(tarea_id)
                self._orquestar(con, tarea_id, texto, imagen=imagen)
            else:
                self._vuelta_con(con, tarea_id, texto, imagen=imagen)
        except Exception as e:  # cualquier fallo, también al conectar, queda visible en la tarea
            self._marcar_error(con, tarea_id, f"{type(e).__name__}: {e}")
        finally:
            with self.cerrojo:
                self.procesos.pop(tarea_id, None)
                self.hilos.pop(tarea_id, None)
                self.parar_pedido.discard(tarea_id)
                self.orquestando.discard(tarea_id)
                self.sin_presupuesto.discard(tarea_id)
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

    # ----- orquestador: un director reparte y otros modelos hacen los pasos -----
    def _cambiar_modelo(self, con, tarea_id, m, sesion_nueva=False):
        """Pone a trabajar a otro modelo en la tarea: sesión nueva con relevo, como al escalar.
        Si ya es el mismo (proveedor, modelo y esfuerzo), sigue su sesión y no se paga el relevo,
        salvo con `sesion_nueva`."""
        t = _tareas.tarea(con, tarea_id)
        if not sesion_nueva and (t["proveedor"], t["modelo"], t["esfuerzo"]) == (m["proveedor"], m["modelo"], m["esfuerzo"]):
            return False
        _tareas.actualizar(con, tarea_id, proveedor=m["proveedor"], modelo=m["modelo"], esfuerzo=m["esfuerzo"],
                           sesion_id=None, relevo=1, sesiones_previas=json.dumps(_tareas.sesiones(t)))
        return True

    def _orquestar(self, con, tarea_id, texto, imagen=None):
        """El encargo va al director; su plan se ejecuta paso a paso, cada paso con el modelo de su
        miembro del equipo, sin preguntar. Se detiene si un paso acaba en error o lo paran. Los
        tests se corren una vez, al final."""
        t = _tareas.tarea(con, tarea_id)
        aj = self.ajustes()["orquestador"]
        sensible = _autorizacion.marca_de_tarea(con, t)
        miembros = _orquestador.equipo(sensible, aj["equipo"])
        if t["vueltas"]:   # un mensaje posterior: vuelve a dirigir el director
            d = _orquestador.director(sensible, aj["director"])
            if self._cambiar_modelo(con, tarea_id, d):
                _tareas.evento(con, tarea_id, "sistema", f"Orquestador: dirige {d['modelo']} · {d['esfuerzo']}.",
                               {"orquestador": {"director": d}})
        estado, resultado = self._vuelta_con(
            con, tarea_id, _orquestador.nota_director(miembros, aj["max_pasos"]) + texto, imagen=imagen,
            con_tests=False, nota=nota_director_rama)
        if estado != "lista":
            return
        try:
            pasos = _orquestador.leer_plan((resultado or {}).get("texto"), miembros, aj["max_pasos"])
        except _orquestador.ErrorPlan as e:
            _tareas.evento(con, tarea_id, "sistema", f"Orquestador: el director no dejó un plan que seguir ({e}). "
                           "La tarea queda como una vuelta normal: lee su respuesta y dile cómo seguir.")
            pasos = []
        else:
            _tareas.evento(con, tarea_id, "sistema", _orquestador.texto_plan(pasos), {"orquestador": {"plan": pasos}})
        if not self._hacer_pasos(con, tarea_id, pasos):
            return
        if pasos:
            _tareas.evento(con, tarea_id, "sistema", f"Orquestador: los {len(pasos)} paso(s) están hechos.")
            if aj["revisor"] and not self._revisar(con, tarea_id, pasos, miembros, aj["director"], sensible):
                return
            self._tests_tras_vuelta(con, tarea_id, automatica=False)
        elif _tareas.tarea(con, tarea_id)["ultimo_commit"]:   # el director cambió algo por su cuenta
            self._tests_tras_vuelta(con, tarea_id, automatica=False)

    def _hacer_pasos(self, con, tarea_id, pasos, arreglo=False):
        """Lanza cada paso, en orden y sin preguntar, con el modelo de su miembro del equipo.
        `arreglo`: son las correcciones que pidió el revisor. False si lo pararon o un paso no acabó bien."""
        que = "corrección" if arreglo else "paso"
        for paso in pasos:
            with self.cerrojo:
                if tarea_id in self.parar_pedido:
                    return False
            # el primero abre sesión siempre, aunque le toque al mismo modelo que dirigió o revisó: esa
            # sesión empezó con «no cambies archivos» y sin las reglas de quien programa
            self._cambiar_modelo(con, tarea_id, paso, sesion_nueva=paso["n"] == 1)
            _tareas.evento(con, tarea_id, "sistema",
                           f"Orquestador: {que} {paso['n']}/{len(pasos)} → {paso['modelo']} · {paso['esfuerzo']}: {paso['titulo']}",
                           {"orquestador": {"arreglo" if arreglo else "paso": paso["n"], "de": len(pasos),
                                            "modelo": paso["modelo"], "proveedor": paso["proveedor"]}})
            pedido = _orquestador.texto_paso(paso, len(pasos), arreglo)
            _tareas.evento(con, tarea_id, "usuario", pedido,
                           {"automatico": True, "orquestador": f"arreglo-{paso['n']}" if arreglo else paso["n"]})
            _tareas.actualizar(con, tarea_id, estado="trabajando")
            estado, _ = self._vuelta_con(con, tarea_id, pedido, automatica=True, con_tests=False)
            if estado != "lista":
                _tareas.evento(con, tarea_id, "sistema",
                               f"Orquestador: {'la' if arreglo else 'el'} {que} {paso['n']} no terminó bien; "
                               f"quedan {len(pasos) - paso['n']} sin hacer. Escribe para seguir desde aquí.")
                return False
        return True

    def _revisar(self, con, tarea_id, pasos, miembros, fijado, sensible):
        """Tras el último paso, el modelo director mira si lo hecho cumple el encargo. Si falta algo
        reparte las correcciones (pocas, una sola ronda) y se hacen como los pasos del plan.
        False si la tarea se paró o falló por el camino: entonces no toca correr los tests."""
        with self.cerrojo:
            if tarea_id in self.parar_pedido:
                return False
        d = _orquestador.director(sensible, fijado)
        self._cambiar_modelo(con, tarea_id, d, sesion_nueva=True)   # sesión propia: no hereda la de quien programó
        _tareas.evento(con, tarea_id, "sistema", f"Orquestador: revisa {d['modelo']} · {d['esfuerzo']}.",
                       {"orquestador": {"revisor": d}})
        pedido = _orquestador.texto_revision(pasos, miembros)
        # en el registro va una línea, no el pedido entero: quien haga después una corrección recibe la
        # conversación en su relevo y no debe leer ahí «no cambies ningún archivo» como si fuera para él
        _tareas.evento(con, tarea_id, "usuario", _orquestador.AVISO_REVISION, {"automatico": True, "orquestador": "revision"})
        _tareas.actualizar(con, tarea_id, estado="trabajando")
        estado, resultado = self._vuelta_con(con, tarea_id, pedido, automatica=True, con_tests=False,
                                             nota=nota_director_rama)
        if estado != "lista":
            _tareas.evento(con, tarea_id, "sistema", "Orquestador: la revisión no terminó bien. Los pasos del plan sí "
                           "están hechos y guardados en la rama: [T] corre los tests.")
            return False
        try:
            cumple, motivo, arreglos = _orquestador.leer_revision((resultado or {}).get("texto"), miembros)
        except _orquestador.ErrorPlan as e:
            _tareas.evento(con, tarea_id, "sistema", f"Orquestador: el revisor no dejó un veredicto que seguir ({e}). "
                           "Lee su respuesta.")
            self._cambiar_modelo(con, tarea_id, d, sesion_nueva=True)
            return True
        _tareas.evento(con, tarea_id, "sistema", _orquestador.texto_veredicto(cumple, motivo, arreglos),
                       {"orquestador": {"revision": {"cumple": cumple, "motivo": motivo, "arreglos": arreglos}}})
        if not self._hacer_pasos(con, tarea_id, arreglos, arreglo=True):
            return False
        if arreglos:
            _tareas.evento(con, tarea_id, "sistema", f"Orquestador: las {len(arreglos)} corrección(es) están hechas.")
        else:   # lo siguiente que escriba el usuario no sigue en la sesión del revisor («no cambies ningún archivo»)
            self._cambiar_modelo(con, tarea_id, d, sesion_nueva=True)
        return True

    def _vuelta_con(self, con, tarea_id, texto, automatica=False, imagen=None, con_tests=True, nota=nota_rama,
                    escalada_de=None):
        """Una vuelta de Hermes con `texto`. Devuelve (estado final, resultado de Hermes).
        `nota`: la que se antepone al abrir sesión; `con_tests=False`: no corre los tests al acabar
        (el orquestador los corre una vez, tras el último paso); `escalada_de`: la sesión del
        intento que falló, si esta vuelta es una escalada por tests (se anota en el registro)."""
        t = _tareas.tarea(con, tarea_id)
        agotado = _presupuesto.estado(con, t)
        if agotado["agotado"]:   # también las vueltas automáticas: el tope es de la tarea entera
            _tareas.actualizar(con, tarea_id, estado="parada", error=agotado["texto"])
            _tareas.evento(con, tarea_id, "error", agotado["texto"], {"presupuesto": agotado})
            return "parada", None
        if not _proveedores.permitido(t["proveedor"], _autorizacion.marca_de_tarea(con, t)):
            # tarea de un proyecto sensible con un proveedor que el usuario autorizó y luego revocó
            texto_rev = (f"Proyecto sensible: {_proveedores.nombre(t['proveedor'])} ya no está autorizado para este "
                         "proyecto. Escala la tarea a un modelo de Claude (/escalar) o vuelve a autorizarlo en "
                         "[p] proyectos.")
            _tareas.actualizar(con, tarea_id, estado="parada", error=texto_rev)
            _tareas.evento(con, tarea_id, "error", texto_rev, {"autorizacion": {"proveedor": t["proveedor"]}})
            return "parada", None
        chat = t["tipo"] == _chat.TIPO; cwd = None
        if chat:  # sin rama ni carpeta de trabajo: la carpeta del chat, donde el plugin bloquea las herramientas
            cwd = str(_chat.preparar(self.ruta_db))
        elif not t["worktree"]:
            _tareas.actualizar(con, tarea_id, estado="preparando")
            ruta, rama, base = _ramas.crear(t["proyecto_ruta"], tarea_id)
            _tareas.actualizar(con, tarea_id, worktree=str(ruta), rama=rama, base=base)
            _tareas.evento(con, tarea_id, "sistema", f"Rama {rama} desde {base}, en {ruta}")
            t = _tareas.tarea(con, tarea_id)
        if not chat:
            cwd = t["worktree"]
        primera = not (t["vueltas"] or 0)
        # Sin sesión que retomar (la vuelta anterior murió antes de abrirla), el modelo no sabe nada:
        # va con el relevo, que lleva el encargo. Si no, recibía solo «continúa».
        relevo = (bool(t["relevo"]) or not t["sesion_id"]) and not primera
        prompt = texto
        if chat:
            if relevo:
                prompt = _chat.NOTA + _chat.texto_relevo(_tareas.eventos(con, tarea_id), texto)
            elif primera:
                prompt = _chat.NOTA + texto
        elif relevo:
            prompt = nota(t["rama"], t["base"], t["proyecto"]) + texto_relevo(con, t, texto)
        elif primera:
            prompt = nota(t["rama"], t["base"], t["proyecto"]) + texto
        _tareas.actualizar(con, tarea_id, estado="trabajando", error=None, relevo=0,
                           vueltas=(t["vueltas"] or 0) + 1)

        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as f:
            f.write(prompt)
            archivo = f.name
        entorno = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        directo = chat and _directo.toca(t, self.ajustes(), imagen)
        if directo:   # chat de texto sin Hermes: mismo protocolo de salida, otro proceso
            marca = _autorizacion.marca_de_tarea(con, t)
            orden = _directo.comando(t, archivo, self.ruta_db, marca)
            for p in sorted(_proveedores.autorizados(marca)):
                orden += ["--autorizado", p]
            cwd = str(Path(__file__).resolve().parent.parent)   # `python -m weave.directo`, desde la instalación
        else:
            orden = comando(t, archivo, self.hermes, imagen)
        try:
            proc = subprocess.Popen(orden, cwd=cwd, stdout=subprocess.PIPE,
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
        desconectada = bool(resultado and resultado.get("desconexion"))
        if parada or desconectada:  # el cliente ya no está, pero la vuelta puede seguir en el gateway
            self._cortar_en_hermes(con, tarea_id, "usuario" if parada else "desconexion")
        h, fallo_guardar = (None, None) if chat else self._guardar_rama(con, t, (resultado or {}).get("texto"))
        if escalada_de:
            nueva = _tareas.tarea(con, tarea_id)["sesion_id"]
            if nueva:
                self._sin_perder(lambda: _registro.anotar_escalada(con, nueva, escalada_de))
        with self.cerrojo:
            sin_dinero = tarea_id in self.sin_presupuesto
        if sin_dinero:
            estado, error = "parada", _presupuesto.estado(con, _tareas.tarea(con, tarea_id))["texto"] or \
                "Presupuesto agotado: la vuelta se cortó al llegar al tope en dólares."
        elif parada:
            estado, error = "parada", "Parada por el usuario."
        elif desconectada:
            estado, error = "parada", ("Se perdió la conexión con Hermes a media vuelta y Weave la paró. Lo que "
                                       "llevaba hecho está en la carpeta de la tarea: escribe para que siga, o "
                                       "pulsa [G] para guardarlo y probarlo tal cual.")
        elif codigo != 0 or (resultado and resultado.get("exit_code")):
            quien = "El motor directo" if directo else "Hermes"
            estado, error = "error", f"{quien} terminó con código {codigo or resultado.get('exit_code')}."
        else:
            estado, error = "lista", None
        if fallo_guardar:  # el trabajo sigue en la carpeta: que no parezca que hay que repetir la vuelta
            estado = "error" if estado == "lista" else estado
            error = f"{error} {fallo_guardar}" if error else fallo_guardar
        _tareas.actualizar(con, tarea_id, estado=estado, error=error, ultimo_commit=h or t["ultimo_commit"])
        if error:
            _tareas.evento(con, tarea_id, "error", error)
        elif estado == "lista" and not chat and con_tests:
            # una vuelta automática con tests es el arreglo que pidió Weave: si no basta, se escala
            self._tests_tras_vuelta(con, tarea_id, automatica, escalable=automatica)
            estado = _tareas.tarea(con, tarea_id)["estado"]
        return estado, resultado

    def _cortar_en_hermes(self, con, tarea_id, motivo):
        """La vuelta dejó de verse desde Weave (parada o desconexión) pero puede seguir dentro
        del gateway: se marca la sesión para que el plugin le bloquee las herramientas, y se
        espera un poco a que termine antes de guardar la carpeta."""
        try:
            sid = _tareas.tarea(con, tarea_id)["sesion_id"]
            if not sid or _directo.es_sesion(sid):   # una sesión del motor directo no vive dentro de Hermes
                return
            _vida.marcar_parada(sid, self.ruta_db, motivo)
            if self._viva(sid) is not True:
                return
            cortada, detalle = self._cortar(sid, motivo)
            _tareas.evento(con, tarea_id, "sistema",
                           "La vuelta seguía viva dentro de Hermes: la corté en el acto." if cortada else
                           f"La vuelta seguía viva dentro de Hermes y no pude cortarla en el acto ({detalle}). Le "
                           "bloqueé las herramientas y espero a que termine antes de guardar.")
            if _vida.esperar_fin(sid, ESPERA_FIN, self.state_db):
                _tareas.evento(con, tarea_id, "sistema", "La vuelta terminó dentro de Hermes.")
            else:
                _tareas.evento(con, tarea_id, "sistema", f"Tras {ESPERA_FIN} s la vuelta sigue viva dentro de "
                               "Hermes (estará a media respuesta). Ya no puede usar herramientas, y Weave no "
                               "dejará continuar la tarea hasta que termine.")
        except sqlite3.Error as e:
            print(f"weave: no se pudo cortar la sesión de la tarea {tarea_id} en Hermes: {e}", file=sys.stderr)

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
        ocupada = False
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
            with self.cerrojo:   # mientras guarda y corre los tests, la carpeta está ocupada
                h = self.hilos.get(tarea_id)
                if h is not None and h.is_alive():
                    raise ValueError("La tarea sigue trabajando: espera a que termine o párala.")
                self.hilos[tarea_id] = threading.current_thread()
                ocupada = True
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
            if ocupada:
                with self.cerrojo:
                    self.hilos.pop(tarea_id, None)
                    self.parar_pedido.discard(tarea_id)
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

    def _tests_tras_vuelta(self, con, tarea_id, automatica, escalable=False):
        """Tests obligatorios: se corren solos al acabar cada vuelta. Si no hay o están en
        rojo, se le pide al agente que lo arregle, una sola vez por mensaje del usuario. Si tras
        ese arreglo siguen en rojo y la vuelta es `escalable`, Weave sube el esfuerzo o cambia de
        modelo (`_escalar_por_tests`)."""
        t = _tareas.tarea(con, tarea_id)
        comando = self.comando_tests(con, t)
        if comando:
            ok, salida = _ramas.correr_tests(t["worktree"], comando)
            _tareas.actualizar(con, tarea_id, tests_ok=int(ok), tests_salida=salida)
            _tareas.evento(con, tarea_id, "tests", ("Tests en verde" if ok else "Tests en rojo") + f" ({comando})",
                           {"ok": ok, "salida": salida, "automatico": True})
            self._anotar_tests(con, t, ok)
            if ok:
                return
            if automatica:
                if escalable:
                    self._escalar_por_tests(con, tarea_id, comando, salida)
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

    def _anotar_tests(self, con, t, ok):
        """El resultado de los tests, en el intento del modelo (weave/exito.py) y en las llamadas
        de su sesión que aún no tenían uno (`runs.tests_ok`). El orquestador no cuenta: sus tests
        se corren una vez y son de varios modelos."""
        if t["id"] in self.orquestando:
            return
        self._sin_perder(lambda: _exito.anotar(con, t, ok))
        if t["sesion_id"]:
            self._sin_perder(lambda: _registro.anotar_tests(con, t["sesion_id"], ok))

    def _escalar_por_tests(self, con, tarea_id, comando, salida):
        """Los tests siguen en rojo después del arreglo que pidió Weave: sube el esfuerzo o pasa
        al modelo siguiente (regla de dos ejes), y ese intento nuevo recibe el mismo encargo, lo
        hecho y el registro del fallo. Solo en tareas cuyo modelo eligió Weave, y como mucho
        `escalada.max` veces por mensaje del usuario. Devuelve si escaló."""
        t = _tareas.tarea(con, tarea_id)
        aj = self.ajustes()["escalada"]
        if not aj["activa"] or t["eleccion"] not in ELECCIONES_DE_WEAVE or tarea_id in self.orquestando:
            return False
        evs = _tareas.eventos(con, tarea_id)
        del_usuario = max((e["id"] for e in evs if e["tipo"] == "usuario" and not (e["datos"] or {}).get("automatico")),
                          default=0)
        hechas = sum(1 for e in evs if e["id"] > del_usuario
                     and ((e["datos"] or {}).get("escalada") or {}).get("automatica"))
        if hechas >= aj["max"]:
            _tareas.evento(con, tarea_id, "sistema", f"Escalada automática: ya van {hechas} con este mensaje (el tope "
                           "de ajustes) y los tests siguen en rojo. Decide tú cómo seguir: escribe, o escala a mano.")
            return False
        inicio = max((e["id"] for e in evs if (e["datos"] or {}).get("escalada")), default=0)
        eje, motivo = _enrutado.eje_de_escalada([e for e in evs if e["id"] > inicio], comando)
        destino = _enrutado.escalada_por_tests(t["modelo"], t["esfuerzo"], eje, _autorizacion.marca_de_tarea(con, t))
        if destino is None:
            _tareas.evento(con, tarea_id, "sistema", f"Escalada automática: {t['modelo']} · {t['esfuerzo']} ya es lo "
                           "más alto de la escalera y los tests siguen en rojo. Decide tú cómo seguir.")
            return False
        with self.cerrojo:
            if tarea_id in self.parar_pedido:
                return False
        modelo, esfuerzo, eje = destino
        proveedor = t["proveedor"] if modelo == t["modelo"] else _enrutado._proveedor(_precios.leer(), modelo)
        _proveedores.exigir(proveedor, _autorizacion.marca_de_tarea(con, t))
        fallido = _exito.actual(con, t)
        antes, despues = f"{t['modelo']} · {t['esfuerzo']}", f"{modelo} · {esfuerzo}"
        _tareas.actualizar(con, tarea_id, modelo=modelo, proveedor=proveedor, esfuerzo=esfuerzo, eleccion="tests",
                           sesion_id=None, relevo=1, sesiones_previas=json.dumps(_tareas.sesiones(t)))
        _exito.abrir(con, _tareas.tarea(con, tarea_id), escalada_de=fallido, eje=eje)
        que = "sube el esfuerzo" if eje == _enrutado.EJE_ESFUERZO else "cambia de modelo"
        _tareas.evento(con, tarea_id, "sistema",
                       f"Escalada automática {hechas + 1}/{aj['max']}: los tests siguen en rojo y el modelo {motivo}. "
                       f"Weave {que}: {antes} → {despues}. Recibe el encargo, lo hecho y el registro del fallo.",
                       {"escalada": {"de": antes, "a": despues, "automatica": True, "eje": eje, "motivo": motivo}})
        pedido = ("(Weave) Los tests de esta tarea siguen en rojo después de un intento de arreglarlos. Arriba tienes "
                  "el encargo y lo que ya hay en la rama: sigue ese mismo plan, sin empezar de cero. Mira el código, "
                  "corre los tests y déjalos pasando —el código o el test, lo que esté mal—. "
                  f"Comando: {comando}\n\nRegistro del fallo (últimas líneas):\n{salida[-1500:]}")
        _tareas.evento(con, tarea_id, "usuario", pedido, {"automatico": True})
        _tareas.actualizar(con, tarea_id, estado="trabajando")
        self._vuelta_con(con, tarea_id, pedido, automatica=True, escalada_de=t["sesion_id"])
        return True

    @staticmethod
    def _sin_perder(escribir, intentos=40):
        """Una escritura en la base que no puede tumbar la lectura de la vuelta: reintenta si
        está ocupada y, si no hay manera, la deja pasar (se pierde un evento, no la vuelta)."""
        for i in range(intentos):
            try:
                return escribir()
            except sqlite3.OperationalError as e:
                if "locked" not in str(e) and "busy" not in str(e):
                    raise
                time.sleep(min(0.1 * (i + 1), 1.0))
        print("weave: la base siguió ocupada; se pierde un evento de la vuelta", file=sys.stderr)
        return None

    def _leer(self, con, tarea_id, proc):
        """Lee la salida de Hermes hasta que termina; devuelve los datos del evento final
        (con `desconexion: True` si el cliente perdió al gateway).

        Un hilo aparte vacía la tubería a una cola y no hace nada más. Si la base tarda, el
        cliente de Hermes no se queda bloqueado escribiendo: bloqueado no contesta a su
        gateway, que corta la conexión a los 20 s y deja la vuelta huérfana."""
        cola = queue.Queue()

        def vaciar():
            try:
                for linea in proc.stdout:
                    cola.put(linea)
            except (OSError, ValueError):
                pass
            finally:
                cola.put(None)

        threading.Thread(target=vaciar, daemon=True, name=f"weave-t{tarea_id}-salida").start()
        buffer, desde, resultado, desconexion = [], time.monotonic(), None, False
        mirado = time.monotonic()

        def vigilar_presupuesto():
            """Con tope en dólares: si la vuelta en marcha ya lo pasó, se para como con [parar]."""
            nonlocal mirado
            if time.monotonic() - mirado < INTERVALO_PRESUPUESTO:
                return
            mirado = time.monotonic()
            with self.cerrojo:
                if tarea_id in self.parar_pedido:
                    return
            t = self._sin_perder(lambda: _tareas.tarea(con, tarea_id))
            if t is None or t["tope_usd"] is None:
                return
            est = self._sin_perder(lambda: _presupuesto.estado(con, t))
            if est and est["agotado"] == "usd":
                with self.cerrojo:
                    self.sin_presupuesto.add(tarea_id)
                self.parar(tarea_id)

        def anotar(tipo, texto, datos=None):
            self._sin_perder(lambda: _tareas.evento(con, tarea_id, tipo, texto, datos))

        def volcar():
            nonlocal buffer
            if buffer:
                anotar("texto", "".join(buffer))
                buffer = []

        while True:
            vigilar_presupuesto()
            try:
                linea = cola.get(timeout=JUNTAR_TEXTO_S)
            except queue.Empty:
                volcar()  # sin novedades: lo que haya de texto, a la base
                continue
            if linea is None:
                break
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
                actual = self._sin_perder(lambda: _tareas.tarea(con, tarea_id))
                if actual is not None and not actual["sesion_id"]:
                    self._sin_perder(lambda: _tareas.actualizar(con, tarea_id, sesion_id=texto))
                continue
            if tipo == "desconexion":
                desconexion, tipo = True, "sistema"
            if tipo == "fin":
                resultado = dict(datos or {}, texto=texto)  # el resumen de la vuelta: da el mensaje del commit
                if resultado.get("session_id"):
                    sid = resultado["session_id"]
                    self._sin_perder(lambda: _tareas.actualizar(con, tarea_id, sesion_id=sid))
            anotar(tipo, texto, datos)
        volcar()
        if desconexion:
            resultado = dict(resultado or {}, desconexion=True)
        return resultado
