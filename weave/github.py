"""GitHub solo con git: sin API, sin tokens y sin preguntar nunca por credenciales.

Las credenciales las pone el propio git (el gestor de credenciales del sistema o `gh auth
setup-git`). Weave no las lee, no las guarda y no las imprime. Si git necesitaría preguntar,
falla en el acto en vez de dejar colgado al cliente: sirve igual con repos públicos, con
privados a los que el equipo tiene acceso y, sin acceso, dice que no lo tiene.
"""

import os
import re
import subprocess
from pathlib import Path

ESPERA = 45  # s: una orden de red que tarda más se da por perdida

_REPO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}$")
_URL = re.compile(r"^https://github\.com/([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9._-]{1,100}?)(?:\.git)?/?$")
_VERSION = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")


class ErrorGitHub(RuntimeError):
    pass


def url(repo, local=True):
    """`dueño/nombre` o una URL https de GitHub → URL para clonar. Con `local`, también vale una
    carpeta que exista (pruebas y copias propias). Cualquier otra cosa (ssh, file://, otros
    servidores, opciones de git) se rechaza."""
    repo = str(repo or "").strip()
    m = _URL.match(repo)
    if m:
        return f"https://github.com/{m.group(1)}/{m.group(2)}.git"
    if _REPO.match(repo) and not Path(repo).exists():
        return f"https://github.com/{repo}.git"
    if local and repo and not repo.startswith("-") and "://" not in repo and Path(repo).is_dir():
        return str(Path(repo).resolve())
    raise ErrorGitHub(f"No es un repositorio de GitHub válido: {repo[:80]!r}. Usa dueño/nombre o https://github.com/dueño/nombre.")


def nombre(repo):
    """El nombre corto del repositorio (para la carpeta donde se clona)."""
    u = url(repo)
    return re.sub(r"\.git$", "", u.replace("\\", "/").rstrip("/").split("/")[-1])


def pagina(repo):
    """La página web del repositorio, o None si es una carpeta local."""
    u = url(repo)
    return u[:-4] if u.startswith("https://") else None


