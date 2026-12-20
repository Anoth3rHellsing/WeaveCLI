"""Arma los instaladores nativos de Weave a partir del paquete para compartir (el ZIP de empaquetar.py).

    python instalar/instaladores.py deb     dist/Weave-0.3.0.zip   -> dist/instaladores/weave-cli_0.3.0_all.deb (con dpkg-deb)
    python instalar/instaladores.py arch    dist/Weave-0.3.0.zip   -> dist/instaladores/arch/   PKGBUILD + fuente (el paquete lo hace makepkg)
    python instalar/instaladores.py windows dist/Weave-0.3.0.zip   -> dist/instaladores/windows/ weave.iss + paquete (el .exe lo hace Inno Setup)
    python instalar/instaladores.py macos   dist/Weave-0.3.0.zip   -> dist/instaladores/macos/  carpeta del .dmg (lo hace hdiutil)
    --version X.Y.Z   la versión del instalador (por defecto, la de weave/version.py)
    --salida DIR      otra carpeta de salida

Quien los arma de verdad es GitHub Actions (.github/workflows/instaladores.yml): cada sistema
tiene su herramienta (Inno Setup, hdiutil, dpkg-deb, makepkg) y solo existe en su máquina.

Por qué instaladores y no un binario congelado (PyInstaller y parecidos): Weave se instala por
usuario como un repositorio git que se actualiza solo (`weave actualizar`), se mejora a sí mismo
en ramas y guarda sus datos dentro. Un binario congelado rompería las tres cosas. Así que cada
«ejecutable» lleva el mismo paquete y llama al instalador de siempre: copia Weave a la carpeta
del usuario, prepara Hermes y deja el comando `weave`.

Solo librería estándar. No lleva claves: el ZIP ya pasó la revisión de empaquetar.py.
"""

import argparse
import hashlib
import io
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path, PurePosixPath

RAIZ = Path(__file__).resolve().parent.parent
CARPETA_ZIP = "Weave-paquete"          # la de empaquetar.py
NOMBRE = "weave-cli"                   # el del paquete en Linux («weave» a secas ya es de otros programas)
COMPARTIDO = f"usr/share/{NOMBRE}"
PROYECTO = "https://github.com/Anoth3rHellsing/WeaveCLI"
MANTENEDOR = "Weave <weave@localhost>"
RESUMEN = "Weave: orquestación de modelos sobre Hermes Agent"
VERSION_VALIDA = re.compile(r"\d{1,4}\.\d{1,4}\.\d{1,4}")
# Identifica a Weave ante Windows entre una versión del instalador y la siguiente: no se cambia.
ID_WINDOWS = "{{5B0E6C1A-7A1D-4E0B-9B52-6E1F3D8C2A47}"
SISTEMAS = ("deb", "arch", "windows", "macos")

LANZADOR = f"""#!/bin/sh
# Weave (paquete {NOMBRE}). Weave se instala por usuario: vive en ~/Weave, con sus datos y sus
# actualizaciones (weave actualizar). Este lanzador lo instala la primera vez y, después, le
# pasa la orden al Weave del usuario.
PROPIO="${{WEAVE_BIN:-$HOME/.local/bin/weave}}"
if [ -x "$PROPIO" ]; then exec "$PROPIO" "$@"; fi
echo "Weave todavía no está instalado para $(id -un): lo instalo ahora en ~/Weave."
"$(dirname "$0")/weave-instalar" || exit $?
if [ ! -x "$PROPIO" ]; then echo "La instalación no dejó el comando weave. Repite: weave-instalar"; exit 1; fi
if [ $# -gt 0 ]; then exec "$PROPIO" "$@"; fi
exit 0
"""

INSTALAR = f"""#!/bin/sh
# Instala Weave para el usuario que lo ejecuta (no hace falta ser root): copia el paquete a
# ~/Weave y llama al instalador de Weave. Admite --simular, --si y --destino DIR.
PAQUETE="${{WEAVE_PAQUETE:-/{COMPARTIDO}/paquete}}"
if [ "$(id -u)" = 0 ] && [ -z "${{WEAVE_COMO_ROOT:-}}" ]; then
  echo "Weave se instala por usuario: ejecútalo con tu usuario, sin sudo."; exit 1
fi
exec bash "$PAQUETE/instalar-mac.sh" "$@"
"""

