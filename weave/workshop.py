"""Workshop: la tienda de módulos y skills de Weave, en un repositorio de GitHub.

El repositorio (`weave/version.py`, `WORKSHOP`) lleva un catálogo y una carpeta por artículo:

    workshop.json            el catálogo (lo genera `publicar`)
    modulos/<id>/…           un módulo, tal como vive en Weave-modulos
    skills/<id>/SKILL.md …   una skill de Hermes

El cliente guarda una copia en `data/workshop/` (se refresca con git, sin API ni tokens) y
desde ella instala:

- un módulo, copiándolo al proyecto de módulos y guardándolo con un commit. Su pestaña aparece
  sola. Su backend NO corre hasta que el usuario lo aprueba, como cualquier otro, y sus tests no
  se ejecutan al instalar: son código de otra persona;
- una skill, copiándola a `<hermes>/skills/workshop/<id>`. Una skill son instrucciones que los
  agentes obedecen: el cliente pide confirmación antes.

Nada del catálogo se usa como ruta sin validar: ids con el patrón de los módulos, sin enlaces
simbólicos y con topes de tamaño.
"""

import hashlib
import json
import os
import re
import shutil
import threading
import time
from pathlib import Path

from weave import github as _github
from weave import modulos as _modulos
from weave import ramas as _ramas
from weave import version as _version

RAIZ = Path(__file__).resolve().parent.parent
CACHE = RAIZ / "data" / "workshop"
CADA = 600                      # s que vale la copia local antes de volver a preguntar a GitHub
MAX_ARCHIVOS = 2000
MAX_BYTES = 60 * 1024 * 1024
ID = _modulos.ID_VALIDO
TIPOS = {"modulo": "modulos", "skill": "skills"}
NO_COPIAR = {".git", "__pycache__", ".DS_Store", "Thumbs.db", "node_modules", ".venv", "venv"}
AUTOR = "Weave <weave@localhost>"
_cerrojo = threading.Lock()
_en_curso = set()


class ErrorWorkshop(RuntimeError):
    pass


def hermes_home():
    if os.environ.get("HERMES_HOME"):
        return Path(os.environ["HERMES_HOME"])
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "hermes"
    return Path.home() / ".hermes"


# ---------------------------------------------------------------- carpetas de artículo

def archivos_de(carpeta):
    """[(ruta relativa posix, Path)] de una carpeta de artículo, ordenados. Rechaza enlaces
    simbólicos (podrían apuntar fuera) y carpetas desmesuradas."""
    carpeta = Path(carpeta)
    salida, total = [], 0
    for raiz, dirs, nombres in os.walk(carpeta):
        dirs[:] = sorted(d for d in dirs if d not in NO_COPIAR)
        for d in dirs:
            if (Path(raiz) / d).is_symlink():
                raise ErrorWorkshop(f"{d} es un enlace simbólico: no se admite en el Workshop.")
        for n in sorted(nombres):
            p = Path(raiz) / n
            if n in NO_COPIAR or n.endswith((".pyc", ".pyo")):
                continue
            if p.is_symlink():
                raise ErrorWorkshop(f"{n} es un enlace simbólico: no se admite en el Workshop.")
            total += p.stat().st_size
            salida.append((p.relative_to(carpeta).as_posix(), p))
            if len(salida) > MAX_ARCHIVOS or total > MAX_BYTES:
                raise ErrorWorkshop(f"Demasiado grande para el Workshop (más de {MAX_ARCHIVOS} archivos o de {MAX_BYTES // 1048576} MB).")
    return sorted(salida)


def huella(carpeta):
    """Identifica el contenido de un artículo sin depender de los finales de línea (un mismo
    módulo sale con CRLF en Windows y con LF en macOS)."""
    h = hashlib.sha256()
    for rel, p in archivos_de(carpeta):
        datos = p.read_bytes()
        if b"\0" not in datos[:8000]:
            datos = datos.replace(b"\r\n", b"\n")
        h.update(rel.encode("utf-8") + b"\0" + hashlib.sha256(datos).digest())
    return h.hexdigest()


def copiar(origen, destino):
    """Deja `destino` idéntico a `origen` (lo que sobraba en destino, fuera)."""
    origen, destino = Path(origen), Path(destino)
    lista = archivos_de(origen)
    if destino.exists():
        shutil.rmtree(destino)
    for rel, p in lista:
        d = destino / rel
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, d)
    return len(lista)


