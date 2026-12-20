"""Publica una versión de Weave en GitHub: código, etiqueta y release con el paquete.

    python instalar/publicar.py 0.2.0                  sube main, crea v0.2.0 y su release
    python instalar/publicar.py 0.2.0 --notas "…"      con esas notas (si no, los commits desde la anterior)
    python instalar/publicar.py 0.2.0 --simular        dice lo que haría, sin tocar nada
    python instalar/publicar.py --subir                solo sube main, sin versión nueva

Qué hace, en orden: comprueba que estás en main y sin cambios sueltos, pasa los tests
(--sin-tests los salta), revisa TODO el historial que va a subir en busca de claves, pone la
versión en weave/version.py (un commit), arma el paquete (instalar/empaquetar.py), crea la
etiqueta vX.Y.Z, lo sube todo y crea la release en GitHub con el ZIP adjunto (con `gh`).

Los clientes detectan la versión nueva por la etiqueta (weave/actualizar.py). Si algo falla
antes de subir, no queda nada a medias en GitHub.

Con la release creada, el flujo «Instaladores» de GitHub Actions le adjunta solo los
instaladores nativos (.exe, .dmg, .deb y paquete de Arch) hechos con ese mismo ZIP.
"""

import argparse
import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
from weave import github as _github  # noqa: E402
from weave import version as _version  # noqa: E402

_spec = importlib.util.spec_from_file_location("empaquetar", Path(__file__).resolve().parent / "empaquetar.py")
empaquetar = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(empaquetar)


class ErrorPublicar(Exception):
    pass


def git(*args, repo=RAIZ, check=True):
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and r.returncode != 0:
        raise ErrorPublicar(f"git {' '.join(args[:2])}: {(r.stderr or r.stdout).strip()[:400]}")
    return r.stdout.strip()


def revisar_historial(repo, ruta_env, entorno=None):
    """Cada versión de cada archivo de todo lo que se va a subir, con las reglas del paquete.
    Devuelve los errores (nunca un valor secreto)."""
    objetos = {}
    for linea in git("rev-list", "--objects", "HEAD", repo=repo).splitlines():
        h, _, ruta = linea.partition(" ")
        if ruta:
            objetos.setdefault(h, ruta)
    tipos = subprocess.run(["git", "-C", str(repo), "cat-file", "--batch-check"], input="\n".join(objetos).encode(),
                           capture_output=True, check=True).stdout.decode().splitlines()
    archivos, con_nombre = {}, set()
    for t in tipos:
        h, tipo, _ = t.split()
        if tipo != "blob":
            continue
        if empaquetar.NOMBRES_PROHIBIDOS.search(objetos[h]):
            con_nombre.add(objetos[h])
        archivos[f"{objetos[h]} (commit antiguo {h[:7]})"] = subprocess.run(
            ["git", "-C", str(repo), "cat-file", "blob", h], capture_output=True, check=True).stdout
    secretos = empaquetar.secretos_de(ruta_env, entorno) if ruta_env else []
    errores, _ = empaquetar.revisar(archivos, secretos)
    errores = [e for e in errores if "nombre de secreto" not in e]
    return errores + [f"{n}: archivo con nombre de secreto o de base de datos en el historial" for n in sorted(con_nombre)]


def poner_version(repo, version):
    """Escribe la versión en weave/version.py. Devuelve True si cambió."""
    p = Path(repo) / "weave" / "version.py"
    crudo = p.read_bytes()
    nuevo, n = re.subn(rb'(?m)^VERSION = "[^"]*"', b'VERSION = "%s"' % version.encode(), crudo)
    if n != 1:
        raise ErrorPublicar("No encuentro la línea VERSION en weave/version.py.")
    if nuevo != crudo:
        p.write_bytes(nuevo)
    return nuevo != crudo


def notas_desde(repo, anterior):
    rango = [f"{anterior}..HEAD"] if anterior else ["HEAD"]
    lineas = [l for l in git("log", "--no-merges", "--format=- %s", "-n", "60", *rango, repo=repo).splitlines()
              if not l.startswith("- Versión ")]
    return "\n".join(lineas[:40]) or "- Sin cambios anotados."