ESCRITORIO = """[Desktop Entry]
Type=Application
Name=Weave
Comment=Reparte tareas de programación entre modelos, sobre Hermes Agent
Exec=weave app
Terminal=true
Categories=Development;
"""

LEEME_LINUX = f"""# Weave en Linux (paquete {NOMBRE})

Este paquete deja en el sistema el instalador de Weave y dos comandos:

- `weave`: la primera vez instala Weave para tu usuario en `~/Weave`; después es el Weave de
  siempre (`weave app`, `weave panel`, `weave hoy`…).
- `weave-instalar`: el instalador, por si quieres repetirlo (`--simular` enseña lo que haría).

Weave vive en tu carpeta personal porque se actualiza solo (`weave actualizar`) y guarda ahí
sus datos. Desinstalar el paquete no borra `~/Weave`: para eso,
`bash ~/Weave/instalar/macos/desinstalar.sh`.

Necesita Hermes Agent (el instalador ofrece instalarlo) y tus claves de API, que van en
`~/.hermes/.env`. El paquete no trae ninguna clave.

{PROYECTO}
"""

COMANDO_MAC = f"""#!/bin/bash
# Doble clic: instala Weave en este Mac (lo copia a ~/Weave y prepara Hermes, preguntando).
# Si macOS dice que no puede abrirlo porque es de un desarrollador no identificado:
# clic derecho sobre este archivo, «Abrir», y otra vez «Abrir».
cd "$(dirname "$0")" && exec bash "{CARPETA_ZIP}/instalar-mac.sh" "$@"
"""


class ErrorInstalador(Exception):
    pass


def validar_version(version):
    version = str(version or "").strip().removeprefix("v")
    if not VERSION_VALIDA.fullmatch(version):
        raise ErrorInstalador(f"Versión no válida: «{version}». Tiene que ser X.Y.Z.")
    return version


def version_de_weave(raiz=RAIZ):
    m = re.search(r'(?m)^VERSION = "([^"]*)"', (Path(raiz) / "weave" / "version.py").read_text(encoding="utf-8"))
    if not m:
        raise ErrorInstalador("No encuentro la línea VERSION en weave/version.py.")
    return validar_version(m.group(1))


def leer_paquete(zip_):
    """{ruta dentro de Weave-paquete: (bytes, ejecutable)} del ZIP, comprobado: es un paquete de
    Weave y ninguna ruta sale de su carpeta (el ZIP puede venir descargado de una release)."""
    zip_ = Path(zip_)
    if not zip_.is_file():
        raise ErrorInstalador(f"No existe el paquete {zip_}. Ármalo antes: python instalar/empaquetar.py --salida {zip_}")
    archivos = {}
    try:
        with zipfile.ZipFile(zip_) as z:
            for info in z.infolist():
                if info.is_dir():
                    continue
                ruta = PurePosixPath(info.filename)
                if ruta.is_absolute() or ".." in ruta.parts or "\\" in info.filename or ruta.parts[0] != CARPETA_ZIP or len(ruta.parts) < 2:
                    raise ErrorInstalador(f"El paquete trae una ruta que no es suya: {info.filename!r}")
                modo = (info.external_attr >> 16) & 0o777
                archivos["/".join(ruta.parts[1:])] = (z.read(info), bool(modo & 0o100) or ruta.suffix in (".sh", ".command"))
    except zipfile.BadZipFile as e:
        raise ErrorInstalador(f"{zip_} no es un ZIP válido: {e}")
    for hace_falta in ("Weave/weave/__init__.py", "Weave/instalar/macos/instalar.sh", "instalar-mac.sh", "INSTALAR.cmd",
                       "instalar-paquete.ps1"):
        if hace_falta not in archivos:
            raise ErrorInstalador(f"{zip_} no parece un paquete de Weave: falta {hace_falta}.")
    return archivos


def _escribir(destino, datos, ejecutable=False):
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_bytes(datos if isinstance(datos, bytes) else datos.encode("utf-8"))
    destino.chmod(0o755 if ejecutable else 0o644)


def _volcar(archivos, carpeta):
    for rel, (datos, ejecutable) in archivos.items():
        _escribir(carpeta / rel, datos, ejecutable)


def _limpia(carpeta):
    carpeta = Path(carpeta)
    if carpeta.exists():
        shutil.rmtree(carpeta)
    carpeta.mkdir(parents=True)
    return carpeta


