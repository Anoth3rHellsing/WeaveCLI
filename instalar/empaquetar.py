"""Arma un paquete de Weave para pasárselo a otra persona (Windows y macOS).

    python instalar/empaquetar.py                  -> dist/Weave-AAAAMMDD.zip (Windows y macOS)
    python instalar/empaquetar.py --con-notas      lleva también PLAN.md, docs/ y bugs/
    python instalar/empaquetar.py --sin-modulos    solo Weave, sin el proyecto de módulos
    python instalar/empaquetar.py --palabra X      avisa si X aparece en algún archivo

El paquete lleva solo lo que está en el último commit de git: el código de Weave
y el proyecto de módulos. Quien lo recibe descomprime y hace doble clic en
INSTALAR.cmd (Windows) o corre `bash instalar-mac.sh` (macOS): copia las dos
carpetas a su usuario y llama al instalador de siempre (git, Python, Hermes,
plugin, arranque al iniciar sesión y accesos).

Nunca lleva: data/ (registro, gasto, datos de los módulos), muestras/, el .env,
nada de la carpeta de Hermes ni el historial de git. Las notas del proyecto
(PLAN.md, docs/, bugs/) tampoco, salvo con --con-notas.

Antes de cerrar el ZIP se revisa y, si algo falla, no se escribe:
  - ningún valor del .env de Hermes de este equipo aparece en ningún archivo;
  - no hay archivos con nombre de secreto o de base de datos;
  - no hay nada con forma de clave de API.
Los valores nunca se imprimen: solo el nombre de la variable y el archivo.
"""

import argparse
import hashlib
import io
import os
import re
import subprocess
import sys
import tarfile
import zipfile
from datetime import datetime
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
# Lo que va en la raíz del paquete: el instalador de cada sistema y el LÉEME de quien lo recibe.
PLANTILLAS = ("instalar/windows/paquete/", "instalar/macos/paquete/")
CARPETA_ZIP = "Weave-paquete"

# Notas de quien desarrolla: plan con su historial, informes y bugs enviados. No hacen falta para usar Weave.
NOTAS = ("PLAN.md", "docs/", "bugs/", ".claude/")
PLAN_PAQUETE = """# Weave — plan

Esta copia de Weave llegó en un paquete para compartir: sin el plan ni las notas
de quien la preparó. Aquí van tus fases, decisiones y pendientes.

## Fase activa — Uso y mejoras propias

- [ ] Poner las claves en `%LOCALAPPDATA%\\hermes\\.env` y lanzar una primera tarea.

## Notas
"""

NOMBRES_PROHIBIDOS = re.compile(
    r"(^|/)(\.env(\..*)?|auth\.json|id_rsa.*|id_ed25519.*|.*\.(key|pem|pfx|p12|db|sqlite3?|db-wal|db-shm))$", re.I)
FORMAS_DE_CLAVE = (
    ("clave de Anthropic", re.compile(rb"sk-ant-[A-Za-z0-9_\-]{16,}")),
    ("clave tipo sk-", re.compile(rb"\bsk-[A-Za-z0-9]{24,}")),
    ("token de GitHub", re.compile(rb"\bgh[pousr]_[A-Za-z0-9]{20,}")),
    ("clave privada", re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
)
MIN_SECRETO = 8   # un valor más corto del .env (un «1», un «true») no es un secreto y daría falsos avisos
NOMBRE_DE_SECRETO = re.compile(r"KEY|TOKEN|SECRET|PASS|AUTH|CREDENTIAL", re.I)


class ErrorPaquete(Exception):
    pass


def git(repo, *args):
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True)
    if r.returncode != 0:
        raise ErrorPaquete(f"git {' '.join(args[:2])} falló en {repo}: {r.stderr.decode('utf-8', 'replace').strip()}")
    return r.stdout


def versionados(repo):
    """{ruta relativa: bytes} del último commit. Lo ignorado, lo no versionado (data/, .env,
    cachés) y los cambios sin commit no existen para esta función.
    Los finales de línea no dependen del equipo que empaqueta: todo sale con LF salvo lo que
    .gitattributes manda con CRLF (.ps1, .cmd y el LÉEME). Empaquetado en Windows con
    autocrlf, todo saldría con CRLF, también en el Mac de quien lo recibe."""
    archivos = {}
    orden = ("-c", "core.autocrlf=false", "-c", "core.eol=lf", "archive", "--format=tar", "HEAD")
    with tarfile.open(fileobj=io.BytesIO(git(repo, *orden))) as tar:
        for m in tar:
            if m.isfile():
                archivos[m.name] = tar.extractfile(m).read()
    return archivos


