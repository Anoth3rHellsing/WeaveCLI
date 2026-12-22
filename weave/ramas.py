"""Ramas paralelas con git worktree: cada tarea trabaja aparte y `main` solo
cambia cuando el usuario da el visto bueno.

Disposición en disco:  <padre del repo>/.weave-ramas/t<id>/<nombre del repo>
La carpeta final se llama igual que el repo para que el proyecto se reconozca
(ver proyecto.carpeta_principal).
"""

import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

RAMA_PREFIJO = "weave/t"
CARPETA = ".weave-ramas"


class ErrorGit(RuntimeError):
    pass


def _orden_corta(args, largo=70):
    """La orden de git para un mensaje de error: sin las decenas de exclusiones de `add`."""
    texto = " ".join(str(a) for a in args[:4])
    if len(args) > 4 or len(texto) > largo:
        texto = texto[:largo].rstrip() + " …"
    return texto


def git(*args, cwd, check=True, timeout=120):
    # GIT_OPTIONAL_LOCKS=0: las lecturas (status, diff) no toman index.lock. El panel las
    # lanza cada segundo; un candado suyo huérfano impediría guardar la rama. add y commit
    # siguen tomando el suyo, que es obligatorio.
    # core.quotepath=false: sin él, git escribe «pel\303\255cula.html» y esas rutas no se encuentran en disco
    r = subprocess.run(["git", "-c", "core.quotepath=false", *args], cwd=str(cwd), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout,
                       env=dict(os.environ, GIT_OPTIONAL_LOCKS="0"))
    if check and r.returncode != 0:
        raise ErrorGit(f"git {_orden_corta(args)}: {(r.stderr or r.stdout).strip()}")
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


GITIGNORE_BASE = """# Creado por Weave al dar de alta el proyecto. Ajústalo a tu gusto.
__pycache__/
*.py[cod]
.pytest_cache/
.mypy_cache/
.ruff_cache/
.venv/
venv/
node_modules/
.env
.env.*
*.key
*.pem
.DS_Store
Thumbs.db
.weave-ramas/
"""


def identidad_por_defecto():
    """(nombre, email) para repos nuevos: la del repo de Weave, la global de git o la de Weave."""
    raiz_weave = Path(__file__).resolve().parent.parent
    for cwd in (raiz_weave, Path.home()):
        n = git("config", "user.name", cwd=cwd, check=False).stdout.strip()
        e = git("config", "user.email", cwd=cwd, check=False).stdout.strip()
        if n and e:
            return n, e
    return "Weave", "weave@localhost"


def tiene_identidad(repo):
    return bool(git("config", "user.name", cwd=repo, check=False).stdout.strip()
                and git("config", "user.email", cwd=repo, check=False).stdout.strip())


def preparar_repo(ruta, crear=False, identidad=None):
    """Deja una carpeta lista para Weave, haciendo solo lo que falte:
    crearla, git init (rama main), identidad local de git, un .gitignore básico
    y el commit inicial. Devuelve (raíz del repo, lista de pasos hechos).

    Nunca trabaja sobre un repo que ENVUELVE a la carpeta: si la carpeta está
    dentro de otro repo sin ser su raíz, recibe un repo propio y el de fuera no
    se toca. (Caso real: una carpeta personal que es un repo git; usarlo metería
    toda la carpeta personal en el proyecto.)"""
    ruta = Path(ruta).expanduser()
    pasos = []
    if not ruta.exists():
        if not crear:
            raise ErrorGit(f"La carpeta '{ruta}' no existe.")
        ruta.mkdir(parents=True)
        pasos.append(f"Carpeta creada: {ruta}")
    if not ruta.is_dir():
        raise ErrorGit(f"'{ruta}' no es una carpeta.")
    ruta = ruta.resolve()
    if ruta == Path.home().resolve() or ruta.parent == ruta:
        raise ErrorGit("Elige la carpeta de un proyecto, no tu carpeta personal ni la raíz de una unidad.")
    if es_repo(ruta) and raiz(ruta).resolve() == ruta:
        pass  # ya es un repo y esta es su raíz: se usa tal cual
    else:
        fuera = raiz(ruta) if es_repo(ruta) else None
        git("init", "-q", "-b", "main", cwd=ruta)
        pasos.append("Repositorio git creado (rama main)." + (
            f" La carpeta estaba dentro del repo {fuera}; ese repo no se toca." if fuera else ""))
    if not tiene_identidad(ruta):
        n, e = identidad or identidad_por_defecto()
        git("config", "user.name", n, cwd=ruta)
        git("config", "user.email", e, cwd=ruta)
        pasos.append(f"Identidad de git del repo: {n} <{e}>.")
    if not tiene_commits(ruta):
        n_archivos = _contar_archivos(ruta, MAX_ARCHIVOS_INICIAL + 1)
        if n_archivos > MAX_ARCHIVOS_INICIAL:
            raise ErrorGit(f"La carpeta tiene más de {MAX_ARCHIVOS_INICIAL} archivos (sin contar cachés ni entornos): "
                           "no parece la carpeta de un proyecto. Elige una más concreta, o haz tú el primer commit.")
        if not (ruta / ".gitignore").exists():
            (ruta / ".gitignore").write_text(GITIGNORE_BASE, encoding="utf-8")
            pasos.append(".gitignore básico creado (cachés, entornos, .env y claves).")
        git("add", "-A", "--", ".", *EXCLUSIONES_ADD, cwd=ruta)
        n = len(git("diff", "--cached", "--name-only", cwd=ruta).stdout.splitlines())
        git("commit", "-q", "--allow-empty", "-m", "Inicio del proyecto (alta en Weave)", cwd=ruta)
        pasos.append(f"Commit inicial con {n} archivo(s)." if n else "Commit inicial vacío (la carpeta no tenía archivos).")
    return ruta, pasos


