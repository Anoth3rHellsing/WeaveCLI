"""Ramas paralelas con git worktree: cada tarea trabaja aparte y `main` solo
cambia cuando el usuario da el visto bueno.

Disposición en disco:  <padre del repo>/.weave-ramas/t<id>/<nombre del repo>
La carpeta final se llama igual que el repo para que el proyecto se reconozca
(ver proyecto.carpeta_principal).
"""

import subprocess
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


def descartar(repo, ruta, rama, borrar_rama=True):
    """Quita el worktree y, si se pide, la rama (aunque no esté fusionada)."""
    if Path(ruta).exists():
        git("worktree", "remove", "--force", str(ruta), cwd=repo, check=False)
    git("worktree", "prune", cwd=repo, check=False)
    if borrar_rama:
        git("branch", "-D", rama, cwd=repo, check=False)
    padre = Path(ruta).parent
    try:
        padre.rmdir()  # t<id> vacía
    except OSError:
        pass


def correr_tests(ruta, comando, timeout=600):
    """(ok, salida recortada) de correr el comando de tests del proyecto en el worktree."""
    try:
        r = subprocess.run(comando, cwd=str(ruta), shell=True, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, f"Los tests pasaron de {timeout} s y se cortaron."
    salida = (r.stdout + "\n" + r.stderr).strip()
    return r.returncode == 0, salida[-12000:]
