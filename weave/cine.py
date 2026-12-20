"""Cine: la sección de Weave para hacer películas con la skill sumi-e-canvas-film (Claude Hollywood).

Cada película es una tarea con su rama en el **proyecto de películas** (una carpeta con la marca
`.weave-cine`; por defecto `Weave-peliculas`, junto a Weave; `WEAVE_CINE` lo cambia). El pedido es un
**tiquete de producción** con los mismos campos que el de la skill; aquí se convierte en el bloque
`# TIQUETE` que la skill ya sabe leer. La sesión de Hermes arranca con la skill cargada (`-s`).

Desde el cliente se ve lo que hay en la rama: las películas construidas (un solo HTML con su lienzo),
el `GUION.md`, los capítulos y las miniaturas que se sacan de un fotograma. Las miniaturas viven en
`data/cine/`, no en el repo.
"""

import base64
import json
import os
import re
import shutil
import time
from pathlib import Path

from weave import entrevista as _entrevista
from weave import ramas as _ramas
from weave import workshop as _workshop

RAIZ = Path(__file__).resolve().parent.parent
MARCA = ".weave-cine"
SKILL = "sumi-e-canvas-film"
MODOS = ("control", "auto", "asistido")
ESTILOS = ("escenarios", "acuarela", "papel", "mixto")
MAX_HTML = 40 * 1024 * 1024
MAX_MINIATURA = 4 * 1024 * 1024
MAX_GUION = 300_000
NO_MIRAR = {".git", "node_modules", "__pycache__", "plantilla", "motor", "vendor", ".weave-ramas"}
CLAVE = re.compile(r"^[pt]\d{1,9}$")
ARCHIVO = re.compile(r"^[a-z0-9][a-z0-9._-]{0,80}\.(?:jpg|png)$")

LEEME = """# Películas

Proyecto de películas de Weave. Cada película se pide desde la sección CINE del cliente y se
construye en su rama con la skill `sumi-e-canvas-film`.

| Carpeta | Qué hay |
|---|---|
| `<película>/` | El código de cada película: `src/`, `build.py`, `GUION.md` y `dist/<película>.html`. |
| `peliculas/` | Películas terminadas traídas de fuera (un solo `.html`). |

La película es el `.html` de `dist/`: se abre sola en cualquier navegador. Las miniaturas que se
sacan desde Weave se guardan en los datos de Weave, no aquí.
"""


class ErrorCine(RuntimeError):
    pass


# ---------------------------------------------------------------- el proyecto de películas

def ruta_defecto():
    return Path(os.environ.get("WEAVE_CINE") or (RAIZ.parent / "Weave-peliculas"))


def es_cine(ruta):
    """True si la carpeta (o el repo principal de una rama de tarea) es un proyecto de películas."""
    try:
        return bool(ruta) and (Path(ruta) / MARCA).is_file()
    except OSError:
        return False


def preparar(ruta=None):
    """Deja listo el proyecto de películas: carpeta, marca, LÉEME, git y primer commit. Solo lo que falte."""
    r = Path(ruta or ruta_defecto())
    if r.exists() and any(r.iterdir()) and not (r / MARCA).exists() and not (r / ".git").exists():
        raise ErrorCine(f"{r} ya existe y no es un proyecto: elige otra carpeta o márcala tú con un archivo {MARCA}.")
    r.mkdir(parents=True, exist_ok=True)
    nuevos = []
    for rel, texto in ((MARCA, "Proyecto de películas de Weave (sección CINE).\n"), ("README.md", LEEME),
                       (".gitignore", "__pycache__/\n*.pyc\n.DS_Store\nThumbs.db\n*.mp4\n")):
        if not (r / rel).exists():
            (r / rel).write_text(texto, encoding="utf-8", newline="\n")
            nuevos.append(rel)
    raiz, pasos = _ramas.preparar_repo(r, crear=True)
    if nuevos and _ramas.tiene_commits(raiz) and _ramas.git("status", "--porcelain", "--", *nuevos, cwd=raiz).stdout.strip():
        _ramas.git("add", "--", *nuevos, cwd=raiz)   # una carpeta que ya era un repo: solo la marca y lo que faltara
        _ramas.git("commit", "-q", "-m", "Proyecto de películas de Weave", "--", *nuevos, cwd=raiz)
    return Path(raiz), pasos


def skill_lista(hermes=None):
    """La carpeta de la skill en Hermes, o None si no está instalada."""
    return _workshop.skill_instalada(SKILL, hermes)


# ---------------------------------------------------------------- el tiquete de producción

def _txt(v, n=600):
    return re.sub(r"\s+", " ", str(v or "")).strip()[:n]


def _lista(v, n=12, largo=200):
    if isinstance(v, str):
        v = re.split(r"[\n|]+", v)
    return [x for x in (_txt(i, largo) for i in (v or [])) if x][:n]