def _frontmatter(texto):
    """Los campos `clave: valor` del encabezado --- de un SKILL.md."""
    m = re.match(r"^﻿?---\s*\n(.*?)\n---", texto, re.S)
    campos = {}
    for linea in (m.group(1).splitlines() if m else []):
        k, sep, v = linea.partition(":")
        if sep and re.match(r"^[A-Za-z_-]+$", k.strip()):
            campos[k.strip().lower()] = v.strip().strip("\"'")
    return campos


def describir_modulo(carpeta):
    carpeta = Path(carpeta)
    try:
        meta = json.loads((carpeta / "modulo.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ErrorWorkshop(f"{carpeta.name}: falta modulo.json o no es JSON válido.")
    if not (carpeta / "index.html").is_file():
        raise ErrorWorkshop(f"{carpeta.name}: falta index.html.")
    version = str(meta.get("version") or "")
    if not version and (carpeta / "backend.py").is_file():
        m = re.search(r'(?m)^VERSION\s*=\s*["\']([^"\']{1,20})["\']', (carpeta / "backend.py").read_text(encoding="utf-8", errors="replace"))
        version = m.group(1) if m else ""
    return {"id": carpeta.name, "nombre": str(meta.get("nombre") or carpeta.name)[:80],
            "descripcion": str(meta.get("descripcion") or "")[:600], "icono": str(meta.get("icono") or "◇")[:4],
            "backend": bool(meta.get("backend")), "version": version[:20],
            "archivos": len(archivos_de(carpeta)), "sha256": huella(carpeta)}


def describir_skill(carpeta):
    carpeta = Path(carpeta)
    if not (carpeta / "SKILL.md").is_file():
        raise ErrorWorkshop(f"{carpeta.name}: falta SKILL.md.")
    c = _frontmatter((carpeta / "SKILL.md").read_text(encoding="utf-8", errors="replace"))
    return {"id": carpeta.name, "nombre": str(c.get("name") or carpeta.name)[:80],
            "descripcion": str(c.get("description") or "")[:600], "licencia": str(c.get("license") or "")[:60],
            "version": str(c.get("version") or "")[:20], "archivos": len(archivos_de(carpeta)), "sha256": huella(carpeta)}


def generar_catalogo(repo_dir):
    """Recorre modulos/ y skills/ del repositorio y devuelve el catálogo."""
    repo_dir = Path(repo_dir)
    cat = {"formato": 1, "modulos": [], "skills": []}
    for tipo, sub, describir in (("modulos", "modulos", describir_modulo), ("skills", "skills", describir_skill)):
        base = repo_dir / sub
        for d in sorted(base.iterdir()) if base.is_dir() else []:
            if d.is_dir() and ID.match(d.name):
                cat[tipo].append(describir(d))
    return cat


# ---------------------------------------------------------------- copia local del repositorio

def _sin_commits(cache):
    return _ramas.git("rev-parse", "--verify", "-q", "HEAD", cwd=cache, check=False).returncode != 0


def sincronizar(repo=None, cache=CACHE):
    """Deja en `cache` lo último del repositorio. Es una copia de usar y tirar: se pisa siempre."""
    repo = repo or _version.WORKSHOP
    cache = Path(cache)
    origen = _github.url(repo)
    if (cache / ".git").exists() and _github.remoto(cache) != origen:
        _ramas._borrar_arbol(cache)                     # cambió el repositorio configurado
    if not (cache / ".git").exists():
        if cache.exists():
            _ramas._borrar_arbol(cache)   # (los objetos de git son de solo lectura en Windows)
        _github.clonar(origen, cache, superficial=not Path(origen).exists())
    else:
        r = _github.git("fetch", "-q", "--depth", "1", "origin", "HEAD", cwd=cache, espera=120, check=False)
        if r.returncode == 0:
            _ramas.git("reset", "-q", "--hard", "FETCH_HEAD", cwd=cache)
            _ramas.git("clean", "-q", "-fdx", cwd=cache)
        elif "couldn't find remote ref" not in (r.stderr or "").lower():   # un repositorio aún vacío no es un error
            raise _github.ErrorGitHub(_github.explicar(r.stderr or r.stdout))
    (cache / ".git" / "weave-sincronizado").write_text(str(time.time()), encoding="utf-8")
    return cache


def _edad(cache):
    try:
        return time.time() - float((Path(cache) / ".git" / "weave-sincronizado").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _leer_catalogo(cache):
    """El catálogo de la copia local, validado: lo que no cuadre con su carpeta no se lista."""
    cache = Path(cache)
    try:
        cat = json.loads((cache / "workshop.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"modulos": [], "skills": []}
    limpio = {"modulos": [], "skills": []}
    for tipo, sub, marca in (("modulos", "modulos", "modulo.json"), ("skills", "skills", "SKILL.md")):
        for art in cat.get(tipo) or []:
            if isinstance(art, dict) and isinstance(art.get("id"), str) and ID.match(art["id"]) \
                    and (cache / sub / art["id"] / marca).is_file() and not (cache / sub / art["id"]).is_symlink():
                limpio[tipo].append({k: art.get(k) for k in ("id", "nombre", "descripcion", "icono", "backend", "version",
                                                            "licencia", "archivos", "sha256") if art.get(k) is not None})
    return limpio


def skill_instalada(skill_id, hermes=None):
    """La carpeta donde ya está esa skill en Hermes (en cualquier categoría), o None."""
    base = Path(hermes or hermes_home()) / "skills"
    for patron in (f"{skill_id}", f"*/{skill_id}"):
        for d in sorted(base.glob(patron)) if base.is_dir() else []:
            if (d / "SKILL.md").is_file():
                return d
    return None


def _sincronizar_por_detras(repo, cache):
    """Refresca la copia local en otro hilo (uno por copia a la vez). True si queda uno en marcha."""
    clave = str(cache)
    with _cerrojo:
        if clave in _en_curso:
            return True
        _en_curso.add(clave)

    def tarea():
        try:
            sincronizar(repo, cache)
        except (_github.ErrorGitHub, _ramas.ErrorGit, OSError):
            try:  # sin red o sin acceso: que no se reintente en cada petición
                (Path(cache) / ".git" / "weave-sincronizado").write_text(str(time.time() - CADA + 120), encoding="utf-8")
            except OSError:
                pass
        finally:
            with _cerrojo:
                _en_curso.discard(clave)
    threading.Thread(target=tarea, daemon=True, name="weave-workshop").start()
    return True


def catalogo(repo=None, cache=CACHE, ruta_modulos=None, hermes=None, refrescar=False):
    """Lo que hay en la tienda y qué está ya instalado. Nunca lanza por la red: el fallo va en "error"
    y se sirve lo que hubiera en la copia local. Solo espera a GitHub la primera vez (no hay copia)
    o con `refrescar`; si la copia está vieja, la enseña ya y la refresca por detrás ("actualizando")."""
    repo = repo or _version.WORKSHOP
    cache = Path(cache)
    error, actualizando = None, False
    edad = _edad(cache)
    if refrescar or edad is None:
        with _cerrojo:   # una sincronización por copia a la vez: dos `git clone` a la misma carpeta chocan
            ocupado = str(cache) in _en_curso
            if not ocupado:
                _en_curso.add(str(cache))
        if ocupado:
            actualizando = True
        else:
            try:
                sincronizar(repo, cache)
            except (_github.ErrorGitHub, _ramas.ErrorGit, OSError) as e:
                error = str(e)
            finally:
                with _cerrojo:
                    _en_curso.discard(str(cache))
    elif edad > CADA:
        actualizando = _sincronizar_por_detras(repo, cache)
    cat = _leer_catalogo(cache) if (cache / ".git").exists() else {"modulos": [], "skills": []}
    ruta_modulos = Path(ruta_modulos or _modulos.RUTA_DEFECTO)
    for m in cat["modulos"]:
        d = ruta_modulos / m["id"]
        m["instalado"] = (d / "modulo.json").is_file()
        m["al_dia"] = m["instalado"] and _huella_o_nada(d) == m.get("sha256")
    for s in cat["skills"]:
        d = skill_instalada(s["id"], hermes)
        s["instalado"] = d is not None
        s["donde"] = d.parent.name if d is not None else None
        s["propia"] = bool(d is not None and (d.is_symlink() or d.parent.name != "workshop"))  # la puso el usuario: no se toca
        s["al_dia"] = s["instalado"] and _huella_o_nada(d) == s.get("sha256")
    try:
        pagina = _github.pagina(repo)
    except _github.ErrorGitHub:
        pagina = None
    return {"repo": repo, "pagina": pagina, "error": error, "sincronizado": _edad(cache),
            "actualizando": actualizando, **cat}


def _huella_o_nada(carpeta):
    try:
        return huella(carpeta)
    except (ErrorWorkshop, OSError):
        return None


# ---------------------------------------------------------------- instalar

def _articulo(tipo, art_id, cache):
    if tipo not in TIPOS or not isinstance(art_id, str) or not ID.match(art_id):
        raise ErrorWorkshop("Artículo no válido.")
    origen = Path(cache) / TIPOS[tipo] / art_id
    if art_id not in {a["id"] for a in _leer_catalogo(cache)[TIPOS[tipo]]} or not origen.is_dir():
        raise ErrorWorkshop(f"«{art_id}» no está en el Workshop.")
    return origen


def instalar_modulo(art_id, cache=CACHE, modulos=None, autor=AUTOR):
    """Copia el módulo al proyecto de módulos y lo guarda con un commit. Devuelve un resumen."""
    if art_id in _modulos.IDS_RESERVADOS:
        raise ErrorWorkshop(f"«{art_id}» no vale como id de módulo: pisaría una carpeta del proyecto de módulos.")
    origen = _articulo("modulo", art_id, cache)
    info = describir_modulo(origen)
    modulos = modulos or _modulos.Modulos()
    modulos.preparar()
    ruta = modulos.ruta
    actual = _ramas.rama_actual(ruta)
    if actual != "main":
        raise ErrorWorkshop(f"El proyecto de módulos está en la rama '{actual}', no en 'main'.")
    if _ramas.git("status", "--porcelain", "--", art_id, cwd=ruta).stdout.strip():
        raise ErrorWorkshop(f"«{art_id}» tiene cambios sin guardar en tu proyecto de módulos: guárdalos o descártalos antes.")
    ya = (ruta / art_id / "modulo.json").is_file()
    n = copiar(origen, ruta / art_id)
    # Sus tests son código de otra persona: se apunta el módulo para que correr_tests.py no los
    # ejecute (se corrían, sin aprobación de nadie, con los tests de cualquier tarea de módulos).
    lista = ruta / _modulos.INSTALADOS_WORKSHOP
    ids = set(lista.read_text(encoding="utf-8").split()) if lista.is_file() else set()
    lista.write_text("".join(f"{i}\n" for i in sorted(ids | {art_id})), encoding="utf-8", newline="\n")
    alcance = [art_id, _modulos.INSTALADOS_WORKSHOP] + (["correr_tests.py"] if (ruta / "correr_tests.py").is_file() else [])
    _ramas.git("add", "-A", "--", *alcance, cwd=ruta)
    cambio = _ramas.git("diff", "--cached", "--quiet", "--", *alcance, cwd=ruta, check=False).returncode != 0
    if cambio:
        verbo = "actualiza" if ya else "instala"
        _ramas.git("commit", "-q", "--author", autor, "-m",
                   f"Workshop: {verbo} {info['nombre']}" + (f" {info['version']}" if info["version"] else ""),
                   "--", *alcance, cwd=ruta)
    return {"tipo": "modulo", "id": art_id, "nombre": info["nombre"], "version": info["version"], "archivos": n,
            "backend": info["backend"], "actualizado": ya, "cambio": cambio}


def instalar_skill(art_id, cache=CACHE, hermes=None):
    """Copia la skill a <hermes>/skills/workshop/<id>. No toca una que el usuario ya tenga en otro sitio."""
    origen = _articulo("skill", art_id, cache)
    info = describir_skill(origen)
    hermes = Path(hermes or hermes_home())
    ya = skill_instalada(art_id, hermes)
    destino = hermes / "skills" / "workshop" / art_id
    if ya is not None and (ya.is_symlink() or ya.resolve() != destino.resolve()):
        raise ErrorWorkshop(f"Ya tienes esa skill en {ya.parent.name}/{ya.name}, puesta por ti: no la toco.")
    n = copiar(origen, destino)
    return {"tipo": "skill", "id": art_id, "nombre": info["nombre"], "version": info["version"], "archivos": n,
            "actualizado": ya is not None, "donde": str(destino)}


def instalar(tipo, art_id, cache=CACHE, modulos=None, hermes=None):
    if tipo == "modulo":
        return instalar_modulo(art_id, cache, modulos)
    if tipo == "skill":
        return instalar_skill(art_id, cache, hermes)
    raise ErrorWorkshop("Artículo no válido.")


# ---------------------------------------------------------------- publicar (quien mantiene la tienda)

LEEME = """# Weave Workshop

Módulos y skills para [Weave](https://github.com/{repo_cli}). Se instalan desde el propio
cliente, en la pestaña UPGRADES → workshop.

| Carpeta | Qué hay |
|---|---|
| `modulos/<id>/` | Un módulo: una pestaña de Weave. Su backend no corre hasta que quien lo instala lo aprueba. |
| `skills/<id>/` | Una skill de Hermes: instrucciones que siguen los agentes. |
| `workshop.json` | El catálogo. Lo genera `python -m weave workshop publicar …`; no se edita a mano. |

## En la tienda

{lista}
"""


def _revisar_secretos(carpeta, ruta_env):
    """Las mismas reglas que el paquete para compartir. Devuelve los errores."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("empaquetar", RAIZ / "instalar" / "empaquetar.py")
    emp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(emp)
    archivos = {rel: p.read_bytes() for rel, p in archivos_de(carpeta)}
    secretos = emp.secretos_de(ruta_env) if ruta_env else []
    return emp.revisar(archivos, secretos)[0]


def publicar(tipo, origen, repo=None, trabajo=None, ruta_env=None, autor=None, empujar=True):
    """Pone (o actualiza) un artículo en el repositorio del Workshop y regenera el catálogo.
    `origen`: la carpeta del módulo o de la skill. Devuelve {"id", "cambio", "catalogo"}."""
    if tipo not in TIPOS:
        raise ErrorWorkshop("Di «modulo» o «skill».")
    origen = Path(origen).resolve()
    if not origen.is_dir() or not ID.match(origen.name):
        raise ErrorWorkshop(f"{origen} no es una carpeta con un id válido (minúsculas, números y guiones).")
    (describir_modulo if tipo == "modulo" else describir_skill)(origen)
    errores = _revisar_secretos(origen, ruta_env if ruta_env is not None else hermes_home() / ".env")
    if errores:
        raise ErrorWorkshop("No se publica: lleva algo que no debe salir.\n  - " + "\n  - ".join(errores[:15]))
    repo = repo or _version.WORKSHOP
    trabajo = Path(trabajo or (RAIZ / "data" / "workshop-publicar"))
    sincronizar(repo, trabajo)
    if not _ramas.tiene_identidad(trabajo):
        n, e = _ramas.identidad_por_defecto()
        _ramas.git("config", "user.name", n, cwd=trabajo)
        _ramas.git("config", "user.email", e, cwd=trabajo)
    if _sin_commits(trabajo):
        _ramas.git("checkout", "-q", "-B", "main", cwd=trabajo)
    copiar(origen, trabajo / TIPOS[tipo] / origen.name)
    cat = generar_catalogo(trabajo)
    (trabajo / "workshop.json").write_text(json.dumps(cat, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    lista = "\n".join([f"- **{m['nombre']}** (`modulos/{m['id']}`{', ' + m['version'] if m['version'] else ''}): {m['descripcion']}" for m in cat["modulos"]] +
                      [f"- **{s['nombre']}** (`skills/{s['id']}`{', ' + s['licencia'] if s['licencia'] else ''}): {s['descripcion']}" for s in cat["skills"]])
    (trabajo / "README.md").write_text(LEEME.format(repo_cli=_version.REPO, lista=lista or "Nada todavía."), encoding="utf-8", newline="\n")
    (trabajo / ".gitattributes").write_text("* text=auto eol=lf\n*.png binary\n*.ico binary\n*.jpg binary\n*.woff2 binary\n", encoding="utf-8", newline="\n")
    _ramas.git("add", "-A", cwd=trabajo)
    cambio = _ramas.git("diff", "--cached", "--quiet", cwd=trabajo, check=False).returncode != 0
    if cambio:
        extra = ["--author", autor] if autor else []
        _ramas.git("commit", "-q", *extra, "-m", f"Workshop: publica {tipo} {origen.name}", cwd=trabajo)
    if empujar:   # también sin cambios: puede haber un commit anterior que no llegó a subir
        _github.git("push", "-q", "origin", "HEAD:refs/heads/main", cwd=trabajo, espera=300)
    return {"id": origen.name, "cambio": cambio, "catalogo": cat}
