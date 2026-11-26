"""Actualizaciones de Weave desde GitHub.

Cada release es una etiqueta `vX.Y.Z` del repositorio (`weave/version.py`). El cliente mira
cada pocas horas qué etiquetas hay (`git ls-remote`, sin API ni tokens) y, si hay una versión
mayor que la suya, lo dice. Actualizar es traer esa etiqueta y fusionarla en `main`: si esta
copia no tiene cambios propios, es un avance directo; si los tiene (mejoras del núcleo hechas
aquí), un merge normal, que se deshace solo si choca.

Nunca se actualiza con tareas trabajando, con cambios sin guardar ni fuera de `main`.
"""

import json
import threading
import time
from pathlib import Path

from weave import github as _github
from weave import ramas as _ramas
from weave import version as _version

RAIZ = Path(__file__).resolve().parent.parent
CADA = 6 * 3600        # s entre comprobaciones
CADA_SI_FALLA = 900    # s: sin red o sin acceso se reintenta antes, pero no en cada petición
_cerrojo = threading.Lock()
_en_curso = set()


def version_local(raiz=RAIZ):
    """La versión del código que hay en la carpeta (no la del proceso, que puede ser más vieja)."""
    try:
        texto = (Path(raiz) / "weave" / "version.py").read_text(encoding="utf-8")
        for linea in texto.splitlines():
            if linea.startswith("VERSION"):
                return linea.split("=", 1)[1].strip().strip("\"'")
    except OSError:
        pass
    return _version.VERSION


def _ruta_cache(raiz):
    return Path(raiz) / "data" / "actualizacion.json"


def _leer_cache(raiz):
    try:
        d = json.loads(_ruta_cache(raiz).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def comprobar(raiz=RAIZ, repo=None, ahora=None):
    """Pregunta a GitHub y guarda el resultado. Nunca lanza: un fallo queda en "error"."""
    repo = repo or _version.REPO
    d = {"comprobado": ahora if ahora is not None else time.time(), "repo": repo, "ultima": None, "error": None}
    try:
        tags = _github.etiquetas(repo)
        d["ultima"] = ".".join(str(x) for x in tags[-1][0]) if tags else None
    except _github.ErrorGitHub as e:
        d["error"] = str(e)
    try:
        ruta = _ruta_cache(raiz)
        ruta.parent.mkdir(parents=True, exist_ok=True)
        tmp = ruta.with_suffix(".tmp")
        tmp.write_text(json.dumps(d), encoding="utf-8")
        tmp.replace(ruta)
    except OSError:
        pass
    return d


def estado(raiz=RAIZ, repo=None, ahora=None, forzar=False, en_segundo_plano=True):
    """Lo que sabe el cliente: versión propia, última publicada y si hay que actualizar.
    No espera a la red salvo con `forzar`: devuelve lo guardado y, si está viejo, lo refresca
    en otro hilo para la próxima vez."""
    repo = repo or _version.REPO
    ahora = ahora if ahora is not None else time.time()
    d = _leer_cache(raiz)
    if d.get("repo") != repo:
        d = {}
    edad = ahora - (d.get("comprobado") or 0)
    viejo = edad > (CADA_SI_FALLA if d.get("error") else CADA)
    if forzar:
        d = comprobar(raiz, repo, ahora)
    elif viejo and en_segundo_plano:
        clave = str(raiz)
        with _cerrojo:
            lanzar = clave not in _en_curso
            _en_curso.add(clave)
        if lanzar:
            def tarea():
                try:
                    comprobar(raiz, repo)
                finally:
                    with _cerrojo:
                        _en_curso.discard(clave)
            threading.Thread(target=tarea, daemon=True, name="weave-actualizacion").start()
    local = version_local(raiz)
    vl, vu = _github.version_tupla(local), _github.version_tupla(d.get("ultima"))
    return {"local": local, "ultima": d.get("ultima"), "hay": bool(vl and vu and vu > vl),
            "comprobado": d.get("comprobado"), "error": d.get("error"), "repo": repo,
            "pagina": _github.pagina(repo) if not d.get("error") else None,
            "con_git": _ramas.es_repo(raiz) and Path(_ramas.raiz(raiz)).resolve() == Path(raiz).resolve()}


def aplicar(raiz=RAIZ, repo=None, base="main"):
    """Trae la última versión publicada y la fusiona en `base`. Devuelve {"de", "a", "como"}.
    Lanza ErrorGit o ErrorGitHub con un texto que dice qué hacer; si algo choca, lo deja como estaba."""
    repo = repo or _version.REPO
    raiz = Path(raiz)
    if not (_ramas.es_repo(raiz) and Path(_ramas.raiz(raiz)).resolve() == raiz.resolve()):
        raise _ramas.ErrorGit("Esta copia de Weave no es un repositorio git: no se puede actualizar sola. "
                              "Descarga el paquete nuevo o repite el instalador con -PrepararRepos.")
    actual = _ramas.rama_actual(raiz)
    if actual != base:
        raise _ramas.ErrorGit(f"Weave está en la rama '{actual}', no en '{base}': cámbiala y vuelve a intentarlo.")
    if _ramas.git("status", "--porcelain", "--untracked-files=no", cwd=raiz).stdout.strip():
        raise _ramas.ErrorGit("Hay cambios sin guardar en la carpeta de Weave: guárdalos o descártalos antes de actualizar.")
    tags = _github.etiquetas(repo)
    if not tags:
        raise _ramas.ErrorGit("El repositorio no tiene ninguna versión publicada todavía.")
    tupla, tag = tags[-1]
    antes = version_local(raiz)
    if (_github.version_tupla(antes) or (0, 0, 0)) >= tupla:
        return {"de": antes, "a": antes, "como": "al día"}
    _github.git("fetch", "-q", "--no-tags", _github.url(repo), f"+refs/tags/{tag}:refs/tags/{tag}", cwd=raiz, espera=180)
    if _ramas.git("merge-base", "HEAD", tag, cwd=raiz, check=False).returncode != 0:
        raise _ramas.ErrorGit("Esta copia no comparte historial con el repositorio (vino de un paquete): no se puede "
                              f"fusionar la versión {tag[1:]}. Instala el paquete nuevo en otra carpeta o clona el repositorio.")
    if _ramas.git("merge", "--ff-only", tag, cwd=raiz, check=False).returncode == 0:
        como = "avance directo"
    else:  # esta copia tiene commits propios (mejoras del núcleo): merge de verdad
        r = _ramas.git("merge", "--no-edit", "-m", f"Actualiza Weave a {tag[1:]}", tag, cwd=raiz, check=False)
        if r.returncode != 0:
            _ramas.git("merge", "--abort", cwd=raiz, check=False)
            raise _ramas.ErrorGit(f"La versión {tag[1:]} choca con cambios propios de esta copia; no se tocó nada. "
                                  "Hay que fusionarla a mano: git merge " + tag)
        como = "merge con tus cambios"
    comprobar(raiz, repo)
    return {"de": antes, "a": version_local(raiz), "como": como}