MAX_ARCHIVOS_INICIAL = 5000


def _contar_archivos(ruta, tope):
    """Cuántos archivos hay (sin .git, cachés ni entornos), parando en `tope`."""
    n = 0
    for base, dirs, archivos in os.walk(ruta):
        dirs[:] = [d for d in dirs if d != ".git" and d not in _CACHES]
        n += len(archivos)
        if n >= tope:
            return n
    return n


def detectar_tests(ruta):
    """Comando de tests probable según lo que haya en la carpeta, o None."""
    ruta = Path(ruta)
    hay = lambda *n: any((ruta / x).exists() for x in n)
    pkg = ruta / "package.json"
    if pkg.is_file():
        try:
            import json
            if (json.loads(pkg.read_text(encoding="utf-8")).get("scripts") or {}).get("test"):
                return "npm test"
        except (ValueError, OSError):
            pass
    if hay("Cargo.toml"):
        return "cargo test"
    if hay("go.mod"):
        return "go test ./..."
    if hay("pytest.ini", "conftest.py") or "pytest" in _leer(ruta / "pyproject.toml") + _leer(ruta / "setup.cfg"):
        return "python -m pytest"
    if list(ruta.glob("test_*.py")) or list(ruta.glob("*_test.py")) or list(ruta.glob("tests/test_*.py")):
        return "python -m unittest discover -s tests -t ." if (ruta / "tests").is_dir() and not list(ruta.glob("test_*.py")) \
            else "python -m unittest"
    return None


def _leer(p):
    try:
        return p.read_text(encoding="utf-8", errors="replace") if p.is_file() else ""
    except OSError:
        return ""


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


EDAD_CANDADO = 30    # s: un index.lock más viejo es de un git que murió
ESPERA_CANDADO = 10  # s que se espera a uno reciente (otro git trabajando de verdad)


def candado_viejo(ruta, edad=None, espera=None):
    """Quita el index.lock del worktree si es de un git que murió.

    Un git que muere a medias deja `index.lock` y desde entonces ningún `git add` funciona
    (caso real: la tarea 8 perdió tres vueltas así). Si tiene más de `edad` segundos se
    borra y se devuelve un aviso para el usuario. Si es reciente, se espera hasta `espera`
    segundos a que su dueño termine. Devuelve None si no había candado; ErrorGit si sigue ahí."""
    edad = EDAD_CANDADO if edad is None else edad
    espera = ESPERA_CANDADO if espera is None else espera
    candado = Path(git("rev-parse", "--absolute-git-dir", cwd=ruta).stdout.strip()) / "index.lock"
    fin = time.monotonic() + espera
    while True:
        try:
            mtime = candado.stat().st_mtime
        except FileNotFoundError:
            return None
        if time.time() - mtime > edad:
            hora = time.strftime("%H:%M:%S", time.localtime(mtime))
            try:
                candado.unlink()
            except FileNotFoundError:
                return None
            except OSError as e:  # en Windows no se puede borrar si un git vivo lo tiene abierto
                raise ErrorGit(f"El candado de git ({candado}) está en uso por otro programa: {e}")
            return f"Había un candado de git viejo (index.lock de las {hora}) que impedía guardar; lo quité."
        if time.monotonic() >= fin:
            raise ErrorGit("Otro git está usando esta rama ahora mismo (index.lock reciente). Prueba de nuevo "
                           "en unos segundos.")
        time.sleep(0.25)


