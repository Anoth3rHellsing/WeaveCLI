"""Guardián de arranque de Weave: si el cliente no arranca, lo levanta de otra forma en vez de dejarte sin nada.

    python guardian.py panel --puerto 8765 --esperar 20    arranca el cliente, vigilado
    python guardian.py estado                              qué pasó en el último arranque

Este archivo NO importa nada de `weave/` y solo usa la librería estándar: tiene que funcionar
justo cuando el resto está roto. Lo que hace, por orden, hasta que algo arranca:

1. Arranca el cliente normal y espera a que conteste. Si contesta, apunta ese commit como
   «el último que funcionó» y se queda vigilando. Si luego se cae varias veces seguidas,
   lo vuelve a levantar con los módulos congelados.
2. Si no arranca, prueba con los **módulos congelados**: se ven, pero ningún backend corre.
3. Si la base de datos está corrupta, la **mueve a un ZIP de post mortem** (no se borra nada) y
   vuelve a probar.
4. Si tampoco, prepara una **copia de rescate** fuera de la instalación: el último commit que
   funcionó (sin red, sale del propio git) o, si no hay, la última versión publicada en GitHub.
   La arranca con los datos de siempre y los módulos congelados. Desde ahí el cliente abre una
   sesión que repara la instalación rota en una rama, sin borrar nada.

Lo que deja escrito, en `data/guardian.json`: el modo (normal, modulos_congelados, rescate o
roto), el motivo y las últimas líneas del arranque que falló.
"""

import argparse
import collections
import io
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
CASA = Path(os.environ.get("WEAVE_CASA") or Path.home() / ".weave")
REPO_POR_DEFECTO = "Anoth3rHellsing/WeaveCLI"
ESPERA_SANO = float(os.environ.get("WEAVE_GUARDIAN_ESPERA") or 90)   # s que tiene el cliente para contestar
CAIDAS_MAX = 3            # caídas seguidas...
CAIDAS_VENTANA = 600      # ...en estos segundos, antes de congelar los módulos
LINEAS_TRAZA = 60
YA_ABIERTO = 3            # código con que sale el cliente si el puerto ya lo tiene otro Weave


def decir(texto):
    print(f"[guardián] {texto}", flush=True)


# ---------------------------------------------------------------- estado

def ruta_estado(raiz):
    return Path(raiz) / "data" / "guardian.json"