def publicar(version=None, notas=None, repo=RAIZ, destino=None, simular=False, sin_tests=False, solo_subir=False,
             ruta_env=None, entorno=None, modulos=None, con_gh=True, decir=print):
    """Devuelve un resumen. `destino`: repositorio remoto (por defecto, el de weave/version.py)."""
    destino = _github.url(destino or _version.REPO)
    if git("rev-parse", "--abbrev-ref", "HEAD", repo=repo) != "main":
        raise ErrorPublicar("Publica desde main.")
    if git("status", "--porcelain", "--untracked-files=no", repo=repo):
        raise ErrorPublicar("Hay cambios sin commit: guárdalos antes de publicar.")
    tag = None
    if not solo_subir:
        v = _github.version_tupla(version)
        if not v:
            raise ErrorPublicar("Di la versión como X.Y.Z (por ejemplo 0.2.0).")
        version = ".".join(str(x) for x in v)
        tag = "v" + version
        publicadas = _github.etiquetas(destino)
        if any(t == tag for _, t in publicadas) or git("tag", "--list", tag, repo=repo):
            raise ErrorPublicar(f"La versión {version} ya existe.")
        if publicadas and publicadas[-1][0] >= v:
            raise ErrorPublicar(f"La última publicada es {publicadas[-1][1][1:]}: la nueva tiene que ser mayor.")
    if not sin_tests:
        decir("Pasando los tests (unos minutos)…")
        r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "."], cwd=str(repo),
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            raise ErrorPublicar("Los tests fallan: no se publica.\n" + (r.stderr or r.stdout)[-1500:])
    decir("Revisando el historial entero en busca de claves…")
    errores = revisar_historial(repo, ruta_env, entorno)
    if errores:
        raise ErrorPublicar("El historial lleva algo que no debe salir; no se subió nada:\n  - " + "\n  - ".join(errores[:20]))
    resumen = {"destino": destino, "version": version, "tag": tag, "simulado": simular, "zip": None, "release": None}
    if simular:
        decir(f"[simular] subir main a {destino}" + (f", crear {tag} y su release con el paquete" if tag else ""))
        return resumen
    if tag:
        anterior = git("describe", "--tags", "--abbrev=0", "--match", "v*", repo=repo, check=False) or None
        notas = (notas or "").strip() or notas_desde(repo, anterior)
        if poner_version(repo, version):
            git("add", "weave/version.py", repo=repo)
            git("commit", "-q", "-m", f"Versión {version}", repo=repo)
        zip_ = Path(repo) / "dist" / f"Weave-{version}.zip"
        r = empaquetar.armar(zip_, repo, modulos, False, ruta_env, (), entorno)
        resumen["zip"] = r["salida"]
        git("tag", "-a", tag, "-m", f"Weave {version}\n\n{notas}", repo=repo)
    decir(f"Subiendo a {destino}…")
    refs = ["main"] + ([tag] if tag else [])
    donde, extra = destino, []
    if destino.startswith("https://"):  # que el repo local recuerde su remoto: `git pull` y `git push` a secas
        if _github.remoto(repo) is None:
            git("remote", "add", "origin", destino, repo=repo)
        if _github.remoto(repo) == destino:
            donde, extra = "origin", ["-u"]
    try:
        _github.git("push", *extra, donde, *[f"refs/{'tags' if x == tag else 'heads'}/{x}" for x in refs], cwd=repo, espera=300)
    except _github.ErrorGitHub:
        if tag:
            git("tag", "-d", tag, repo=repo, check=False)  # la etiqueta no llegó: que no quede solo aquí
        raise
    if tag and con_gh and destino.startswith("https://"):
        dueño_repo = destino[len("https://github.com/"):-4]
        g = subprocess.run(["gh", "release", "create", tag, str(resumen["zip"]), "--repo", dueño_repo, "--title",
                            f"Weave {version}", "--notes", notas], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if g.returncode != 0:
            decir(f"Aviso: el código y la etiqueta están subidos, pero no pude crear la release: {(g.stderr or g.stdout).strip()[:300]}")
        else:
            resumen["release"] = g.stdout.strip().splitlines()[-1] if g.stdout.strip() else True
    return resumen


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("version", nargs="?", help="X.Y.Z")
    p.add_argument("--notas", help="texto de la release (por defecto, los commits desde la anterior)")
    p.add_argument("--subir", action="store_true", help="solo subir main, sin versión nueva")
    p.add_argument("--simular", action="store_true")
    p.add_argument("--sin-tests", action="store_true")
    a = p.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    if not a.version and not a.subir:
        p.error("di la versión (X.Y.Z) o usa --subir")
    hermes = Path(os.environ.get("HERMES_HOME") or (Path(os.environ["LOCALAPPDATA"]) / "hermes" if os.name == "nt" and os.environ.get("LOCALAPPDATA")
                                                    else Path.home() / ".hermes"))
    modulos = Path(os.environ.get("WEAVE_MODULOS") or (RAIZ.parent / "Weave-modulos"))
    try:
        r = publicar(a.version, a.notas, simular=a.simular, sin_tests=a.sin_tests, solo_subir=a.subir,
                     ruta_env=hermes / ".env", modulos=modulos if (modulos / ".weave-modulos").exists() else None)
    except (ErrorPublicar, _github.ErrorGitHub, empaquetar.ErrorPaquete) as e:
        print(f"Error: {e}")
        return 1
    if r["simulado"]:
        return 0
    print(f"Subido a {r['destino']}" + (f" · versión {r['version']} ({r['tag']})" if r["tag"] else ""))
    if r["zip"]:
        print(f"  paquete: {r['zip']}")
    if r["release"]:
        print(f"  release: {r['release']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