def git(*args, cwd=None, espera=ESPERA, check=True):
    """git sin preguntas: si haría falta una contraseña, falla. Devuelve el proceso terminado.
    Los mensajes salen en inglés aunque el sistema esté en otro idioma: `explicar` y quien mira
    «rejected» o «couldn't find remote ref» leen el texto de git."""
    entorno = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GIT_OPTIONAL_LOCKS="0",
                   GIT_ASKPASS="", SSH_ASKPASS="", LC_ALL="C", LANGUAGE="C")
    try:
        r = subprocess.run(["git", *args], cwd=str(cwd) if cwd else None, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=espera, env=entorno, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise ErrorGitHub(f"git {args[0]} tardó más de {espera} s: sin red o GitHub no contesta.")
    except OSError as e:
        raise ErrorGitHub(f"No pude ejecutar git: {e}")
    if check and r.returncode != 0:
        raise ErrorGitHub(explicar(r.stderr or r.stdout))
    return r


def explicar(salida):
    """El error de git, en una frase que diga qué hacer."""
    s = (salida or "").strip()
    bajo = s.lower()
    if any(x in bajo for x in ("authentication failed", "could not read username", "terminal prompts disabled",
                               "repository not found", "permission denied", "403", "invalid username")):
        return ("GitHub no dio acceso: el repositorio es privado o no existe, y este equipo no tiene sesión con permiso. "
                "Inicia sesión con `gh auth login` (o pide acceso) y vuelve a intentarlo.")
    if any(x in bajo for x in ("could not resolve host", "unable to access", "failed to connect", "timed out")):
        return "No hay conexión con GitHub ahora mismo."
    return s.splitlines()[-1][:300] if s else "git falló sin decir por qué."


def version_tupla(texto):
    """'v1.2.3' o '1.2.3' → (1, 2, 3); None si no es una versión."""
    m = _VERSION.match(str(texto or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None


def etiquetas(repo, espera=20):
    """Las versiones publicadas en el repositorio, de menor a mayor: [((1, 2, 3), 'v1.2.3'), …]."""
    r = git("ls-remote", "--tags", "--refs", url(repo), espera=espera)
    vistas = {}
    for linea in r.stdout.splitlines():
        ref = linea.split("\t")[-1]
        if ref.startswith("refs/tags/"):
            v = version_tupla(ref[len("refs/tags/"):])
            if v:
                vistas[v] = ref[len("refs/tags/"):]
    return sorted(vistas.items())


def remoto(repo_local, nombre_remoto="origin"):
    """La URL del remoto de un repo local, o None."""
    r = git("remote", "get-url", nombre_remoto, cwd=repo_local, check=False, espera=15)
    return r.stdout.strip() or None if r.returncode == 0 else None


def remoto_github(repo_local):
    """`dueño/nombre` si el remoto origin del repo local es de GitHub; si no, None."""
    u = remoto(repo_local) or ""
    m = _URL.match(u) or re.match(r"^git@github\.com:([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9._-]{1,100}?)(?:\.git)?$", u)
    return f"{m.group(1)}/{m.group(2)}" if m else None


def estado_remoto(repo_local, rama):
    """Cuántos commits lleva la rama por delante y por detrás de su copia en origin, según lo
    último que se trajo (no pregunta a la red). None si origin no tiene esa rama."""
    r = git("rev-list", "--left-right", "--count", f"{rama}...refs/remotes/origin/{rama}", cwd=repo_local, check=False, espera=20)
    if r.returncode != 0:
        return None
    delante, detras = (int(x) for x in r.stdout.split())
    return {"delante": delante, "detras": detras}


def traer(repo_local, rama):
    """Trae lo nuevo de origin y avanza la rama si es un avance directo. Nunca fusiona ni pisa:
    si la rama local y la remota se separaron, lo dice y no toca nada."""
    git("fetch", "-q", "origin", cwd=repo_local, espera=180)
    e = estado_remoto(repo_local, rama)
    if e is None:
        return {"traidos": 0, "nota": f"origin todavía no tiene la rama {rama}."}
    if e["detras"] == 0:
        return {"traidos": 0, "nota": "ya estaba al día."}
    if e["delante"]:
        raise ErrorGitHub(f"{rama} y origin/{rama} se separaron ({e['delante']} commit(s) tuyos sin subir y {e['detras']} nuevos "
                          f"en GitHub): hay que fusionarlos a mano (git pull). No toqué nada.")
    r = git("merge", "-q", "--ff-only", f"refs/remotes/origin/{rama}", cwd=repo_local, check=False, espera=120)
    if r.returncode != 0:
        raise ErrorGitHub("No pude avanzar la rama: hay cambios sin guardar que lo impiden. " + (r.stderr or r.stdout).strip()[:200])
    return {"traidos": e["detras"], "nota": f"{e['detras']} commit(s) nuevos."}


def subir(repo_local, rama):
    """Sube la rama a origin. Nunca fuerza: si GitHub tiene commits que aquí faltan, lo dice."""
    r = git("push", "-u", "origin", f"refs/heads/{rama}:refs/heads/{rama}", cwd=repo_local, check=False, espera=300)
    if r.returncode != 0:
        salida = (r.stderr or r.stdout)
        if "rejected" in salida or "non-fast-forward" in salida or "fetch first" in salida:
            raise ErrorGitHub("GitHub tiene commits que aquí faltan: trae primero ([traer]) y vuelve a subir.")
        raise ErrorGitHub(explicar(salida))
    return {"ok": True}


def clonar(repo, destino, superficial=False):
    """Clona en `destino`, que no debe existir o debe estar vacío."""
    destino = Path(destino)
    if destino.exists() and any(destino.iterdir()):
        raise ErrorGitHub(f"{destino} ya existe y no está vacía.")
    destino.parent.mkdir(parents=True, exist_ok=True)
    extra = ["--depth", "1"] if superficial else []
    git("clone", "-q", *extra, "--", url(repo), str(destino), espera=300)
    return destino