def leer_estado(raiz):
    try:
        d = json.loads(ruta_estado(raiz).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def guardar_estado(raiz, **cambios):
    d = leer_estado(raiz)
    d.update(cambios)
    ruta = ruta_estado(raiz)
    try:
        ruta.parent.mkdir(parents=True, exist_ok=True)
        tmp = ruta.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(ruta)
    except OSError:
        pass
    return d


def git(raiz, *args, espera=60, entrada=None):
    entorno = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GIT_OPTIONAL_LOCKS="0")
    try:
        return subprocess.run(["git", "-C", str(raiz), *args], capture_output=True, timeout=espera, env=entorno,
                              input=entrada, stdin=None if entrada is not None else subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None


def commit_actual(raiz):
    """(hash, limpio) del repo, o (None, False) si no es un repo o git no contesta."""
    r = git(raiz, "rev-parse", "HEAD")
    if r is None or r.returncode != 0:
        return None, False
    s = git(raiz, "status", "--porcelain", "--untracked-files=no")
    return r.stdout.decode().strip(), bool(s is not None and s.returncode == 0 and not s.stdout.strip())


# ---------------------------------------------------------------- post mortem

def post_mortem(raiz, que, rutas, motivo, traza="", mover=True, extra=None):
    """Guarda `rutas` (archivos o carpetas) en un ZIP con un manifiesto que dice qué eran, por qué
    están ahí y cómo devolverlos. Con `mover`, los quita de su sitio DESPUÉS de comprobar el ZIP.
    Devuelve la ruta del ZIP, o None si no había nada que guardar."""
    raiz = Path(raiz)
    rutas = [Path(r) for r in rutas if Path(r).exists()]
    if not rutas:
        return None
    carpeta = raiz / "data" / "postmortem"
    carpeta.mkdir(parents=True, exist_ok=True)
    nombre = re.sub(r"[^a-z0-9-]+", "-", str(que).lower()).strip("-")[:40] or "algo"
    destino = carpeta / f"{time.strftime('%Y%m%d-%H%M%S')}-{nombre}.zip"
    n = 1
    while destino.exists():
        n += 1
        destino = carpeta / f"{time.strftime('%Y%m%d-%H%M%S')}-{nombre}-{n}.zip"
    archivos = []
    with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as z:
        for r in rutas:
            sueltos = [r] if r.is_file() else sorted(p for p in r.rglob("*") if p.is_file() and ".git" not in p.relative_to(r).parts)
            for p in sueltos:
                dentro = "contenido/" + (r.name if r.is_file() else r.name + "/" + p.relative_to(r).as_posix())
                try:
                    z.write(p, dentro)
                    archivos.append({"original": str(p), "en_zip": dentro})
                except OSError as e:
                    archivos.append({"original": str(p), "error": str(e)})
        manifiesto = {"que": que, "motivo": motivo, "cuando": time.strftime("%Y-%m-%dT%H:%M:%S"), "movido": bool(mover),
                      "origen": [str(r) for r in rutas], "archivos": archivos, "traza": str(traza or "")[-6000:],
                      "como_restaurar": "Descomprime la carpeta contenido/ y devuelve cada cosa a su ruta original "
                                        "(la lista está en «origen»). Nada se borró: lo movido solo existe aquí.",
                      **(extra or {})}
        z.writestr("MANIFIESTO.json", json.dumps(manifiesto, ensure_ascii=False, indent=1))
    with zipfile.ZipFile(destino) as z:   # solo se quita el original si el ZIP se lee entero
        if z.testzip() is not None or any("error" in a for a in archivos):
            return destino
    if mover:
        for r in rutas:
            try:
                shutil.rmtree(r) if r.is_dir() else r.unlink()
            except OSError:
                pass
    return destino


def base_corrupta(raiz):
    """True si data/weave.db existe y SQLite dice que está dañada."""
    db = Path(raiz) / "data" / "weave.db"
    if not db.is_file():
        return False
    try:
        con = sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True, timeout=5)
        try:
            return con.execute("PRAGMA quick_check").fetchone()[0] != "ok"
        finally:
            con.close()
    except sqlite3.DatabaseError as e:
        return "locked" not in str(e).lower() and "busy" not in str(e).lower()


# ---------------------------------------------------------------- arrancar y vigilar

class Cliente:
    """Un cliente de Weave lanzado desde `codigo`. Su salida se repite en la nuestra y se guardan las últimas líneas."""

    def __init__(self, codigo, puerto, esperar, extra=None):
        self.puerto = puerto
        self.ultimas = collections.deque(maxlen=LINEAS_TRAZA)
        # Sin heredar el modo de quien nos lanzó (una copia de rescate reinicia así la instalación de verdad).
        entorno = {k: v for k, v in os.environ.items() if k not in ("WEAVE_MODULOS_CONGELADOS", "WEAVE_REPARAR")}
        entorno.update(PYTHONIOENCODING="utf-8", PYTHONUTF8="1", **(extra or {}))
        self.proc = subprocess.Popen([sys.executable, "-X", "utf8", "-u", "-m", "weave", "panel", "--puerto", str(puerto),
                                      "--esperar", str(esperar)], cwd=str(codigo), env=entorno, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
        threading.Thread(target=self._leer, daemon=True).start()

    def _leer(self):
        try:
            for linea in self.proc.stdout:
                self.ultimas.append(linea.rstrip("\n"))
                print(linea, end="", flush=True)
        except (OSError, ValueError):
            pass

    def sano(self, plazo=None):
        """Espera a que conteste por HTTP. False si muere antes o no contesta a tiempo."""
        fin = time.time() + (ESPERA_SANO if plazo is None else plazo)
        while time.time() < fin:
            if self.proc.poll() is not None:
                return False
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.puerto}/api/modelos", timeout=3) as r:
                    if r.status == 200:
                        return True
            except OSError:
                pass
            time.sleep(0.4)
        return False

    def matar(self):
        if self.proc.poll() is None:
            self.proc.kill()
        try:
            self.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            pass
        try:
            self.proc.stdout.close()
        except (OSError, ValueError):
            pass

    def traza(self):
        time.sleep(0.2)   # que el lector vacíe lo último
        return "\n".join(self.ultimas)