def guardar(ruta, mensaje, autor=None, incluir_ignorados=True, avisos=None):
    """Commit de TODO lo que cambió en el worktree, también lo que git ignora
    (builds, ejecutables…) salvo cachés, secretos e intermedios de compilación: todo
    lo que hace una tarea tiene que poder llegar a main con el merge. Devuelve el
    hash o None si no hubo cambios.

    Si un index.lock huérfano lo impide, lo quita y reintenta una vez; el aviso para el
    usuario se añade a la lista `avisos` si se pasa."""
    try:
        return _guardar(ruta, mensaje, autor, incluir_ignorados)
    except ErrorGit as e:
        if "index.lock" not in str(e):
            raise
    aviso = candado_viejo(ruta)
    if aviso and avisos is not None:
        avisos.append(aviso)
    return _guardar(ruta, mensaje, autor, incluir_ignorados)


def _guardar(ruta, mensaje, autor, incluir_ignorados):
    # -A, pero nunca cachés ni secretos AUNQUE no estén en .gitignore (un repo sin
    # .gitignore metería __pycache__ o un .env en main)
    git("add", "-A", "--", ".", *EXCLUSIONES_ADD, cwd=ruta)
    if incluir_ignorados:
        rutas = [r for r, _ in ignorados(ruta, limite=5000)]
        for i in range(0, len(rutas), 100):  # por tandas: la línea de comandos de Windows es corta
            git("add", "-f", "--", *rutas[i:i + 100], cwd=ruta)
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


def lineas_cambiadas(repo, rama, base):
    """(añadidas, quitadas) de la rama respecto a su base."""
    salida = git("diff", "--numstat", f"{base}...{rama}", cwd=repo, check=False).stdout
    mas = menos = 0
    for linea in salida.splitlines():
        a, b, *_ = linea.split("\t") + ["", ""]
        mas += int(a) if a.isdigit() else 0  # '-' en binarios
        menos += int(b) if b.isdigit() else 0
    return mas, menos


MAX_ARCHIVO = 200_000


def ultimo_cambiado(ruta, base=None):
    """Ruta relativa del archivo cambiado más recientemente en la carpeta: lo que
    git status ve sin guardar y, si se da `base`, lo que la rama ya cambió respecto
    a ella (tras guardar la vuelta, status queda limpio). Sin cachés ni secretos.
    Sirve para el editor del cliente sin importar con qué herramienta escribió el agente."""
    ruta = Path(ruta)
    rels = []
    for linea in git("status", "--porcelain", "--untracked-files=all", cwd=ruta, check=False).stdout.splitlines():
        rel = linea[3:].strip().strip('"')
        rels.append(rel.split(" -> ", 1)[1] if " -> " in rel else rel)
    if base:
        rels += git("diff", "--name-only", f"{base}...HEAD", cwd=ruta, check=False).stdout.splitlines()
    mejor, mejor_t = None, -1.0
    for rel in rels:
        rel = rel.strip().strip('"')
        p = ruta / rel
        if not p.is_file():
            continue
        r = Path(rel)
        if any(x in _CACHES for x in r.parts) or _SECRETO.search(r.as_posix()):
            continue
        t = p.stat().st_mtime
        if t > mejor_t:
            mejor, mejor_t = r.as_posix(), t
    return mejor


