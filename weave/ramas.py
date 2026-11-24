"""Ramas paralelas con git worktree: cada tarea trabaja aparte y `main` solo
cambia cuando el usuario da el visto bueno.

Disposición en disco:  <padre del repo>/.weave-ramas/t<id>/<nombre del repo>
La carpeta final se llama igual que el repo para que el proyecto se reconozca
(ver proyecto.carpeta_principal).
"""

import os
import re
import shutil
import stat
import subprocess
import time
from pathlib import Path

RAMA_PREFIJO = "weave/t"
CARPETA = ".weave-ramas"


class ErrorGit(RuntimeError):
    pass


def git(*args, cwd, check=True, timeout=120):
    r = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    if check and r.returncode != 0:
        raise ErrorGit(f"git {' '.join(args)}: {(r.stderr or r.stdout).strip()}")
    return r


def es_repo(ruta):
    ruta = Path(ruta)
    return ruta.is_dir() and git("rev-parse", "--is-inside-work-tree", cwd=ruta, check=False).returncode == 0


def raiz(ruta):
    return Path(git("rev-parse", "--show-toplevel", cwd=ruta).stdout.strip())


def rama_actual(repo):
    return git("rev-parse", "--abbrev-ref", "HEAD", cwd=repo).stdout.strip()


def tiene_commits(repo):
    return git("rev-parse", "--verify", "HEAD", cwd=repo, check=False).returncode == 0


def limpio(repo):
    """True si no hay cambios sin guardar (se ignoran los archivos sin seguir)."""
    return git("status", "--porcelain", "--untracked-files=no", cwd=repo).stdout.strip() == ""


def ruta_worktree(repo, tarea_id):
    repo = Path(repo)
    return repo.parent / CARPETA / f"t{tarea_id}" / repo.name


def crear(repo, tarea_id, base=None):
    """Crea la rama weave/t<id> desde `base` (o la rama actual) en su worktree."""
    repo = Path(repo)
    if not tiene_commits(repo):
        raise ErrorGit("el repositorio no tiene ningún commit: haz uno primero")
    base = base or rama_actual(repo)
    rama, ruta = f"{RAMA_PREFIJO}{tarea_id}", ruta_worktree(repo, tarea_id)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    git("worktree", "add", "-b", rama, str(ruta), base, cwd=repo)
    return ruta, rama, base


def guardar(ruta, mensaje, autor=None):
    """Commit de todo lo que cambió en el worktree. Devuelve el hash o None si no hubo cambios."""
    git("add", "-A", cwd=ruta)
    if git("diff", "--cached", "--quiet", cwd=ruta, check=False).returncode == 0:
        return None
    extra = ["--author", autor] if autor else []
    git("commit", "-q", "-m", mensaje, *extra, cwd=ruta)
    return git("rev-parse", "--short", "HEAD", cwd=ruta).stdout.strip()


def resumen_diff(repo, rama, base):
    """(stat, diff completo) de la rama respecto a su base."""
    stat = git("diff", "--stat", f"{base}...{rama}", cwd=repo).stdout
    diff = git("diff", f"{base}...{rama}", cwd=repo).stdout
    return stat, diff


def commits(repo, rama, base):
    return git("log", "--format=%h %s", f"{base}..{rama}", cwd=repo).stdout.strip().splitlines()


def fusionar(repo, rama, base, mensaje):
    """Merge --no-ff de la rama en `base`. Solo si el repo está en `base` y limpio.
    Devuelve (ok, texto). Si hay conflicto, se aborta y el repo queda como estaba."""
    actual = rama_actual(repo)
    if actual != base:
        return False, f"El repo está en '{actual}', no en '{base}'. Cámbialo a '{base}' y vuelve a intentarlo."
    if not limpio(repo):
        return False, f"'{base}' tiene cambios sin guardar. Guárdalos o descártalos antes del merge."
    r = git("merge", "--no-ff", "-m", mensaje, rama, cwd=repo, check=False)
    if r.returncode != 0:
        git("merge", "--abort", cwd=repo, check=False)
        return False, "Conflicto al fusionar; se deshizo el merge.\n" + (r.stdout + r.stderr).strip()
    return True, r.stdout.strip()


