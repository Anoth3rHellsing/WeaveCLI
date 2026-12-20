"""Entrevista antes de construir un módulo.

Un modelo barato (DeepSeek Flash; Claude Haiku si el proyecto de módulos es
sensible) lee la petición y devuelve un formulario: preguntas de opción, de
varias opciones o de texto. Con las respuestas decide si pregunta otra ronda o
si ya tiene una especificación completa. El usuario la revisa y la aprueba, y
entonces arranca la tarea con el modelo que elija Weave. Si a ese modelo le
falta algo clave, pregunta en el CHAT antes de programar.

Corre con `hermes chat -t todo --ignore-rules`: sin terminal, archivos ni web.
El gasto lo registra el plugin como el de cualquier llamada (proyecto: el de
módulos).
"""

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from weave import ejecutor as _ejecutor
from weave import enrutado as _enrutado
from weave import modulos as _modulos
from weave import precios as _precios
from weave import proveedores as _proveedores

MARCA = "[entrevista de Weave]"
MAX_RONDAS = 5
MAX_PREGUNTAS = 10
TIPOS = ("opcion", "multiple", "texto")
BARATO = ("deepseek-flash", "none")
BARATO_SENSIBLE = ("claude-haiku-5-5", "none")


class ErrorEntrevista(ValueError):
    pass


def prompt(idea, historial, ronda):
    ultima = ronda >= MAX_RONDAS
    qa = "\n".join(f"- P: {h.get('pregunta', '')}\n  R: {h.get('respuesta', '') or '(sin respuesta)'}"
                   for h in historial) or "(ninguna todavía)"
    return (
        f"{MARCA}\n"
        "Eres el entrevistador de Weave. El usuario quiere un módulo nuevo: una pestaña dentro de Weave "
        "(HTML, CSS y JS en un iframe aislado). La pestaña puede leer datos de Weave (tareas y sus eventos, gasto "
        "estimado por día, modelo y proyecto, saldo, informe sombra, proyectos y modelos), guardar sus propios datos "
        "y, si hace falta, tener un "
        "backend en Python con la librería estándar que el usuario aprueba aparte. No puede lanzar tareas ni gastar. "
        "Nada se carga de internet (ni CDN ni fuentes externas): todo va dentro del módulo, así que no ofrezcas "
        "opciones que lo necesiten.\n\n"
        "Tu trabajo: conseguir una especificación lo más detallada posible antes de que otro agente la programe. "
        "Pregunta todo lo que haga falta, aunque sean muchas preguntas: qué muestra, de dónde salen los datos, cómo "
        "se ve, qué se puede hacer en ella, casos raros, si necesita backend y para qué, cada cuánto se actualiza, "
        "cómo se sabe que está bien. No repitas lo que ya está contestado.\n\n"
        "Responde SOLO con un objeto JSON, sin texto alrededor ni bloques de código, con una de estas formas:\n"
        '1) Si faltan cosas: {"completo": false, "preguntas": [{"id": "p1", "texto": "…", '
        '"tipo": "opcion" | "multiple" | "texto", "opciones": ["…", "…"]}]}\n'
        "   Entre 3 y 8 preguntas por ronda. opcion: elige una; multiple: varias; texto: respuesta libre. Para "
        "opcion y multiple da de 2 a 6 opciones concretas; el usuario siempre puede escribir otra.\n"
        '2) Si ya basta: {"completo": true, "id": "nombre-corto-con-guiones", "nombre": "Nombre visible", '
        '"icono": "un carácter", "backend": true | false, "especificacion": "…"}\n'
        "   La especificación, en Markdown: objetivo, qué muestra, datos y de dónde salen, diseño, interacciones, "
        "backend (si lo hay y qué hace), casos límite y criterios de aceptación que se puedan probar con tests.\n\n"
        f"Ronda {ronda} de {MAX_RONDAS}." + (" Es la última: responde con la forma 2." if ultima else "") + "\n\n"
        f"Petición del usuario:\n{idea.strip()}\n\n"
        f"Preguntas y respuestas hasta ahora:\n{qa}\n"
    )


def extraer_json(texto):
    """El primer objeto JSON del texto (quita ``` y texto alrededor)."""
    t = (texto or "").strip()   # las ``` de fuera quedan fuera de las llaves; las de dentro son de la especificación
    ini, fin = t.find("{"), t.rfind("}")
    if ini < 0 or fin <= ini:
        raise ErrorEntrevista("La respuesta no trae JSON.")
    try:
        return json.loads(t[ini:fin + 1])
    except json.JSONDecodeError as e:
        raise ErrorEntrevista(f"JSON no válido: {e}")


def slug(texto):
    s = re.sub(r"[^a-z0-9]+", "-", (texto or "").lower()
               .translate(str.maketrans("áéíóúüñ", "aeiouun"))).strip("-")[:40].strip("-")
    return s or "modulo"