# ---------------------------------------------------------------- copia de rescate

def repo_remoto(raiz):
    """La URL del repositorio de donde bajar una copia: el origin del repo o el de weave/version.py."""
    r = git(raiz, "remote", "get-url", "origin")
    if r is not None and r.returncode == 0 and r.stdout.strip():
        return r.stdout.decode().strip()
    repo = os.environ.get("WEAVE_REPO")
    if not repo:
        try:
            m = re.search(r'or\s+"([A-Za-z0-9-]+/[A-Za-z0-9._-]+)"', (Path(raiz) / "weave" / "version.py").read_text(encoding="utf-8"))
            repo = m.group(1) if m else None
        except OSError:
            repo = None
    repo = repo or REPO_POR_DEFECTO
    return repo if Path(repo).exists() else f"https://github.com/{repo}.git"


def enlazar_datos(copia, raiz):
    """La copia de rescate trabaja con los datos de siempre: su carpeta data/ es un enlace a la original."""
    enlace, destino = Path(copia) / "data", Path(raiz) / "data"
    destino.mkdir(parents=True, exist_ok=True)
    if enlace.is_symlink() or (os.name == "nt" and enlace.exists() and enlace.resolve() == destino.resolve()):
        return True
    if enlace.exists():
        shutil.rmtree(enlace, ignore_errors=True)
    if os.name == "nt":   # una unión de carpetas no pide permisos de administrador
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(enlace), str(destino)], capture_output=True)
        return r.returncode == 0
    try:
        os.symlink(destino, enlace, target_is_directory=True)
        return True
    except OSError:
        return False


def _vale(copia):
    return (Path(copia) / "weave" / "__init__.py").is_file() and (Path(copia) / "guardian.py").is_file()


def preparar_rescate(raiz, estado=None, casa=None):
    """Deja una copia de Weave que funcione fuera de la instalación. Devuelve (carpeta, de dónde salió) o (None, por qué no)."""
    raiz = Path(raiz)
    base = Path(casa or CASA) / "rescate"
    base.mkdir(parents=True, exist_ok=True)
    estado = estado if estado is not None else leer_estado(raiz)
    motivos = []
    # 1. El último commit que funcionó: sale del propio git, sin red.
    bueno = estado.get("ultimo_bueno")
    bueno_ok = isinstance(bueno, str) and bool(re.fullmatch(r"[0-9a-f]{7,40}", bueno))
    actual, limpio = commit_actual(raiz)
    if bueno_ok and not (bueno == actual and limpio):
        copia = base / bueno[:12]
        if not _vale(copia):
            r = git(raiz, "-c", "core.autocrlf=false", "archive", "--format=tar", bueno, espera=120)
            if r is not None and r.returncode == 0:
                shutil.rmtree(copia, ignore_errors=True)
                copia.mkdir(parents=True)
                extraer = {"filter": "data"} if hasattr(tarfile, "data_filter") else {}
                with tarfile.open(fileobj=io.BytesIO(r.stdout)) as tar:
                    for m in tar:   # solo archivos y carpetas normales, siempre dentro de la copia
                        if (m.isfile() or m.isdir()) and not m.name.startswith(("/", "..")) and ".." not in Path(m.name).parts:
                            tar.extract(m, copia, **extraer)
            else:
                motivos.append("git no pudo sacar el último commit que funcionó")
        if _vale(copia) and enlazar_datos(copia, raiz):
            return copia, f"el último commit que funcionó ({bueno[:7]})"
        motivos.append("la copia del último commit que funcionó no sirve")
    elif bueno_ok:
        motivos.append("el código es el mismo que funcionaba: el fallo no está en el código")
    elif bueno:
        motivos.append("el commit apuntado en guardian.json no es válido")
    else:
        motivos.append("no hay apuntado ningún commit que funcionara")
    # 2. La última versión publicada en GitHub.
    url = repo_remoto(raiz)
    r = git(base, "ls-remote", "--tags", "--refs", "--", url, espera=40)
    tags = []
    for linea in (r.stdout.decode().splitlines() if r is not None and r.returncode == 0 else []):
        m = re.search(r"refs/tags/(v(\d+)\.(\d+)\.(\d+))$", linea)
        if m:
            tags.append((tuple(int(x) for x in m.groups()[1:]), m.group(1)))
    for _, tag in sorted(tags, reverse=True)[:3]:   # la última y, si no trae guardián, las anteriores
        copia = base / tag
        if not _vale(copia):
            shutil.rmtree(copia, ignore_errors=True)
            git(base, "clone", "-q", "--depth", "1", "--branch", tag, "--", url, str(copia), espera=300)
        if _vale(copia) and enlazar_datos(copia, raiz):
            return copia, f"la versión {tag[1:]} publicada en GitHub"
    motivos.append("no pude bajar una versión de GitHub (sin red, sin acceso o sin versiones con guardián)")
    return None, "; ".join(motivos)


