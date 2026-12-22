"""Salud de la instalación: lo que el cliente hace con lo que el guardián de arranque (guardian.py) dejó escrito.

- **Módulos congelados**: se ven en la lista, pero su backend no corre. Todos a la vez
  (`WEAVE_MODULOS_CONGELADOS=todos`, lo pone el guardián) o uno a uno (`data/modulos/congelados.json`).
- **Quién tiró el cliente**: cada llamada al backend de un módulo deja una marca mientras dura.
  Si el proceso muere con una marca puesta, al volver a arrancar ese módulo es el sospechoso.
  A la segunda caída se le da la vuelta: vuelve a su versión anterior (el proyecto de módulos es
  un repo: cada instalación o actualización es un commit) y la versión que fallaba queda en un ZIP
  de post mortem. Si no tenía versión anterior, se congela.
- **Post mortem**: ZIP en `data/postmortem/` con lo apartado y un manifiesto. Nada se borra: se
  puede restaurar, o abrir una sesión que lo analice y lo vuelva a implementar.
- **Reparación**: el texto de la tarea que arregla una instalación que no arranca, con el
  diagnóstico dentro. La tarea trabaja en una rama del repo roto, con tests y con tu merge.
"""

import atexit
import importlib.util
import json
import os
import threading
import time
import zipfile
from pathlib import Path

from weave import ramas as _ramas

RAIZ = Path(__file__).resolve().parent.parent
TODOS = "todos"
CAIDAS_PARA_APARTAR = 2
VENTANA_CAIDAS = 1800   # s
_cerrojo = threading.Lock()
_guardian = None


def guardian():
    """El módulo guardian.py (vive fuera del paquete para no depender de él)."""
    global _guardian
    if _guardian is None:
        spec = importlib.util.spec_from_file_location("weave_guardian", RAIZ / "guardian.py")
        _guardian = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_guardian)
    return _guardian


def instalacion():
    """La instalación de la que habla el estado: la que se repara (modo rescate) o esta misma."""
    return Path(os.environ.get("WEAVE_REPARAR") or RAIZ)


def _leer(ruta, defecto):
    try:
        d = json.loads(Path(ruta).read_text(encoding="utf-8"))
        return d if isinstance(d, type(defecto)) else defecto
    except (OSError, ValueError):
        return defecto