def normalizar(d):
    if not isinstance(d, dict):
        raise ErrorEntrevista("La respuesta no es un objeto JSON.")
    if d.get("completo") is True:
        espec = str(d.get("especificacion") or "").strip()
        if not espec:
            raise ErrorEntrevista("Dice que está completo pero no trae la especificación.")
        nombre = str(d.get("nombre") or d.get("id") or "Módulo").strip()[:40]
        icono = str(d.get("icono") or "◇").strip()[:2] or "◇"
        return {"completo": True, "id": slug(d.get("id") or nombre), "nombre": nombre, "icono": icono,
                "backend": d.get("backend") is True, "especificacion": espec}
    preguntas = []
    for i, p in enumerate(d.get("preguntas") or []):
        if not isinstance(p, dict) or not str(p.get("texto") or "").strip():
            continue
        tipo = p.get("tipo") if p.get("tipo") in TIPOS else "texto"
        opciones = [str(o).strip()[:120] for o in (p.get("opciones") or []) if str(o).strip()][:8]
        if tipo != "texto" and len(opciones) < 2:
            tipo, opciones = "texto", []
        preguntas.append({"id": str(p.get("id") or f"p{i + 1}")[:20], "texto": str(p["texto"]).strip()[:500],
                          "tipo": tipo, "opciones": opciones if tipo != "texto" else []})
    if not preguntas:
        raise ErrorEntrevista("No trae preguntas ni especificación.")
    return {"completo": False, "preguntas": preguntas[:MAX_PREGUNTAS]}


def modelo_para(sensible):
    modelo, esfuerzo = BARATO
    proveedor = _enrutado._proveedor(_precios.leer(), modelo)
    if sensible and proveedor not in _proveedores.autorizados(sensible):   # sin autorización a mano, el de Claude
        modelo, esfuerzo = BARATO_SENSIBLE
        proveedor = _enrutado._proveedor(_precios.leer(), modelo)
    if not _proveedores.permitido(proveedor, sensible):
        raise ErrorEntrevista(f"Proyecto sensible: la entrevista solo puede ir a {_proveedores.nombres_sensibles()}.")
    return proveedor, modelo, esfuerzo


def consultar(texto, sensible, cwd, hermes=_ejecutor.HERMES, timeout=240):
    """Una llamada sin herramientas peligrosas. Devuelve el texto final del modelo."""
    proveedor, modelo, esfuerzo = modelo_para(sensible)
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as f:
        f.write(texto)
        archivo = f.name
    base = list(hermes) if isinstance(hermes, (list, tuple)) else [hermes]
    cmd = [*base, "chat", "--query-file", archivo, "--provider", proveedor, "-m", modelo,
           "--reasoning", _enrutado.razonamiento(esfuerzo),
           "--format", "stream-json", "--ignore-rules", "-t", "todo", "--max-turns", "2"]
    entorno = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    try:
        r = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, env=entorno, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise ErrorEntrevista("El modelo de la entrevista tardó demasiado.")
    finally:
        try:
            os.unlink(archivo)
        except OSError:
            pass
    final, trozos, error = None, [], None
    for linea in (r.stdout or "").splitlines():
        ev = _ejecutor.interpretar(linea)
        if not ev:
            continue
        if ev[0] == "texto":
            trozos.append(ev[1])
        elif ev[0] == "fin":
            final = ev[1]
            try:
                error = json.loads(linea).get("error")
            except ValueError:
                pass
    if r.returncode != 0 and not (final or trozos):
        raise ErrorEntrevista(f"Hermes falló ({error or r.returncode}).")
    return final or "".join(trozos)


def ronda(idea, historial, numero, sensible, cwd, hermes=_ejecutor.HERMES):
    """Una ronda: preguntas nuevas o la especificación. Reintenta una vez si el JSON sale mal."""
    if not str(idea or "").strip():
        raise ErrorEntrevista("Cuenta qué módulo quieres.")
    numero = max(1, min(int(numero or 1), MAX_RONDAS))
    texto = prompt(idea, historial or [], numero)
    respuesta = consultar(texto, sensible, cwd, hermes)
    try:
        return normalizar(extraer_json(respuesta))
    except ErrorEntrevista as e:
        otra = consultar(texto + f"\nTu respuesta anterior no valía ({e}). Responde SOLO con el objeto JSON.",
                         sensible, cwd, hermes)
        return normalizar(extraer_json(otra))


def texto_tarea(idea, espec, historial):
    """El encargo para el agente que construye el módulo."""
    mid = slug(espec.get("id"))
    qa = "\n".join(f"- P: {h.get('pregunta', '')}\n  R: {h.get('respuesta', '') or '(sin respuesta)'}"
                   for h in historial or []) or "(sin entrevista)"
    archivos = [f"{mid}/modulo.json", f"{mid}/index.html", f"{mid}/tests/{_modulos.id_test(mid)}"]
    if espec.get("backend"):
        archivos.insert(2, f"{mid}/backend.py")
    return (
        f"Módulo nuevo para Weave: «{espec.get('nombre') or mid}», en la carpeta {mid}/ "
        f"(icono {espec.get('icono') or '◇'}, backend: {'sí' if espec.get('backend') else 'no'}).\n\n"
        "Lee primero README.md de este proyecto: es el contrato de los módulos (archivos, la API window.weave, "
        "el backend, el estilo y los tests).\n\n"
        f"Lo que pidió el usuario:\n{idea.strip()}\n\n"
        f"Especificación acordada con el usuario:\n{espec.get('especificacion', '').strip()}\n\n"
        f"Preguntas y respuestas de la entrevista:\n{qa}\n\n"
        "Antes de programar: si te falta un dato clave que cambia lo que vas a construir, no lo inventes. Escribe "
        "tus preguntas, numeradas y concretas, y termina el turno sin programar: el usuario te contestará. "
        "Si tienes lo necesario, prográmalo entero: " + ", ".join(archivos) + ". "
        f"Tests: {_modulos.COMANDO_TESTS}"
    )