def leer_archivo(base, ruta):
    """Contenido de un archivo DENTRO de `base` (la carpeta de la tarea o el repo).
    Rechaza rutas que salgan de ahí y .git. Devuelve dict con ruta relativa y texto."""
    base = Path(base).resolve()
    p = Path(ruta)
    p = (p if p.is_absolute() else base / p).resolve()
    if not p.is_relative_to(base) or any(x.lower() == ".git" for x in p.relative_to(base).parts):  # .GIT en macOS y Windows
        raise ErrorGit("Ese archivo está fuera de la carpeta de la tarea.")
    if not p.is_file():
        raise ErrorGit("El archivo ya no existe.")
    with open(p, "rb") as f:   # solo lo que se va a enseñar: un log de cientos de MB no pasa entero por la memoria
        datos = f.read(MAX_ARCHIVO + 1)
    peso = p.stat().st_size
    if b"\x00" in datos[:8000]:
        return {"ruta": p.relative_to(base).as_posix(), "binario": True, "texto": "", "bytes": peso}
    return {"ruta": p.relative_to(base).as_posix(), "binario": False, "bytes": peso,
            "texto": datos[:MAX_ARCHIVO].decode("utf-8", "replace"), "recortado": len(datos) > MAX_ARCHIVO}


def commits(repo, rama, base):
    return git("log", "--format=%h %s", f"{base}..{rama}", cwd=repo).stdout.strip().splitlines()


def fusionar(repo, rama, base, mensaje):
    """Merge --no-ff de la rama en `base` (aunque el cambio sea mínimo o no haya
    ninguno). Solo exige que el repo esté en `base`; si `base` tiene cambios sin
    guardar, git decide: solo se niega si el merge los pisaría.
    Devuelve (ok, texto). Si hay conflicto, se aborta y el repo queda como estaba."""
    actual = rama_actual(repo)
    if actual != base:
        return False, f"El repo está en '{actual}', no en '{base}'. Cámbialo a '{base}' y vuelve a intentarlo."
    r = git("merge", "--no-ff", "-m", mensaje, rama, cwd=repo, check=False)
    if r.returncode != 0:
        salida = (r.stdout + r.stderr).strip()
        if "would be overwritten" in salida or "sobrescrit" in salida:
            return False, (f"'{base}' tiene cambios sin guardar en archivos que la tarea también toca; "
                           "guárdalos o descártalos y vuelve a intentarlo.\n" + salida)
        git("merge", "--abort", cwd=repo, check=False)
        return False, "Conflicto al fusionar; se deshizo el merge.\n" + salida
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
            if sys.version_info >= (3, 12):
                shutil.rmtree(ruta, onexc=quitar_lectura)
            else:  # macOS trae a veces un Python anterior
                shutil.rmtree(ruta, onerror=quitar_lectura)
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
# Lo que NUNCA se mete a la fuerza: secretos (regla de AGENTS.md) y archivos enormes.
# con «secret…» o «credentials…» delante, estas extensiones son datos (claves, tokens), no código
_DATOS_SECRETOS = ("json", "txt", "yml", "yaml", "ini", "cfg", "toml", "env", "csv", "xml", "properties")
_SECRETO = re.compile(r"(^|/)(\.env(\..*)?|.*\.(key|pem|p12|pfx)|id_(rsa|ed25519|ecdsa)(\.pub)?|"
                      r"credentials(\..*)?|secrets?(\..*)?|"
                      r"(credentials|secret)[^/]*\.(" + "|".join(_DATOS_SECRETOS) + r"))$", re.IGNORECASE)
MAX_BYTES_FORZADO = 50 * 1024 * 1024
# Intermedios de compilación: se regeneran solos y no son el entregable. El ejecutable
# final (dist/App.exe, target/release/…) sí va a la rama; esto no. Caso real: la tarea 6
# metió en su rama unas 9.900 líneas y 38 MB del directorio de trabajo de PyInstaller.
# Solo lo inequívoco: .obj (modelos 3D), .pdb (proteínas) o una carpeta obj/ pueden ser de verdad.
_INTERMEDIOS_DIRS = ("CMakeFiles", "localpycs", ".gradle")
_INTERMEDIOS_EXT = (".o", ".ilk", ".idb", ".iobj", ".ipdb", ".tlog", ".pch")
# PyInstaller: su directorio de trabajo es build/<nombre>/ con estos archivos.
_PYINSTALLER = re.compile(r"(^|/)build/.+/([^/]+\.(toc|pyz|pkg)|base_library\.zip|xref-[^/]*\.html|warn-[^/]*\.txt)$")


def intermedio(rel):
    """True si la ruta relativa es un intermedio de compilación (no va a la rama)."""
    r = Path(rel)
    return (any(p in _INTERMEDIOS_DIRS for p in r.parts[:-1]) or r.suffix.lower() in _INTERMEDIOS_EXT
            or bool(_PYINSTALLER.search(r.as_posix())))