def arbol_linux(archivos, raiz):
    """El árbol que instala el paquete de Linux, igual en Debian y en Arch."""
    raiz = _limpia(raiz)
    _volcar(archivos, raiz / COMPARTIDO / "paquete")
    _escribir(raiz / "usr/bin/weave", LANZADOR, True)
    _escribir(raiz / "usr/bin/weave-instalar", INSTALAR, True)
    _escribir(raiz / "usr/share/applications/weave.desktop", ESCRITORIO)
    _escribir(raiz / f"usr/share/doc/{NOMBRE}/LEEME.md", LEEME_LINUX)
    for d in [raiz, *raiz.rglob("*")]:
        if d.is_dir():
            d.chmod(0o755)
    return raiz


def control_deb(version, kib):
    return (f"Package: {NOMBRE}\nVersion: {version}\nSection: devel\nPriority: optional\nArchitecture: all\n"
            "Depends: bash, git, curl\nRecommends: python3 (>= 3.12), python3-venv\n"
            f"Installed-Size: {kib}\nMaintainer: {MANTENEDOR}\nHomepage: {PROYECTO}\n"
            f"Description: {RESUMEN}\n"
            " Reparte tareas de programación entre modelos (Claude, DeepSeek y cualquier\n"
            " proveedor de Hermes Agent) gastando los menos tokens posibles.\n"
            " .\n"
            " Weave se instala por usuario: el comando weave lo instala en ~/Weave la\n"
            " primera vez. Necesita Hermes Agent y tus propias claves de API.\n")


def deb(archivos, salida, version, dpkg="dpkg-deb"):
    """El .deb (Debian, Ubuntu y derivadas). Necesita dpkg-deb."""
    if not shutil.which(dpkg):
        raise ErrorInstalador("No encuentro dpkg-deb: el .deb se arma en Debian o Ubuntu (o en GitHub Actions).")
    salida = Path(salida)
    raiz = arbol_linux(archivos, salida / "deb" / "raiz")
    kib = sum(f.stat().st_size for f in raiz.rglob("*") if f.is_file()) // 1024 + 1
    _escribir(raiz / "DEBIAN/control", control_deb(version, kib))
    (raiz / "DEBIAN").chmod(0o755)
    destino = salida / f"{NOMBRE}_{version}_all.deb"
    r = subprocess.run([dpkg, "--root-owner-group", "--build", str(raiz), str(destino)], capture_output=True, text=True)
    if r.returncode != 0:
        raise ErrorInstalador(f"dpkg-deb falló: {(r.stderr or r.stdout).strip()[:400]}")
    return destino


def pkgbuild(version, fuente, sha256):
    return f"""# Paquete de Arch Linux de Weave. Lo genera instalar/instaladores.py: no lo edites a mano.
pkgname={NOMBRE}
pkgver={version}
pkgrel=1
pkgdesc="{RESUMEN}"
arch=('any')
url="{PROYECTO}"
license=('custom:sin licencia publicada')
depends=('bash' 'git' 'curl' 'python')
source=("{fuente}")
sha256sums=('{sha256}')

package() {{
  cp -a "$srcdir/raiz/." "$pkgdir/"
}}
"""


def arch(archivos, salida, version):
    """PKGBUILD y su fuente (el árbol ya armado). El .pkg.tar.zst lo hace `makepkg` en Arch."""
    carpeta = _limpia(Path(salida) / "arch")
    raiz = arbol_linux(archivos, carpeta / "raiz")
    fuente = f"{NOMBRE}-{version}.tar.gz"
    crudo = io.BytesIO()
    with tarfile.open(fileobj=crudo, mode="w:gz") as tar:
        for f in sorted([raiz, *raiz.rglob("*")]):
            info = tar.gettarinfo(str(f), arcname="raiz/" + f.relative_to(raiz).as_posix() if f != raiz else "raiz")
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            if f.is_file():
                with f.open("rb") as fh:
                    tar.addfile(info, fh)
            else:
                tar.addfile(info)
    (carpeta / fuente).write_bytes(crudo.getvalue())
    shutil.rmtree(raiz)
    (carpeta / "PKGBUILD").write_text(pkgbuild(version, fuente, hashlib.sha256(crudo.getvalue()).hexdigest()), encoding="utf-8")
    return carpeta