def normalizar(t):
    """El tiquete tal como llega del cliente, saneado y con los valores por defecto de la skill."""
    t = t if isinstance(t, dict) else {}
    modo = _txt(t.get("modo"), 20).lower()
    estilo = _txt(t.get("estilo"), 20).lower()

    def fichas(clave, campos, n):
        salida = []
        for it in (t.get(clave) or [])[:n]:
            if isinstance(it, dict):
                f = {c: _txt(it.get(c), 300) for c in campos}
                if any(f.values()):
                    salida.append(f)
        return salida
    return {
        "titulo": _txt(t.get("titulo"), 120), "duracion": _txt(t.get("duracion"), 12),
        "estilo": estilo if estilo in ESTILOS else "escenarios", "universo": _txt(t.get("universo"), 80),
        "modo": "asistido" if modo == "assisted" else modo if modo in MODOS else "control",
        "formato": "9:16" if _txt(t.get("formato"), 8) == "9:16" else "16:9",
        "logline": _txt(t.get("logline"), 900), "tono": _txt(t.get("tono"), 300),
        "sagrado": _lista(t.get("sagrado")), "noquiero": _lista(t.get("noquiero")),
        "personajes": fichas("personajes", ("nombre", "silueta", "pelo", "magia", "quien"), 12),
        "lugares": fichas("lugares", ("nombre", "cuando", "como", "reacciona"), 12),
        "bloques": fichas("bloques", ("desde", "hasta", "prio", "titulo", "ve", "oye", "camara"), 40),
        "textos": _txt(t.get("textos"), 40) or "subtitulos", "idioma": _txt(t.get("idioma"), 40) or "español",
        "sonido": _txt(t.get("sonido"), 40) or "completo", "refs": _txt(t.get("refs"), 600), "notas": _txt(t.get("notas"), 1500),
    }


def texto_tiquete(t):
    """El bloque `# TIQUETE` con el mismo formato que escribe el tiquete de la skill (assets/tiquete.html)."""
    t = normalizar(t)
    L = [f"# TIQUETE · {t['titulo'] or 'sin título'}",
         f"modo: {t['modo']} · estilo: {t['estilo']} · duración: {t['duracion'] or '?'} min · universo: {t['universo'] or '-'} · estado: listo"]
    if t["logline"]:
        L.append(f"idea: {t['logline']}")
    if t["tono"]:
        L.append(f"sensación: {t['tono']}")
    if t["sagrado"]:
        L.append("SAGRADO: " + " | ".join(t["sagrado"]))
    if t["noquiero"]:
        L.append("NO: " + " | ".join(t["noquiero"]))
    for i, p in enumerate(t["personajes"], 1):
        rasgos = [p["silueta"], p["pelo"] and "pelo " + p["pelo"], p["magia"] and "magia " + p["magia"], p["quien"]]
        L.append(f"P{i} {p['nombre'] or '?'}: " + "; ".join(x for x in rasgos if x))
    for i, l in enumerate(t["lugares"], 1):
        rasgos = [l["cuando"], l["como"], l["reacciona"] and "reacciona: " + l["reacciona"]]
        L.append(f"L{i} {l['nombre'] or '?'}: " + "; ".join(x for x in rasgos if x))
    for i, b in enumerate(t["bloques"], 1):
        L.append(f"B{i} [{b['desde'] or '?'}–{b['hasta'] or '?'}] p{b['prio'] or 2} {b['titulo']}\n  ve: {b['ve'] or '-'}\n  oye: {b['oye'] or '-'}"
                 + (f"\n  cámara: {b['camara']}" if b["camara"] else ""))
    L.append(f"técnica: textos {t['textos']} · idioma {t['idioma']} · sonido {t['sonido']}" + (" · formato 9:16 (vertical)" if t["formato"] == "9:16" else ""))
    if t["refs"]:
        L.append("refs: " + t["refs"])
    if t["notas"]:
        L.append("notas: " + t["notas"])
    return "\n".join(L)


def carpeta_de(titulo):
    """El nombre de carpeta de una película a partir de su título."""
    return _entrevista.slug(titulo or "pelicula") or "pelicula"