def sin_guardar(repo):
    """Archivos versionados con cambios sin commit: NO van en el paquete."""
    return [l[3:] for l in git(repo, "status", "--porcelain", "--untracked-files=no").decode("utf-8").splitlines() if l]


def quitar_notas(archivos):
    limpio = {k: v for k, v in archivos.items() if not any(k == n or k.startswith(n) for n in NOTAS)}
    limpio["PLAN.md"] = PLAN_PAQUETE.encode("utf-8")   # con LF, como el resto del paquete
    return limpio


def secretos_de(ruta_env, entorno=None):
    """[(nombre, valor)] de todo el .env de Hermes y de las variables de entorno con nombre de clave."""
    pares = []
    ruta_env = Path(ruta_env)
    if ruta_env.is_file():
        for linea in ruta_env.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$", linea)
            if m:
                pares.append((m.group(1), m.group(2).strip("'\"")))
    for nombre, valor in (os.environ if entorno is None else entorno).items():
        if NOMBRE_DE_SECRETO.search(nombre):
            pares.append((nombre, valor))
    return [(n, v) for n, v in pares if len(v) >= MIN_SECRETO]


def revisar(archivos, secretos=(), palabras=()):
    """(errores, avisos). Con errores el paquete no se escribe. Nunca devuelve un valor secreto."""
    errores, avisos = [], []
    buscados = [(n, v.encode("utf-8")) for n, v in secretos]
    palabras = [(w, w.lower().encode("utf-8")) for w in palabras if w]
    for rel, datos in sorted(archivos.items()):
        if NOMBRES_PROHIBIDOS.search(rel):
            errores.append(f"{rel}: archivo con nombre de secreto o de base de datos")
        for nombre, valor in buscados:
            if valor in datos:   # un ajuste del .env que no es clave (una URL, un modo) solo se avisa
                (errores if NOMBRE_DE_SECRETO.search(nombre) else avisos).append(f"{rel}: contiene el valor de {nombre}")
        for que, forma in FORMAS_DE_CLAVE:
            if forma.search(datos):
                errores.append(f"{rel}: contiene algo con forma de {que}")
        bajo = datos.lower()
        for palabra, w in palabras:
            n = bajo.count(w)
            if n:
                avisos.append(f"{rel}: «{palabra}» aparece {n} vez/veces")
    return errores, avisos


def rastros_propios():
    """Palabras de quien empaqueta que conviene no repartir sin saberlo: usuario, carpeta personal y firma de git."""
    palabras = {os.environ.get("USERNAME") or os.environ.get("USER") or "", str(Path.home())}
    for clave in ("user.name", "user.email"):
        try:
            palabras.add(git(RAIZ, "config", clave).decode("utf-8").strip())
        except ErrorPaquete:
            pass
    return sorted(w for w in palabras if len(w) >= 4)