def _borrar_arbol(ruta, intentos=4):
    """Borra una carpeta entera. En Windows reintenta y quita el 'solo lectura'
    (git marca así algunos objetos). Devuelve True si ya no existe."""
    ruta = Path(ruta)

    def quitar_lectura(func, p, *_):
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except OSError:
            pass

    for i in range(intentos):
        if not ruta.exists():
            return True
        try:
            shutil.rmtree(ruta, onexc=quitar_lectura)
        except OSError:
            pass
        if not ruta.exists():
            return True
        time.sleep(.3 * (i + 1))
    return not ruta.exists()


def descartar(repo, ruta, rama, borrar_rama=True):
    """Quita el worktree y, si se pide, la rama (aunque no esté fusionada).
    Devuelve las carpetas que no se pudieron borrar (algo las tiene abiertas)."""
    ruta = Path(ruta)
    if ruta.exists():
        git("worktree", "remove", "--force", str(ruta), cwd=repo, check=False)
    git("worktree", "prune", cwd=repo, check=False)
    if borrar_rama:
        git("branch", "-D", rama, cwd=repo, check=False)
    restos = []
    if ruta.exists() and not _borrar_arbol(ruta):
        restos.append(str(ruta))
    try:
        ruta.parent.rmdir()  # t<id> vacía
    except OSError:
        pass
    return restos


def worktrees(repo):
    """Rutas (resueltas) de los worktrees que git tiene registrados para el repo."""
    salida = git("worktree", "list", "--porcelain", cwd=repo, check=False).stdout
    return {Path(l[len("worktree "):]).resolve() for l in salida.splitlines() if l.startswith("worktree ")}


def barrer(repo):
    """Borra carpetas de .weave-ramas de este repo que ya no son worktrees de git
    (restos de tareas cerradas). Devuelve (borradas, no_borradas)."""
    repo = Path(repo)
    base = repo.parent / CARPETA
    if not base.is_dir():
        return [], []
    vivos = worktrees(repo)
    borradas, fallidas = [], []
    for t in base.glob("t*"):
        carpeta = t / repo.name
        if not carpeta.exists() or carpeta.resolve() in vivos:
            continue
        (borradas if _borrar_arbol(carpeta) else fallidas).append(str(carpeta))
        try:
            t.rmdir()
        except OSError:
            pass
    try:
        base.rmdir()  # .weave-ramas vacía
    except OSError:
        pass
    return borradas, fallidas


# Lo que git ignora y no vale la pena llevar a main.
_CACHES = ("__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "node_modules", ".venv", "venv", ".tox")


def ignorados(ruta, limite=500):
    """Archivos que la tarea dejó en su carpeta pero que git ignora (p. ej. un
    dist/app.exe): el merge NO los lleva a main. Sin cachés. [(ruta relativa, bytes)]"""
    ruta = Path(ruta)
    salida = git("status", "--porcelain", "--ignored", "--untracked-files=all", cwd=ruta, check=False).stdout
    archivos = []
    for linea in salida.splitlines():
        if not linea.startswith("!! "):
            continue
        rel = linea[3:].strip().strip('"')
        p = ruta / rel
        candidatos = [p] if p.is_file() else (sorted(x for x in p.rglob("*") if x.is_file()) if p.is_dir() else [])
        for f in candidatos:
            r = f.relative_to(ruta)
            if any(parte in _CACHES for parte in r.parts) or r.suffix in (".pyc", ".pyo"):
                continue
            archivos.append((r.as_posix(), f.stat().st_size))
            if len(archivos) >= limite:
                return archivos
    return archivos


def copiar(origen, destino, rutas_relativas):
    """Copia esos archivos de la carpeta de la tarea a la del repo, con sus subcarpetas."""
    hechos = 0
    for rel in rutas_relativas:
        src, dst = Path(origen) / rel, Path(destino) / rel
        if not src.is_file() or ".." in Path(rel).parts:
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        hechos += 1
    return hechos


_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


def sin_ansi(texto):
    return _ANSI.sub("", texto or "")


def correr_tests(ruta, comando, timeout=600):
    """(ok, salida recortada) de correr el comando de tests del proyecto en el worktree.
    Sin colores: Python 3.15 colorea unittest y en la interfaz se vería basura."""
    entorno = dict(os.environ, NO_COLOR="1", PYTHON_COLORS="0", FORCE_COLOR="0", TERM="dumb")
    try:
        r = subprocess.run(comando, cwd=str(ruta), shell=True, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout, env=entorno)
    except subprocess.TimeoutExpired:
        return False, f"Los tests pasaron de {timeout} s y se cortaron."
    salida = sin_ansi(r.stdout + "\n" + r.stderr).strip()
    return r.returncode == 0, salida[-12000:]