def texto_tarea(t, con_skill=True):
    """El encargo de la tarea que hace la película. Sin palabras clave del clasificador de enrutado."""
    t = normalizar(t)
    if not (t["titulo"] or t["logline"]):
        raise ErrorCine("El tiquete necesita al menos un título o la idea de la película.")
    carpeta = carpeta_de(t["titulo"] or t["logline"][:40])
    # La primera línea es el título de la tarea en la lista: que sea el de la película.
    nombre = t["titulo"] or _txt(t["logline"], 50)
    return ((f"Película «{nombre}», con la skill {SKILL} en modo {t['modo']}.\n\n" if con_skill else
             f"Película «{nombre}». La skill {SKILL} no está instalada en Hermes: dilo al empezar y pide que se instale desde el Workshop de Weave antes de construir nada.\n\n")
            + texto_tiquete(t) + "\n\n"
            f"[Weave] Trabajas en el proyecto de películas, en la rama de esta tarea. Deja todo en la carpeta `{carpeta}/`: "
            f"`src/`, `build.py`, `GUION.md` y la película construida en `{carpeta}/dist/{carpeta}.html` (se versiona: Weave la enseña desde la rama). "
            "No hay artifacts ni tiquete en línea: el tiquete es el bloque de arriba, y tus preguntas y supuestos van en el chat. "
            "No subas nada a ningún repositorio: el usuario decide después.")


# ---------------------------------------------------------------- lo que hay en una carpeta

def info_html(ruta):
    """Título, descripción y formato de una película, leídos de su HTML. None si no parece una película."""
    ruta = Path(ruta)
    try:
        tam = ruta.stat().st_size
        if tam > MAX_HTML or tam < 2000:
            return None
        with open(ruta, "rb") as f:
            cabeza = f.read(200_000).decode("utf-8", "replace")
            if tam > 400_000:
                f.seek(tam - 200_000)
            cola = f.read(200_000).decode("utf-8", "replace") if tam > 200_000 else ""
    except OSError:
        return None
    todo = cabeza + cola
    if "<canvas" not in todo or not re.search(r"\b(FILM|__seek|requestAnimationFrame)\b", todo):
        return None
    titulo = re.search(r"<title[^>]*>(.*?)</title>", cabeza, re.S | re.I)
    desc = re.search(r'<meta\s+name=["\']description["\']\s+content=["\'](.*?)["\']\s*/?>', cabeza, re.S | re.I)
    formato = re.search(r'<meta\s+name=["\']formato["\']\s+content=["\']([^"\']+)["\']', cabeza, re.I)
    return {"titulo": _txt(titulo.group(1) if titulo else ruta.stem, 160), "descripcion": _txt(desc.group(1) if desc else "", 700),
            "formato": "9:16" if (formato and "9:16" in formato.group(1)) or "FILM.vertical = true" in todo else "16:9",
            "prueba": "__seek" in todo, "bytes": tam, "modificada": ruta.stat().st_mtime}


def _recorrer(base, sufijo, fondo=4):
    base = Path(base)
    for raiz, dirs, nombres in os.walk(base):
        rel = Path(raiz).relative_to(base)
        dirs[:] = sorted(d for d in dirs if d not in NO_MIRAR and not d.startswith(".")) if len(rel.parts) < fondo else []
        for n in sorted(nombres):
            if n.lower().endswith(sufijo):
                yield Path(raiz) / n


def peliculas(base):
    """Las películas construidas que hay en una carpeta (el proyecto o la rama de una tarea), la más nueva primero."""
    base = Path(base)
    salida = []
    for p in _recorrer(base, ".html") if base.is_dir() else []:
        if "-artifact" in p.name or p.name in ("shell.html", "tiquete.html", "ticket.html", "index.html"):
            continue
        info = info_html(p)
        if info:
            salida.append(dict(info, ruta=p.relative_to(base).as_posix(), nombre=p.stem))
    return sorted(salida, key=lambda x: -x["modificada"])[:60]


def guiones(base):
    """Los GUION.md de una carpeta: [{ruta, texto}]."""
    base = Path(base)
    salida = []
    for p in _recorrer(base, ".md") if base.is_dir() else []:
        if p.name.upper().startswith("GUION") or p.name.upper().startswith("BIBLIA"):
            try:
                salida.append({"ruta": p.relative_to(base).as_posix(), "texto": p.read_text(encoding="utf-8", errors="replace")[:MAX_GUION]})
            except OSError:
                pass
    return salida[:20]


def importar(origen, proyecto, autor="Weave <weave@localhost>"):
    """Trae una película terminada (un .html de fuera) a `peliculas/` del proyecto, con su commit."""
    origen = Path(str(origen).strip().strip('"')).expanduser()
    if not origen.is_file() or origen.suffix.lower() not in (".html", ".htm"):
        raise ErrorCine("Indica la ruta de un archivo .html.")
    info = info_html(origen)
    if not info:
        raise ErrorCine("Ese HTML no parece una película (sin lienzo, vacío o de más de 40 MB).")
    proyecto = Path(proyecto)
    if _ramas.rama_actual(proyecto) != "main":
        raise ErrorCine("El proyecto de películas no está en la rama main.")
    nombre = carpeta_de(origen.stem) + ".html"
    destino = proyecto / "peliculas" / nombre
    destino.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(origen, destino)
    rel = destino.relative_to(proyecto).as_posix()
    _ramas.git("add", "--", rel, cwd=proyecto)
    if _ramas.git("diff", "--cached", "--quiet", "--", rel, cwd=proyecto, check=False).returncode != 0:
        _ramas.git("commit", "-q", "--author", autor, "-m", f"Trae la película «{info['titulo']}»", "--", rel, cwd=proyecto)
    return dict(info, ruta=rel, nombre=destino.stem)