# ---------------------------------------------------------------- el arranque vigilado

def modulos_de(raiz):
    return os.environ.get("WEAVE_MODULOS") or str(Path(raiz).parent / "Weave-modulos")


def puerto_ocupado(puerto, esperar=0):
    """True si alguien escucha ya en el puerto. Con `esperar`, le da esos segundos para soltarlo
    (al reiniciar, el cliente viejo sigue ahí un momento después de lanzar al nuevo)."""
    fin = time.time() + esperar
    while True:
        try:
            socket.create_connection(("127.0.0.1", puerto), timeout=1).close()
        except OSError:
            return False
        if time.time() >= fin:
            return True
        time.sleep(0.2)


def vigilar(raiz, puerto, esperar, casa=None):
    """Arranca el cliente como sea y espera a que termine. Devuelve el código de salida."""
    raiz = Path(raiz)
    caidas = []
    primera = True
    congelar = False
    por_que, traza_fallo = None, None   # por qué se congelaron los módulos; se anota cuando arranca así
    while True:
        extra = {"WEAVE_MODULOS_CONGELADOS": "todos"} if congelar else {}
        # Si otro Weave contesta ya en el puerto (al reiniciar, el cliente viejo sigue ahí un
        # momento), un 200 es suyo y no dice nada del cliente que lanzamos: no se apunta el commit
        # como bueno. Apuntaba como «último bueno» uno que ni había arrancado, y el rescate se
        # quedaba sin de dónde tirar.
        ajeno = puerto_ocupado(puerto, esperar if primera else 0)
        primera = False
        c = Cliente(raiz, puerto, esperar, extra)
        if c.sano():
            bueno, limpio = (None, False) if ajeno else commit_actual(raiz)
            if congelar:
                guardar_estado(raiz, modo="modulos_congelados", desde=time.time(), motivo=por_que, traza=traza_fallo)
            else:
                guardar_estado(raiz, modo="normal", motivo=None, traza=None, copia=None, desde=time.time(),
                               **({"ultimo_bueno": bueno, "ultimo_bueno_limpio": limpio} if bueno else {}))
            codigo = c.proc.wait()
            if codigo in (0, YA_ABIERTO):
                return codigo
            ahora = time.time()
            caidas = [t for t in caidas if ahora - t < CAIDAS_VENTANA] + [ahora]
            decir(f"el cliente se cayó (código {codigo}); van {len(caidas)} en {CAIDAS_VENTANA // 60} min. Lo levanto otra vez.")
            if len(caidas) >= CAIDAS_MAX and not congelar:
                congelar = True
                traza_fallo = c.traza()
                por_que = f"El cliente se cayó {len(caidas)} veces en {CAIDAS_VENTANA // 60} minutos: lo levanto con los módulos congelados."
            elif len(caidas) >= CAIDAS_MAX * 2:
                break   # ni con los módulos congelados aguanta: al rescate
            continue
        codigo = c.proc.poll()
        if codigo == YA_ABIERTO:
            return YA_ABIERTO
        traza = c.traza()
        c.matar()
        if not congelar:
            decir("el cliente no arranca. Pruebo con los módulos congelados.")
            congelar = True
            traza_fallo = traza
            por_que = "El cliente no arrancaba con los módulos activos: los congelé (se ven, pero sus backends no corren)."
            continue
        break
    # Con los módulos congelados tampoco. ¿La base de datos?
    traza = c.traza()
    c.matar()
    if base_corrupta(raiz):
        db = raiz / "data" / "weave.db"
        z = post_mortem(raiz, "base-de-datos", [db, Path(str(db) + "-wal"), Path(str(db) + "-shm")],
                        "SQLite dice que la base de datos del registro está dañada. Se apartó para que Weave arranque con una nueva.", traza)
        decir(f"la base de datos estaba dañada: movida a {z}. Pruebo otra vez.")
        c = Cliente(raiz, puerto, esperar, {"WEAVE_MODULOS_CONGELADOS": "todos"})
        if c.sano():
            guardar_estado(raiz, modo="modulos_congelados", desde=time.time(), traza=traza,
                           motivo=f"La base de datos estaba dañada y se movió a un ZIP de post mortem ({z.name if z else '?'}). Weave arrancó con una nueva.")
            return c.proc.wait()
        traza = c.traza()
        c.matar()
    decir("no arranca ni con los módulos congelados. Preparo una copia de rescate.")
    copia, origen = preparar_rescate(raiz, casa=casa)
    if copia is None:
        guardar_estado(raiz, modo="roto", desde=time.time(), traza=traza, motivo=f"Weave no arranca y no pude preparar una copia de rescate: {origen}.")
        decir(f"sin copia de rescate: {origen}. Mira data/guardian.json; para reinstalar sin perder datos, repite el instalador.")
        return 1
    decir(f"arranco la copia de rescate: {origen} ({copia}).")
    guardar_estado(raiz, modo="rescate", desde=time.time(), traza=traza, copia=str(copia), origen=origen,
                   motivo=f"Weave no arrancaba. Está en marcha una copia de rescate: {origen}. Tus datos son los de siempre.")
    c = Cliente(copia, puerto, esperar, {"WEAVE_MODULOS_CONGELADOS": "todos", "WEAVE_REPARAR": str(raiz),
                                         "WEAVE_MODULOS": modulos_de(raiz)})
    if c.sano():
        return c.proc.wait()
    traza2 = c.traza()
    c.matar()
    guardar_estado(raiz, modo="roto", desde=time.time(), traza=traza + "\n--- copia de rescate ---\n" + traza2,
                   motivo="Weave no arranca y la copia de rescate tampoco. Lo más probable es que el fallo esté fuera del código (Python, permisos, disco).")
    decir("la copia de rescate tampoco arranca. Mira data/guardian.json.")
    return 1


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    pn = sub.add_parser("panel", help="arranca el cliente, vigilado")
    pn.add_argument("--puerto", type=int, default=8765)
    pn.add_argument("--esperar", type=int, default=0)
    pn.add_argument("--raiz", default=str(RAIZ), help="la instalación que se vigila (por defecto, esta)")
    es = sub.add_parser("estado", help="qué pasó en el último arranque")
    es.add_argument("--raiz", default=str(RAIZ))
    a = p.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    if a.cmd == "estado":
        e = leer_estado(a.raiz)
        print(f"modo: {e.get('modo') or 'sin datos'}")
        if e.get("motivo"):
            print(e["motivo"])
        if e.get("ultimo_bueno"):
            print(f"último commit que funcionó: {e['ultimo_bueno'][:12]}")
        return 0
    return vigilar(a.raiz, a.puerto, a.esperar)


if __name__ == "__main__":
    sys.exit(main())