def iss(version):
    """El guion de Inno Setup. El instalador no instala nada por sí mismo: saca el paquete a una
    carpeta temporal y abre INSTALAR.cmd, el de siempre (por usuario, preguntando). En silencio
    (/VERYSILENT) llama al .ps1 con /ARGUMENTOS="…" (por defecto -Si)."""
    return f"""; Instalador de Weave para Windows. Lo genera instalar/instaladores.py: no lo edites a mano.
[Setup]
AppId={ID_WINDOWS}
AppName=Weave
AppVersion={version}
AppPublisher=Weave
AppPublisherURL={PROYECTO}
CreateAppDir=no
Uninstallable=no
PrivilegesRequired=lowest
OutputDir=.
OutputBaseFilename=Weave-Setup-{version}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
DisableWelcomePage=no

[Languages]
Name: "es"; MessagesFile: "compiler:Languages\\Spanish.isl"

[Messages]
es.WelcomeLabel2=Este asistente abre el instalador de [name/ver]: copia Weave a tu carpeta de usuario y prepara Hermes Agent, preguntando antes de cada cosa.%n%nNecesitas tus propias claves de API. El instalador no trae ninguna.

[Files]
Source: "paquete\\*"; DestDir: "{{tmp}}\\{CARPETA_ZIP}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Run]
Filename: "{{tmp}}\\{CARPETA_ZIP}\\INSTALAR.cmd"; Flags: waituntilterminated; Check: ConVentana
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{{tmp}}\\{CARPETA_ZIP}\\instalar-paquete.ps1"" {{param:ARGUMENTOS|-Si}}"; Flags: waituntilterminated runhidden; Check: EnSilencio

[Code]
function EnSilencio: Boolean;
begin
  Result := WizardSilent;
end;

function ConVentana: Boolean;
begin
  Result := not WizardSilent;
end;
"""


def windows(archivos, salida, version):
    """Carpeta lista para `iscc weave.iss`, que deja Weave-Setup-X.Y.Z.exe a su lado."""
    carpeta = _limpia(Path(salida) / "windows")
    _volcar(archivos, carpeta / "paquete")
    # Inno Setup lee el guion como UTF-8 solo si lleva BOM; con CRLF, como todo lo de Windows.
    (carpeta / "weave.iss").write_bytes(b"\xef\xbb\xbf" + iss(version).replace("\n", "\r\n").encode("utf-8"))
    return carpeta


def macos(archivos, salida, version):
    """Carpeta que `hdiutil` convierte en Weave-X.Y.Z.dmg: el paquete y un .command de doble clic."""
    carpeta = _limpia(Path(salida) / "macos")
    _volcar(archivos, carpeta / "dmg" / CARPETA_ZIP)
    _escribir(carpeta / "dmg" / "Instalar Weave.command", COMANDO_MAC, True)
    return carpeta


def orden_dmg(carpeta, version):
    """La orden que arma el .dmg en un Mac."""
    return ["hdiutil", "create", "-volname", f"Weave {version}", "-srcfolder", str(Path(carpeta) / "dmg"), "-ov",
            "-format", "UDZO", str(Path(carpeta) / f"Weave-{version}.dmg")]


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("sistema", choices=SISTEMAS)
    p.add_argument("zip", help="el paquete de instalar/empaquetar.py")
    p.add_argument("--version", help="X.Y.Z (por defecto, la de weave/version.py)")
    p.add_argument("--salida", help="carpeta de salida (por defecto dist/instaladores)")
    a = p.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    salida = Path(a.salida) if a.salida else RAIZ / "dist" / "instaladores"
    try:
        version = validar_version(a.version) if a.version else version_de_weave()
        archivos = leer_paquete(a.zip)
        if a.sistema == "deb":
            print(f"Paquete de Debian: {deb(archivos, salida, version)}")
        elif a.sistema == "arch":
            c = arch(archivos, salida, version)
            print(f"Paquete de Arch, por armar: cd {c} && makepkg -f")
        elif a.sistema == "windows":
            c = windows(archivos, salida, version)
            print(f"Instalador de Windows, por armar: cd {c} && iscc weave.iss")
        else:
            c = macos(archivos, salida, version)
            print("Imagen de macOS, por armar: " + " ".join(f'"{x}"' if " " in x else x for x in orden_dmg(c, version)))
    except ErrorInstalador as e:
        print(f"Error: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