def _escribir(ruta, datos):
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_name(ruta.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(datos, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(ruta)


# ---------------------------------------------------------------- módulos congelados

def todos_congelados():
    return (os.environ.get("WEAVE_MODULOS_CONGELADOS") or "").strip().lower() == TODOS


def congelados(datos):
    """{id: motivo} de los módulos congelados uno a uno."""
    return _leer(Path(datos) / "congelados.json", {})


def congelado(datos, mid):
    """El motivo por el que el módulo no corre, o None si puede correr."""
    if todos_congelados():
        return "Weave arrancó en modo seguro: los backends de los módulos no corren hasta que se repare."
    return congelados(datos).get(mid)


def congelar(datos, mid, motivo):
    with _cerrojo:
        c = congelados(datos)
        c[mid] = str(motivo)[:400]
        _escribir(Path(datos) / "congelados.json", c)


def descongelar(datos, mid=None):
    """Descongela uno, o todos los congelados uno a uno (los del modo seguro los decide el guardián)."""
    with _cerrojo:
        c = congelados(datos)
        if mid is None:
            c = {}
        else:
            c.pop(mid, None)
        _escribir(Path(datos) / "congelados.json", c)
    return c


# ---------------------------------------------------------------- quién tiró el cliente

_marcas = set()   # marcas de llamadas en marcha en ESTE proceso


@atexit.register
def _quitar_marcas():
    """Salida ordenada (reinicio, actualización, Ctrl+C): las llamadas que corta no son una caída.
    Los hilos del servidor son demonios y mueren sin pasar por __exit__; sin esto, dos reinicios en
    media hora con una llamada en marcha «apartaban» el módulo. Una caída de verdad no pasa por aquí."""
    for p in list(_marcas):
        try:
            p.unlink()
        except OSError:
            pass


class EnUso:
    """Marca que el backend de un módulo está corriendo. Si el proceso muere dentro, la marca se queda."""

    def __init__(self, datos, mid):
        self.ruta = Path(datos) / "en_uso" / f"{mid}.{os.getpid()}.{threading.get_ident()}"

    def __enter__(self):
        try:
            self.ruta.parent.mkdir(parents=True, exist_ok=True)
            self.ruta.write_text(str(time.time()), encoding="utf-8")
            _marcas.add(self.ruta)
        except OSError:
            pass
        return self

    def __exit__(self, *_):
        _marcas.discard(self.ruta)
        try:
            self.ruta.unlink()
        except OSError:
            pass
        return False


def sospechosos(datos):
    """Los módulos que tenían una llamada en marcha cuando murió un cliente anterior. Limpia las marcas."""
    carpeta = Path(datos) / "en_uso"
    ids = set()
    for p in sorted(carpeta.iterdir()) if carpeta.is_dir() else []:
        partes = p.name.split(".")
        if len(partes) == 3 and partes[1] != str(os.getpid()):
            ids.add(partes[0])
            try:
                p.unlink()
            except OSError:
                pass
    return sorted(ids)


def al_arrancar(modulos, ahora=None):
    """Lo primero que hace el cliente: si el anterior murió dentro de un módulo, lo apunta y, a la
    segunda, lo aparta. Devuelve [(id, qué se hizo)]. Nunca lanza: arrancar va antes."""
    hecho = []
    try:
        ahora = ahora if ahora is not None else time.time()
        ruta = Path(modulos.datos) / "caidas.json"
        caidas = _leer(ruta, {})
        for mid in sospechosos(modulos.datos):
            veces = [t for t in caidas.get(mid, []) if ahora - t < VENTANA_CAIDAS] + [ahora]
            caidas[mid] = veces
            if len(veces) >= CAIDAS_PARA_APARTAR:
                hecho.append((mid, apartar_modulo(modulos, mid, f"El cliente murió {len(veces)} veces mientras corría su backend.")))
                caidas[mid] = []
            else:
                hecho.append((mid, "apuntado: el cliente murió mientras corría su backend"))
        _escribir(ruta, caidas)
    except Exception as e:  # noqa: BLE001  (arrancar es más importante que cualquier fallo de aquí)
        hecho.append(("?", f"no pude revisar los módulos: {e}"))
    return hecho


def apartar_modulo(modulos, mid, motivo):
    """Un módulo que tira el cliente: vuelve a su versión anterior y la que falla queda en un post mortem.
    Si no hay versión anterior (o el repo no deja), se congela. Devuelve qué se hizo."""
    ruta, carpeta = Path(modulos.ruta), Path(modulos.ruta) / mid
    if not carpeta.is_dir():
        return "ya no está"
    g = guardian()
    try:
        anteriores = _ramas.git("log", "--format=%H", "-n", "2", "--", mid, cwd=ruta, check=False).stdout.split()
        limpio = not _ramas.git("status", "--porcelain", "--", mid, cwd=ruta, check=False).stdout.strip()
        # el penúltimo commit puede ser el que BORRÓ el módulo (instalado, quitado y vuelto a instalar):
        # ahí no hay versión a la que volver, y descubrirlo después del `git rm` dejaba el módulo borrado.
        if len(anteriores) == 2 and limpio and _ramas.rama_actual(ruta) == "main" and _ramas.git(
                "cat-file", "-e", f"{anteriores[1]}:{mid}/modulo.json", cwd=ruta, check=False).returncode == 0:
            z = g.post_mortem(instalacion(), f"modulo-{mid}", [carpeta], motivo + " Esta es la versión que fallaba; el módulo volvió a la anterior.",
                              mover=False, extra={"modulo": mid, "commit_que_fallaba": anteriores[0], "commit_restaurado": anteriores[1]})
            _ramas.git("rm", "-r", "-q", "--", mid, cwd=ruta)
            _ramas.git("checkout", anteriores[1], "--", mid, cwd=ruta)
            _ramas.git("commit", "-q", "--author", "Weave <weave@localhost>", "-m",
                       f"Vuelve «{mid}» a su versión anterior: la nueva tiraba el cliente", "--", mid, cwd=ruta)
            return f"vuelto a su versión anterior; la que fallaba está en {z.name if z else 'un post mortem'}"
    except (_ramas.ErrorGit, OSError):
        pass
    z = g.post_mortem(instalacion(), f"modulo-{mid}", [carpeta], motivo + " No tenía versión anterior: se congeló (copia aquí).", mover=False,
                      extra={"modulo": mid})
    congelar(modulos.datos, mid, motivo + f" Copia en {z.name if z else 'un post mortem'}.")
    return "congelado (no tenía versión anterior a la que volver)"


# ---------------------------------------------------------------- estado, post mortem y reparación

def estado(modulos=None):
    """Lo que el panel enseña: modo de arranque, motivo, módulos congelados y post mortem."""
    raiz = instalacion()
    e = guardian().leer_estado(raiz)
    return {"modo": e.get("modo") or "normal", "motivo": e.get("motivo"), "traza": (e.get("traza") or "")[-4000:],
            "desde": e.get("desde"), "origen": e.get("origen"), "rescate": bool(os.environ.get("WEAVE_REPARAR")),
            "instalacion": str(raiz), "todos_congelados": todos_congelados(),
            "congelados": congelados(modulos.datos) if modulos is not None else {},
            "postmortem": postmortems(raiz)}


def postmortems(raiz=None):
    carpeta = Path(raiz or instalacion()) / "data" / "postmortem"
    salida = []
    for z in sorted(carpeta.glob("*.zip"), reverse=True)[:50] if carpeta.is_dir() else []:
        try:
            with zipfile.ZipFile(z) as f:
                m = json.loads(f.read("MANIFIESTO.json"))
        except (OSError, ValueError, KeyError, zipfile.BadZipFile):
            m = {"que": z.stem, "motivo": "ZIP sin manifiesto legible."}
        salida.append({"nombre": z.name, "que": m.get("que"), "motivo": m.get("motivo"), "cuando": m.get("cuando"),
                       "movido": bool(m.get("movido")), "archivos": len(m.get("archivos") or []), "bytes": z.stat().st_size})
    return salida


def _zip_de(nombre, raiz=None):
    carpeta = (Path(raiz or instalacion()) / "data" / "postmortem").resolve()
    z = (carpeta / str(nombre)).resolve()
    if z.parent != carpeta or z.suffix != ".zip" or not z.is_file():
        raise ValueError("Ese post mortem no existe.")
    return z


def restaurar(nombre, raiz=None, modulos=None):
    """Devuelve a su sitio lo que el post mortem MOVIÓ. Nunca pisa: lo que ya existe se queda como está."""
    z = _zip_de(nombre, raiz)
    devueltos, saltados = [], []
    inst = Path(raiz or instalacion()).resolve()
    raices = [inst, Path(modulos or guardian().modulos_de(inst)).resolve()]
    with zipfile.ZipFile(z) as f:
        nombres = set(f.namelist())
        m = json.loads(f.read("MANIFIESTO.json"))
        for a in m.get("archivos") or []:
            if "en_zip" not in a:
                continue
            destino = Path(str(a.get("original") or ""))
            # El manifiesto viene dentro del ZIP: no se le cree a ciegas. Solo se devuelve a la
            # instalación o al proyecto de módulos, y nunca dentro de .git (un ZIP dejado en
            # data/postmortem podía escribir en cualquier ruta del equipo).
            fijo = destino.resolve() if destino.is_absolute() else None
            if fijo is None or not any(fijo.is_relative_to(r) for r in raices) or \
                    any(x.lower() == ".git" for x in fijo.parts) or a["en_zip"] not in nombres:
                saltados.append(str(destino))
                continue
            destino = fijo
            if destino.exists():
                saltados.append(str(destino))
                continue
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_bytes(f.read(a["en_zip"]))
            devueltos.append(str(destino))
    return {"devueltos": devueltos, "saltados": saltados}


def texto_postmortem(nombre, raiz=None):
    """El encargo de la tarea que analiza un post mortem."""
    z = _zip_de(nombre, raiz)
    with zipfile.ZipFile(z) as f:
        m = json.loads(f.read("MANIFIESTO.json"))
    lista = "\n".join(f"- {a.get('en_zip') or a.get('original')}" for a in (m.get("archivos") or [])[:60])
    return (f"Análisis de un post mortem de Weave: «{m.get('que')}».\n\n"
            f"Por qué se apartó: {m.get('motivo')}\n\n"
            f"El ZIP está en: {z}\nDentro, la carpeta contenido/ lleva lo apartado y MANIFIESTO.json dice de dónde salió cada cosa.\n"
            f"Archivos:\n{lista}\n\n"
            + (f"Últimas líneas antes del fallo:\n{m.get('traza')}\n\n" if m.get("traza") else "")
            + "Qué hay que hacer:\n"
              "1. Descomprime el ZIP en una carpeta temporal y averigua por qué fallaba. Explícalo antes de tocar nada.\n"
              "2. Vuelve a implementarlo bien en esta rama, con un test que habría detectado el fallo.\n"
              "3. No borres el ZIP ni nada de data/: es la única copia de lo apartado.\n")


def texto_reparacion(raiz=None):
    """El encargo de la tarea que repara una instalación que no arranca. Lleva el diagnóstico dentro."""
    raiz = Path(raiz or instalacion())
    e = guardian().leer_estado(raiz)
    bueno = e.get("ultimo_bueno")

    def g(*args):
        r = _ramas.git(*args, cwd=raiz, check=False, timeout=30)
        return (r.stdout or r.stderr or "").strip()[:3000] or "(nada)"
    cambios = g("log", "--oneline", "-n", "20", f"{bueno}..HEAD") if bueno else "(no hay apuntado un commit que funcionara)"
    return ("Reparación de Weave: el cliente no arranca.\n\n"
            f"Qué pasó: {e.get('motivo') or 'no arranca'}\n\n"
            f"Últimas líneas del arranque que falló:\n{(e.get('traza') or '(sin salida)')[-3500:]}\n\n"
            f"Último commit que funcionó: {bueno or 'desconocido'}\n"
            f"Commits desde entonces:\n{cambios}\n\n"
            f"Archivos versionados con cambios sin commit en la instalación (no están en esta rama):\n{g('status', '--short', '--untracked-files=no')}\n\n"
            "Qué hay que hacer:\n"
            "1. Encuentra la causa a partir de la traza. Reprodúcela aquí: `python -c \"import weave.servidor\"` y el arranque real.\n"
            "2. Arréglala con el cambio más pequeño posible y añade un test que la habría detectado.\n"
            "3. No borres nada: ni archivos, ni datos, ni módulos. Si algo sobra o está dañado, dilo; lo aparta el usuario a un post mortem.\n"
            "4. No toques guardian.py salvo que el fallo esté ahí: es lo que mantiene en pie esta copia de rescate.\n"
            "5. Deja los tests en verde. Al fusionar, el usuario reinicia y el guardián prueba otra vez la instalación de verdad.\n")


def apartar_cambios_sueltos(raiz=None):
    """Lo pide el usuario: los cambios sin commit de la instalación rota van a un post mortem (parche y
    copia de cada archivo) y los archivos vuelven a su último commit. Devuelve el nombre del ZIP o None."""
    raiz = Path(raiz or instalacion())
    nombres = [l[3:].strip().strip('"') for l in _ramas.git("status", "--porcelain", "--no-renames", "--untracked-files=no", cwd=raiz).stdout.splitlines() if l.strip()]
    if not nombres:
        return None
    parche = raiz / "data" / "cambios-sin-commit.patch"
    parche.parent.mkdir(parents=True, exist_ok=True)
    parche.write_text(_ramas.git("diff", "HEAD", cwd=raiz).stdout, encoding="utf-8")
    copias = raiz / "data" / "cambios-sin-commit"
    for n in nombres:
        origen = raiz / n
        if origen.is_file():
            (copias / n).parent.mkdir(parents=True, exist_ok=True)
            (copias / n).write_bytes(origen.read_bytes())
    z = guardian().post_mortem(raiz, "cambios-sin-commit", [parche, copias],
                               "Cambios sin commit que había en la instalación cuando no arrancaba. Lo pidió el usuario. "
                               "Para recuperarlos: git apply cambios-sin-commit.patch, o copia los archivos de cambios-sin-commit/.",
                               guardian().leer_estado(raiz).get("traza") or "", mover=True, extra={"archivos_cambiados": nombres})
    _ramas.git("checkout", "HEAD", "--", ".", cwd=raiz)
    return z.name if z else None