# Lo mismo como pathspecs de git, para `git add -A`.
EXCLUSIONES_ADD = [f":(exclude,glob)**/{c}/**" for c in _CACHES] + [
    ":(exclude,glob)**/*.pyc", ":(exclude,glob)**/*.pyo",
    ":(exclude,glob)**/.env", ":(exclude,glob)**/.env.*", ":(exclude,glob)**/*.key", ":(exclude,glob)**/*.pem",
    ":(exclude,glob)**/*.p12", ":(exclude,glob)**/*.pfx", ":(exclude,glob)**/id_rsa*", ":(exclude,glob)**/id_ed25519*",
    ":(exclude,glob)**/id_ecdsa*"] + [
    # «secret*» y «credentials*» a secas dejaban fuera de la rama, sin avisar, código como
    # secretaria.py o credentials_form.tsx (y se perdía al borrar la carpeta de la tarea). Se quedan
    # fuera los nombres exactos de _SECRETO y, con cualquier cola, solo los archivos de datos.
    f":(exclude,glob)**/{n}{cola}" for n in ("credentials", "secret", "secrets") for cola in ("", ".*")] + [
    f":(exclude,glob)**/{n}*.{e}" for n in ("credentials", "secret") for e in _DATOS_SECRETOS] + [
    f":(exclude,glob)**/{d}/**" for d in _INTERMEDIOS_DIRS] + [
    f":(exclude,glob)**/*{e}" for e in _INTERMEDIOS_EXT] + [
    f":(exclude,glob)**/build/**/{n}" for n in ("*.toc", "*.pyz", "*.pkg", "base_library.zip", "xref-*.html",
                                                 "warn-*.txt")]


def ignorados(ruta, limite=500):
    """Archivos de la carpeta que git ignora y no sigue (p. ej. un dist/app.exe).
    guardar() los mete en la rama a la fuerza para que el merge los lleve a main.
    Sin cachés. [(ruta relativa, bytes)]"""
    ruta = Path(ruta)
    salida = git("status", "--porcelain", "--ignored", "--untracked-files=all", cwd=ruta, check=False).stdout
    archivos = []
    for linea in salida.splitlines():
        if not linea.startswith("!! "):
            continue
        rel = linea[3:].strip().strip('"')
        if any(parte in _CACHES for parte in Path(rel).parts):
            continue  # node_modules/, .venv/…: decenas de miles de archivos que se recorrían para descartarlos uno a uno
        p = ruta / rel
        candidatos = [p] if p.is_file() else (sorted(x for x in p.rglob("*") if x.is_file()) if p.is_dir() else [])
        for f in candidatos:
            r = f.relative_to(ruta)
            if any(parte in _CACHES for parte in r.parts) or r.suffix in (".pyc", ".pyo") or intermedio(r):
                continue
            if _SECRETO.search(r.as_posix()):
                continue
            tam = f.stat().st_size
            if tam > MAX_BYTES_FORZADO:
                continue
            archivos.append((r.as_posix(), tam))
            if len(archivos) >= limite:
                return archivos
    return archivos


_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


def sin_ansi(texto):
    return _ANSI.sub("", texto or "")


def _matar_arbol(proc):
    """Mata un proceso y todo lo que lanzó. Con `shell=True`, matar solo la shell deja vivos los tests."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=20)
        else:
            os.killpg(proc.pid, signal.SIGKILL)   # tiene grupo propio (start_new_session)
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        proc.kill()
    except OSError:
        pass


def correr_tests(ruta, comando, timeout=600):
    """(ok, salida recortada) de correr el comando de tests del proyecto en el worktree.
    Sin colores: Python 3.15 colorea unittest y en la interfaz se vería basura."""
    entorno = dict(os.environ, NO_COLOR="1", PYTHON_COLORS="0", FORCE_COLOR="0", TERM="dumb")
    proc = subprocess.Popen(comando, cwd=str(ruta), shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", env=entorno,
                            start_new_session=os.name != "nt")
    try:
        fuera, errores = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _matar_arbol(proc)
        try:
            proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:   # algo se escapó del grupo con la salida abierta: no se espera más
            pass
        return False, f"Los tests pasaron de {timeout} s y se cortaron."
    except BaseException:
        _matar_arbol(proc)
        raise
    salida = sin_ansi(fuera + "\n" + errores).strip()
    return proc.returncode == 0, salida[-12000:]
