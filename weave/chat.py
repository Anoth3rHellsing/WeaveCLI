"""Chat de solo texto: conversar con un modelo barato, sin herramientas, ramas ni tests.

Un chat es una tarea de tipo `chat`. Corre Hermes en una carpeta propia (`data/weave-chat`,
marcada con `.weave-chat`) y al crear la sesión con `-t todo --ignore-rules` (`BANDERAS`): sin
terminal, archivos ni web, y sin AGENTS.md ni reglas. El prefijo baja de unos 12.000 tokens a unos
1.000 por mensaje (medido en las entrevistas de módulos, que usan las mismas banderas). El gateway
congela esas banderas al crear la sesión y las mantiene al retomarla. Por si acaso, el plugin
bloquea además en esa carpeta cualquier herramienta (ver barrera.py).

Modelo por defecto: el más barato de la escalera. Un proyecto sensible nunca va a DeepSeek.
"""

import subprocess
from pathlib import Path

from weave import enrutado as _enrutado
from weave import precios as _precios
from weave import proveedores as _proveedores
from weave import registro as _registro

TIPO = "chat"
MARCA = ".weave-chat"
NOMBRE_CARPETA = "weave-chat"
CLASE = "chat"
MODELO = "deepseek-flash"
ESFUERZO = "none"
MODELO_SENSIBLE = "claude-haiku-5-5"
ESFUERZO_SENSIBLE = "low"
# Solo la herramienta de lista de pendientes (inofensiva) y sin reglas del proyecto: no hay toolset vacío.
BANDERAS = ["-t", "todo", "--ignore-rules"]

# Sin palabras clave del clasificador (enrutado.md): el texto del usuario va al final.
NOTA = ("[Weave] Esto es un chat de solo texto: no tienes herramientas ni carpeta de trabajo. "
        "Responde con lo que sabes, claro y breve. Si hace falta mirar archivos o escribir código, "
        "dilo: el usuario lo pedirá en la pestaña CODE.\n\n"
        "Mensaje del usuario:\n")


def carpeta(ruta_db=None):
    """La carpeta del chat, junto a la base de datos."""
    return Path(ruta_db or _registro.RUTA_DB).resolve().parent / NOMBRE_CARPETA


def preparar(ruta_db=None):
    """Crea la carpeta con su marca (idempotente) y la devuelve."""
    c = carpeta(ruta_db)
    c.mkdir(parents=True, exist_ok=True)
    marca = c / MARCA
    if not marca.exists():
        marca.write_text("Chat de solo texto de Weave: el plugin bloquea aquí todas las herramientas.\n",
                         encoding="utf-8")
    # Un repo propio y vacío. La carpeta vive en data/, dentro del repo de Weave: sin esto, el `git status`
    # que Hermes lanza al abrir cada sesión corre sobre el repo de Weave y, si lo corta a medias, deja un
    # index.lock huérfano que impide guardar, fusionar y actualizar (pasó el 26-11-2026).
    if not (c / ".git").exists():
        try:
            subprocess.run(["git", "init", "-q", str(c)], capture_output=True, timeout=30, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            pass
    return c


def es_chat(tarea):
    """True si la tarea (fila o dict) es un chat de solo texto."""
    try:
        return tarea["tipo"] == TIPO
    except (KeyError, IndexError):
        return False


def es_carpeta_de_chat(ruta):
    """True si la carpeta lleva la marca del chat."""
    try:
        return bool(ruta) and (Path(ruta) / MARCA).is_file()
    except OSError:
        return False


def eleccion(sensible, manual=None, datos_precios=None, fijo=None):
    """Lo que se usa para un chat, por este orden: la elección manual (validada), el modelo fijo
    del chat en ajustes (`fijo`, si vale para el proyecto) y el barato de siempre."""
    datos_precios = datos_precios or _precios.leer()
    base = {"clase": CLASE, "motivo": "chat de solo texto"}
    if manual:
        from weave import ejecutor as _ejecutor   # aquí dentro: el ejecutor importa este módulo
        proveedor, modelo, esfuerzo = _ejecutor.modelo_manual(manual, sensible, datos_precios,
                                                              con_herramientas=False, esfuerzo=ESFUERZO)
        return dict(base, proveedor=proveedor, modelo=modelo, esfuerzo=esfuerzo, origen="manual")
    if fijo and _proveedores.permitido(fijo["proveedor"], sensible):
        return dict(base, proveedor=fijo["proveedor"], modelo=fijo["modelo"], esfuerzo=fijo["esfuerzo"], origen="ajustes")
    modelo, esfuerzo = MODELO, ESFUERZO   # sensible: el de Claude, salvo que el barato sea de un proveedor autorizado a mano
    if sensible and _enrutado._proveedor(datos_precios, modelo) not in _proveedores.autorizados(sensible):
        modelo, esfuerzo = MODELO_SENSIBLE, ESFUERZO_SENSIBLE
    return dict(base, proveedor=_enrutado._proveedor(datos_precios, modelo), modelo=modelo, esfuerzo=esfuerzo,
                origen="weave")


def texto_relevo(eventos, mensaje):
    """Lo que necesita el modelo que toma un chat tras escalar: la conversación hasta ahora."""
    partes = []
    for e in eventos:
        txt = (e["texto"] or "").strip()
        if e["tipo"] == "usuario" and txt:
            partes.append(f"[usuario]\n{txt[:3000]}")
        elif e["tipo"] == "fin" and txt:
            partes.append(f"[respuesta anterior]\n{txt[:3000]}")
    ultimo = f"[usuario]\n{mensaje.strip()[:3000]}"
    if partes and partes[-1] == ultimo:  # el mensaje nuevo ya está guardado como evento: va aparte
        partes.pop()
    hist = "\n\n".join(partes)
    if len(hist) > 12_000:
        hist = "…(lo más antiguo, recortado)…\n" + hist[-12_000:]
    return ("Relevo: otro modelo empezó este chat y ahora lo sigues tú.\n\n"
            f"Conversación hasta ahora:\n{hist or '(vacía)'}\n\nMensaje nuevo del usuario:\n{mensaje}")