# ---------------------------------------------------------------- miniaturas (en data/, no en el repo)

def _carpeta_mini(datos, clave):
    if not CLAVE.match(str(clave or "")):
        raise ErrorCine("Origen de miniaturas no válido.")
    return Path(datos) / "cine" / clave


def miniaturas(datos, clave):
    d = _carpeta_mini(datos, clave)
    lista = [p for p in d.iterdir() if p.is_file() and ARCHIVO.match(p.name)] if d.is_dir() else []
    return [{"archivo": p.name, "bytes": p.stat().st_size, "cuando": p.stat().st_mtime}
            for p in sorted(lista, key=lambda p: -p.stat().st_mtime)][:80]


def guardar_miniatura(datos, clave, nombre, data_url):
    """Guarda una imagen que llega como data: URL (JPEG o PNG). Devuelve el nombre del archivo."""
    m = re.match(r"^data:image/(jpeg|png);base64,([A-Za-z0-9+/=\s]+)$", str(data_url or ""))
    if not m:
        raise ErrorCine("La miniatura tiene que ser una imagen JPEG o PNG.")
    try:
        crudo = base64.b64decode(m.group(2), validate=False)
    except ValueError:
        raise ErrorCine("La imagen no se pudo leer.")
    es_jpg = crudo[:3] == b"\xff\xd8\xff"
    es_png = crudo[:8] == b"\x89PNG\r\n\x1a\n"
    if not (es_jpg or es_png) or not 200 < len(crudo) <= MAX_MINIATURA:
        raise ErrorCine("La imagen no es un JPEG o PNG válido, o pesa más de 4 MB.")
    d = _carpeta_mini(datos, clave)
    d.mkdir(parents=True, exist_ok=True)
    base = carpeta_de(nombre or "miniatura")[:50]
    archivo = f"{base}-{time.strftime('%H%M%S')}.{'jpg' if es_jpg else 'png'}"
    n = 1
    while (d / archivo).exists():
        n += 1
        archivo = f"{base}-{time.strftime('%H%M%S')}-{n}.{'jpg' if es_jpg else 'png'}"
    (d / archivo).write_bytes(crudo)
    return archivo


def archivo_miniatura(datos, clave, archivo):
    """La ruta de una miniatura guardada, o None. Nunca fuera de su carpeta."""
    if not ARCHIVO.match(str(archivo or "")):
        return None
    p = _carpeta_mini(datos, clave) / archivo
    return p if p.is_file() else None


# ---------------------------------------------------------------- títulos, con un modelo barato

def pedir_titulos(idea, cuantos=8, hermes=None, cwd=None, sensible=False):
    """Propuestas de título para una película. Una llamada corta a un modelo barato, sin herramientas.
    `sensible`: el proyecto de películas lleva la marca; la idea solo puede ir a Claude por Anthropic."""
    idea = _txt(idea, 2500)
    if len(idea) < 8:
        raise ErrorCine("Cuenta de qué va la película para proponer títulos.")
    cuantos = max(3, min(int(cuantos or 8), 12))
    texto = (f"Propón {cuantos} títulos en español para un cortometraje de animación. Cortos (de 2 a 5 palabras), con gancho, "
             "sin dos puntos, sin comillas y sin explicar nada. Mezcla registros: uno poético, uno directo, uno con juego de palabras. "
             f"Responde SOLO con un JSON: {{\"titulos\": [\"…\"]}}.\n\nDe qué va:\n{idea}")
    extra = {"hermes": hermes} if hermes else {}
    try:
        respuesta = _entrevista.consultar(texto, bool(sensible), cwd or RAIZ, timeout=120, **extra)
    except _entrevista.ErrorEntrevista as e:
        raise ErrorCine(str(e))
    titulos = []
    try:
        d = _entrevista.extraer_json(respuesta)
        titulos = d.get("titulos") if isinstance(d, dict) else d
    except (ValueError, AttributeError, TypeError):
        pass
    if not isinstance(titulos, list) or not titulos:   # sin JSON: una línea por título
        titulos = [re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", l) for l in str(respuesta).splitlines()]
    limpios = []
    for x in titulos:
        x = _txt(x, 80).strip("\"'«»“” ")
        if 2 <= len(x) <= 80 and x.lower() not in (y.lower() for y in limpios):
            limpios.append(x)
    if not limpios:
        raise ErrorCine("El modelo no devolvió títulos. Prueba otra vez.")
    return limpios[:cuantos]