def armar(salida, weave=RAIZ, modulos=None, con_notas=False, ruta_env=None, palabras=(), entorno=None):
    """Escribe el ZIP y devuelve un resumen. Lanza ErrorPaquete, sin escribir nada, si la revisión falla."""
    partes = {"Weave": versionados(weave)}
    todo = {rel[len(pl):]: datos for pl in PLANTILLAS for rel, datos in partes["Weave"].items() if rel.startswith(pl)}
    if not ("weave/__init__.py" in partes["Weave"] and "instalar/windows/instalar.ps1" in partes["Weave"]
            and "INSTALAR.cmd" in todo):
        raise ErrorPaquete(f"El último commit de {weave} no parece Weave con su instalador de paquete "
                           f"({PLANTILLAS[0]}INSTALAR.cmd). ¿Falta un commit?")
    if not con_notas:
        partes["Weave"] = quitar_notas(partes["Weave"])
    if modulos:
        partes["Weave-modulos"] = versionados(modulos)
        if ".weave-modulos" not in partes["Weave-modulos"]:
            raise ErrorPaquete(f"{modulos} no es la carpeta de módulos de Weave (falta .weave-modulos).")
    for carpeta, archivos in partes.items():
        todo.update({f"{carpeta}/{rel}": datos for rel, datos in archivos.items()})
    secretos = secretos_de(ruta_env, entorno) if ruta_env else []
    errores, avisos = revisar(todo, secretos, palabras)
    if errores:
        raise ErrorPaquete("El paquete no se escribió:\n  - " + "\n  - ".join(errores))
    salida = Path(salida)
    salida.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(salida, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for rel in sorted(todo):
            # Con permisos de Unix: en macOS los .sh salen ejecutables y lo demás, legible.
            info = zipfile.ZipInfo(f"{CARPETA_ZIP}/{rel}", date_time=datetime.now().timetuple()[:6])
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = (0o100755 if rel.endswith((".sh", ".command")) else 0o100644) << 16
            z.writestr(info, todo[rel], compresslevel=9)
    modulos_ids = sorted({rel.split("/")[0] for rel in partes.get("Weave-modulos", {})
                          if rel.endswith("/modulo.json") and rel.count("/") == 1})
    return {"salida": salida, "archivos": len(todo), "bytes": salida.stat().st_size,
            "sha256": hashlib.sha256(salida.read_bytes()).hexdigest(), "modulos": modulos_ids,
            "secretos_comprobados": sorted({n for n, _ in secretos}), "avisos": avisos,
            "por_parte": {k: len(v) for k, v in partes.items()}}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--salida", help="ruta del ZIP (por defecto dist/Weave-AAAAMMDD.zip)")
    p.add_argument("--modulos", help="carpeta del proyecto de módulos (por defecto WEAVE_MODULOS o ../Weave-modulos)")
    p.add_argument("--sin-modulos", action="store_true", help="no incluir el proyecto de módulos")
    p.add_argument("--con-notas", action="store_true", help="incluir PLAN.md, docs/, bugs/ y .claude/")
    p.add_argument("--palabra", action="append", default=[], help="avisar si esta palabra aparece (se puede repetir)")
    a = p.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    modulos = None
    if not a.sin_modulos:
        modulos = Path(a.modulos or os.environ.get("WEAVE_MODULOS") or (RAIZ.parent / "Weave-modulos"))
        if not (modulos / ".weave-modulos").exists():
            print(f"No hay proyecto de módulos en {modulos}: el paquete va sin módulos.")
            modulos = None
    salida = Path(a.salida) if a.salida else RAIZ / "dist" / f"Weave-{datetime.now():%Y%m%d}.zip"
    hermes = Path(os.environ.get("HERMES_HOME") or (Path(os.environ["LOCALAPPDATA"]) / "hermes" if os.name == "nt" and os.environ.get("LOCALAPPDATA")
                                                    else Path.home() / ".hermes"))
    try:
        for nombre, repo in (("Weave", RAIZ), ("los módulos", modulos)):
            cambios = sin_guardar(repo) if repo else []
            if cambios:
                print(f"Aviso: en {nombre} hay {len(cambios)} archivo(s) con cambios sin commit: NO van en el paquete "
                      "(lleva el último commit). Haz commit y repite si los quieres dentro.")
        r = armar(salida, RAIZ, modulos, a.con_notas, hermes / ".env", rastros_propios() + a.palabra)
    except ErrorPaquete as e:
        print(f"Error: {e}")
        return 1
    print(f"Paquete: {r['salida']}")
    print(f"  {r['archivos']} archivos, {r['bytes'] / 1024:.0f} KB ({', '.join(f'{k}: {v}' for k, v in r['por_parte'].items())})")
    print(f"  módulos: {', '.join(r['modulos']) or 'ninguno'}")
    print(f"  notas del proyecto (PLAN.md, docs/, bugs/): {'incluidas' if a.con_notas else 'fuera'}")
    if r["secretos_comprobados"]:
        print(f"  comprobado que no aparece el valor de: {', '.join(r['secretos_comprobados'])}")
    else:
        print(f"  no encontré claves en {hermes / '.env'} con las que comparar; sí se revisaron nombres y formas de clave")
    print(f"  sha256: {r['sha256']}")
    if r["avisos"]:
        print("  Rastros tuyos dentro del paquete (no lo bloquean; decide tú):")
        for av in r["avisos"]:
            print(f"    - {av}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
