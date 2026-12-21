"""Instaladores nativos (Windows, macOS, Debian y Arch): se arman del paquete para compartir."""

import hashlib
import importlib.util
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


def _modulo(nombre):
    spec = importlib.util.spec_from_file_location(nombre, RAIZ / "instalar" / f"{nombre}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


instaladores = _modulo("instaladores")
empaquetar = _modulo("empaquetar")
FLUJO = RAIZ / ".github" / "workflows" / "instaladores.yml"
BASH = shutil.which("bash") if os.name != "nt" else None
DPKG = shutil.which("dpkg-deb")


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp())
        cls.addClassCleanup(shutil.rmtree, cls.dir, ignore_errors=True)
        cls.zip = cls.dir / "Weave-1.2.3.zip"
        empaquetar.armar(cls.zip, RAIZ)          # el paquete de verdad, del último commit
        cls.archivos = instaladores.leer_paquete(cls.zip)

    def salida(self):
        d = Path(tempfile.mkdtemp(dir=self.dir))
        return d


class TestPaquete(Base):
    def test_version(self):
        self.assertEqual(instaladores.validar_version("v0.3.0"), "0.3.0")
        self.assertEqual(instaladores.validar_version(" 12.0.7 "), "12.0.7")
        for mala in ("", "1.2", "1.2.3-rc1", "1.2.3; rm -rf /", "$(id)", "1.2.3\n4", "latest", None):
            with self.subTest(mala=mala), self.assertRaises(instaladores.ErrorInstalador):
                instaladores.validar_version(mala)
        self.assertRegex(instaladores.version_de_weave(), r"^\d+\.\d+\.\d+$")

    def test_lee_el_paquete_de_verdad(self):
        self.assertIn("Weave/weave/__init__.py", self.archivos)
        self.assertTrue(self.archivos["instalar-mac.sh"][1])              # ejecutable
        self.assertFalse(self.archivos["Weave/weave/__init__.py"][1])
        self.assertFalse(any(k.startswith(("Weave/data/", "Weave/.git/")) for k in self.archivos))

    def test_rechaza_lo_que_no_es_un_paquete_de_weave(self):
        def zip_con(nombres):
            ruta = self.salida() / "x.zip"
            with zipfile.ZipFile(ruta, "w") as z:
                for n in nombres:
                    z.writestr(n, "x")
            return ruta

        buenos = ["Weave-paquete/Weave/weave/__init__.py", "Weave-paquete/Weave/instalar/macos/instalar.sh",
                  "Weave-paquete/instalar-mac.sh", "Weave-paquete/INSTALAR.cmd", "Weave-paquete/instalar-paquete.ps1"]
        self.assertEqual(len(instaladores.leer_paquete(zip_con(buenos))), 5)
        for malo in ("Weave-paquete/../fuera.txt", "/etc/passwd", "otra-carpeta/x", "Weave-paquete\\..\\x", "suelto.txt"):
            with self.subTest(malo=malo), self.assertRaisesRegex(instaladores.ErrorInstalador, "ruta que no es suya"):
                instaladores.leer_paquete(zip_con(buenos + [malo]))
        with self.assertRaisesRegex(instaladores.ErrorInstalador, "no parece un paquete de Weave"):
            instaladores.leer_paquete(zip_con(buenos[:-1]))
        with self.assertRaisesRegex(instaladores.ErrorInstalador, "No existe el paquete"):
            instaladores.leer_paquete(self.dir / "no-esta.zip")
        roto = self.salida() / "roto.zip"
        roto.write_bytes(b"esto no es un zip")
        with self.assertRaisesRegex(instaladores.ErrorInstalador, "no es un ZIP válido"):
            instaladores.leer_paquete(roto)


class TestLinux(Base):
    def test_arbol(self):
        raiz = instaladores.arbol_linux(self.archivos, self.salida() / "raiz")
        for rel, modo in (("usr/bin/weave", 0o755), ("usr/bin/weave-instalar", 0o755), ("usr/share/applications/weave.desktop", 0o644),
                          ("usr/share/doc/weave-cli/LEEME.md", 0o644), ("usr/share/weave-cli/paquete/instalar-mac.sh", 0o755),
                          ("usr/share/weave-cli/paquete/Weave/weave/__init__.py", 0o644)):
            with self.subTest(rel=rel):
                self.assertEqual((raiz / rel).stat().st_mode & 0o777, modo)
        for f in ("usr/bin/weave", "usr/bin/weave-instalar"):
            self.assertNotIn(b"\r", (raiz / f).read_bytes())
        self.assertIn("Exec=weave app", (raiz / "usr/share/applications/weave.desktop").read_text(encoding="utf-8"))

    @unittest.skipUnless(BASH, "sin bash")
    def test_el_lanzador_pasa_la_orden_al_weave_del_usuario_o_lo_instala(self):
        raiz = instaladores.arbol_linux(self.archivos, self.salida() / "raiz")
        casa = self.salida()
        propio = casa / "weave-propio"
        propio.write_text('#!/bin/sh\necho "propio: $*"\n', encoding="utf-8")
        propio.chmod(0o755)
        entorno = dict(os.environ, HOME=str(casa), WEAVE_BIN=str(propio))
        r = subprocess.run(["sh", str(raiz / "usr/bin/weave"), "hoy", "--x"], capture_output=True, text=True, env=entorno, stdin=subprocess.DEVNULL, timeout=60)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "propio: hoy --x"))
        # sin Weave instalado llama al instalador (aquí, uno falso que no deja el comando)
        (raiz / "usr/bin/weave-instalar").write_text("#!/bin/sh\necho instalando\n", encoding="utf-8")
        r = subprocess.run(["sh", str(raiz / "usr/bin/weave"), "app"], capture_output=True, text=True,
                           env=dict(entorno, WEAVE_BIN=str(casa / "no-esta")), stdin=subprocess.DEVNULL, timeout=60)
        self.assertEqual(r.returncode, 1)
        self.assertIn("instalando", r.stdout)
        self.assertIn("Repite: weave-instalar", r.stdout)

    @unittest.skipUnless(BASH, "sin bash")
    def test_el_instalador_simula_sin_tocar_nada_y_no_corre_como_root(self):
        raiz = instaladores.arbol_linux(self.archivos, self.salida() / "raiz")
        casa = self.salida()
        entorno = dict(os.environ, HOME=str(casa), WEAVE_PAQUETE=str(raiz / "usr/share/weave-cli/paquete"), WEAVE_COMO_ROOT="1")
        r = subprocess.run(["sh", str(raiz / "usr/bin/weave-instalar"), "--simular", "--si"], capture_output=True, text=True,
                           env=entorno, stdin=subprocess.DEVNULL, timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout[-800:] + r.stderr[-400:])
        self.assertIn("(simulación: no se cambió nada)", r.stdout)
        self.assertEqual(list(casa.iterdir()), [])
        if hasattr(os, "geteuid") and os.geteuid() == 0:   # como root se niega: Weave es por usuario
            entorno.pop("WEAVE_COMO_ROOT")
            r = subprocess.run(["sh", str(raiz / "usr/bin/weave-instalar"), "--simular"], capture_output=True, text=True, env=entorno, stdin=subprocess.DEVNULL, timeout=60)
            self.assertEqual(r.returncode, 1)
            self.assertIn("sin sudo", r.stdout)

    def test_control_de_debian(self):
        c = instaladores.control_deb("1.2.3", 1500)
        for linea in ("Package: weave-cli", "Version: 1.2.3", "Architecture: all", "Depends: bash, git, curl", "Installed-Size: 1500"):
            self.assertIn(linea + "\n", c)
        self.assertTrue(c.endswith("\n"))
        self.assertNotIn("\n\n", c)                                       # una línea en blanco corta el control

    @unittest.skipUnless(DPKG, "sin dpkg-deb")
    def test_deb_de_verdad(self):
        d = instaladores.deb(self.archivos, self.salida(), "1.2.3")
        self.assertEqual(d.name, "weave-cli_1.2.3_all.deb")
        campo = lambda c: subprocess.run([DPKG, "-f", str(d), c], capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual((campo("Package"), campo("Version"), campo("Architecture")), ("weave-cli", "1.2.3", "all"))
        lista = subprocess.run([DPKG, "-c", str(d)], capture_output=True, text=True, check=True).stdout
        self.assertRegex(lista, r"-rwxr-xr-x root/root\s+\d+ \S+ \S+ \./usr/bin/weave\n")
        self.assertIn("./usr/share/weave-cli/paquete/Weave/weave/__init__.py", lista)
        self.assertNotIn("DEBIAN", lista)

    def test_sin_dpkg_lo_dice(self):
        with self.assertRaisesRegex(instaladores.ErrorInstalador, "No encuentro dpkg-deb"):
            instaladores.deb(self.archivos, self.salida(), "1.2.3", dpkg="dpkg-deb-que-no-existe")

    def test_arch(self):
        c = instaladores.arch(self.archivos, self.salida(), "1.2.3")
        self.assertEqual(sorted(p.name for p in c.iterdir()), ["PKGBUILD", "weave-cli-1.2.3.tar.gz"])
        pk = (c / "PKGBUILD").read_text(encoding="utf-8")
        fuente = (c / "weave-cli-1.2.3.tar.gz").read_bytes()
        for trozo in ("pkgname=weave-cli\n", "pkgver=1.2.3\n", "arch=('any')\n", "depends=('bash' 'git' 'curl' 'python')\n",
                      'source=("weave-cli-1.2.3.tar.gz")\n', f"sha256sums=('{hashlib.sha256(fuente).hexdigest()}')\n",
                      'cp -a "$srcdir/raiz/." "$pkgdir/"'):
            self.assertIn(trozo, pk)
        with tarfile.open(fileobj=io.BytesIO(fuente)) as tar:
            miembros = {m.name: m for m in tar}
        self.assertEqual(miembros["raiz/usr/bin/weave"].mode & 0o777, 0o755)
        self.assertEqual((miembros["raiz/usr/bin/weave"].uname, miembros["raiz/usr/bin/weave"].uid), ("root", 0))
        self.assertIn("raiz/usr/share/weave-cli/paquete/Weave/weave/__init__.py", miembros)
        self.assertTrue(all(n == "raiz" or n.startswith("raiz/") for n in miembros))


class TestWindowsYMac(Base):
    def test_windows(self):
        c = instaladores.windows(self.archivos, self.salida(), "1.2.3")
        crudo = (c / "weave.iss").read_bytes()
        self.assertTrue(crudo.startswith(b"\xef\xbb\xbf"))                # Inno Setup solo lee UTF-8 con BOM
        self.assertNotIn(b"\n", crudo.replace(b"\r\n", b""))
        t = crudo.decode("utf-8-sig")
        for trozo in ("AppVersion=1.2.3", "OutputBaseFilename=Weave-Setup-1.2.3", "PrivilegesRequired=lowest", "CreateAppDir=no",
                      'Source: "paquete\\*"; DestDir: "{tmp}\\Weave-paquete"', '"{tmp}\\Weave-paquete\\INSTALAR.cmd"; Flags: waituntilterminated; Check: ConVentana',
                      "{param:ARGUMENTOS|-Si}", "Check: EnSilencio", "AppId={{5B0E6C1A-"):
            with self.subTest(trozo=trozo):
                self.assertIn(trozo, t)
        self.assertTrue((c / "paquete" / "INSTALAR.cmd").is_file())
        self.assertTrue((c / "paquete" / "Weave" / "instalar" / "windows" / "instalar.ps1").is_file())
        self.assertIn(b"\r\n", (c / "paquete" / "INSTALAR.cmd").read_bytes())   # los de Windows llegan con CRLF

    def test_macos(self):
        c = instaladores.macos(self.archivos, self.salida(), "1.2.3")
        comando = c / "dmg" / "Instalar Weave.command"
        self.assertEqual(comando.stat().st_mode & 0o777, 0o755)
        self.assertNotIn(b"\r", comando.read_bytes())
        self.assertIn('exec bash "Weave-paquete/instalar-mac.sh" "$@"', comando.read_text(encoding="utf-8"))
        self.assertTrue((c / "dmg" / "Weave-paquete" / "Weave" / "weave" / "__init__.py").is_file())
        orden = instaladores.orden_dmg(c, "1.2.3")
        self.assertEqual(orden[:4], ["hdiutil", "create", "-volname", "Weave 1.2.3"])
        self.assertTrue(orden[-1].endswith("Weave-1.2.3.dmg"))

    @unittest.skipUnless(BASH, "sin bash")
    def test_el_comando_de_mac_simula(self):
        c = instaladores.macos(self.archivos, self.salida(), "1.2.3")
        casa = self.salida()
        r = subprocess.run([BASH, str(c / "dmg" / "Instalar Weave.command"), "--simular", "--si"], capture_output=True, text=True,
                           env=dict(os.environ, HOME=str(casa), WEAVE_SO="Darwin"), stdin=subprocess.DEVNULL, timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout[-800:] + r.stderr[-400:])
        self.assertIn("(simulación: no se cambió nada)", r.stdout)
        self.assertEqual(list(casa.iterdir()), [])

    def test_main(self):
        salida = self.salida()
        self.assertEqual(instaladores.main(["windows", str(self.zip), "--version", "v1.2.3", "--salida", str(salida)]), 0)
        self.assertTrue((salida / "windows" / "weave.iss").is_file())
        self.assertEqual(instaladores.main(["macos", str(self.zip), "--version", "malo", "--salida", str(salida)]), 1)
        self.assertEqual(instaladores.main(["arch", str(self.dir / "no-esta.zip"), "--salida", str(salida)]), 1)


class TestFlujo(unittest.TestCase):
    """El flujo de GitHub Actions: lo ejecuta GitHub, aquí solo se mira que no se desvíe."""

    def test_arma_los_cuatro_y_no_pide_secretos(self):
        t = FLUJO.read_text(encoding="utf-8")
        self.assertNotIn("\t", t)
        for sistema in instaladores.SISTEMAS:
            self.assertIn(f"instalar/instaladores.py {sistema} ", t)
        for trozo in ("windows-latest", "macos-latest", "container: archlinux:base-devel", "makepkg -f", "hdiutil create", "weave.iss",
                      "types: [published]", "workflow_dispatch:", "gh release upload", "SHA256SUMS.txt"):
            with self.subTest(trozo=trozo):
                self.assertIn(trozo, t)
        self.assertNotIn("secrets.", t)                                   # ni claves ni tokens guardados
        self.assertNotIn("pull_request_target", t)
        # nada de lo que escribe una persona (etiqueta, entradas) se pega en un script: va por variables de entorno
        for linea in t.splitlines():
            if "${{" in linea and ("inputs." in linea or "github.event." in linea):
                self.assertRegex(linea, r"^\s+[A-Z_]+: \$\{\{ [^}]+ \}\}$", linea)

    def test_el_token_solo_llega_a_quien_baja_o_sube_de_la_release(self):
        t = FLUJO.read_text(encoding="utf-8")
        self.assertIn("permissions:\n  contents: read\n", t)              # de fábrica solo lee
        # escriben los cuatro que adjuntan su instalador y el de las sumas; el de los tests, no
        self.assertEqual(t.count("contents: write"), 5)
        self.assertLess(t.index("  debian:"), t.index("contents: write"))
        # el token no se queda en el clon, donde lo leería cualquier cosa que se instale después
        self.assertEqual(t.count("actions/checkout@"), t.count("\n          persist-credentials: false\n"))
        self.assertGreater(t.count("actions/checkout@"), 4)
        # y solo lo reciben pasos que hablan con la release
        pasos = re.split(r"\n      - ", t)
        con_token = [p for p in pasos if "GH_TOKEN" in p]
        self.assertTrue(con_token)
        for paso in con_token:
            self.assertRegex(paso, r"gh release (upload|download)|scripts/paquete\.sh", paso)

    def test_no_depende_del_almacen_de_artefactos(self):
        """La cuota de artefactos es de la cuenta y puede estar llena: ningún trabajo espera un artefacto de otro."""
        t = FLUJO.read_text(encoding="utf-8")
        self.assertNotIn("download-artifact", t)
        pasos = [p for p in re.split(r"\n      - ", t) if "upload-artifact" in p]
        self.assertEqual(len(pasos), 4)
        for paso in pasos:
            self.assertIn("continue-on-error: true", paso)                # sin sitio, el trabajo sigue en verde
            self.assertIn("if: env.ETIQUETA == ''", paso)                 # con release, va directo a la release
        self.assertEqual(t.count("bash .github/scripts/paquete.sh"), 4)

    def test_el_script_del_paquete(self):
        guion = FLUJO.parent.parent / "scripts" / "paquete.sh"
        t = guion.read_text(encoding="utf-8")
        self.assertNotIn("\r", t)
        self.assertIn("set -euo pipefail", t)
        self.assertIn("gh release download", t)
        self.assertIn("instalar/empaquetar.py --sin-modulos", t)
        if not BASH or not shutil.which("git"):
            self.skipTest("hace falta bash y git")
        with tempfile.TemporaryDirectory() as d:
            # sin etiqueta arma el paquete del código, y el generador lo reconoce
            entorno = {**os.environ, "VERSION": "9.9.9", "ETIQUETA": "", "PYTHON": sys.executable, "DIST": d}
            r = subprocess.run([BASH, str(guion)], cwd=RAIZ, env=entorno, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue(instaladores.leer_paquete(Path(d) / "Weave-9.9.9.zip"))
            sin_version = {k: v for k, v in entorno.items() if k != "VERSION"}
            r = subprocess.run([BASH, str(guion)], cwd=RAIZ, env=sin_version, capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)                          # sin versión no hace nada

            # con etiqueta sin ZIP previo: arma el paquete y solo debian lo adjunta a la release
            falso_bin = Path(d) / "bin"
            falso_bin.mkdir()
            registro = Path(d) / "gh.log"
            gh_falso = falso_bin / "gh"
            gh_falso.write_text(
                "#!/usr/bin/env bash\n"
                "echo \"$*\" >> \"$GH_LOG\"\n"
                "if [ \"$1\" = release ] && [ \"$2\" = view ]; then\n"
                "  printf '%s' \"${GH_ACTIVOS:-}\"\n"
                "  exit 0\n"
                "fi\n"
                "if [ \"$1\" = release ] && [ \"$2\" = download ]; then\n"
                "  cp \"$GH_ZIP_EXISTENTE\" \"$DIST/Weave-9.9.9.zip\"\n"
                "  exit 0\n"
                "fi\n"
                "exit 0\n",
                encoding="utf-8",
            )
            gh_falso.chmod(0o755)

            dist_sin = Path(d) / "sin_zip"
            ent_debian = {
                **entorno,
                "DIST": str(dist_sin),
                "ETIQUETA": "v9.9.9",
                "GITHUB_REPOSITORY": "ejemplo/WeaveCLI",
                "GITHUB_JOB": "debian",
                "PATH": f"{falso_bin}{os.pathsep}{os.environ.get('PATH', '')}",
                "GH_LOG": str(registro),
                "GH_ACTIVOS": "",
            }
            r = subprocess.run([BASH, str(guion)], cwd=RAIZ, env=ent_debian, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue(instaladores.leer_paquete(dist_sin / "Weave-9.9.9.zip"))
            llamadas = registro.read_text(encoding="utf-8")
            self.assertIn("release upload v9.9.9", llamadas)

            # otro trabajo (p. ej. arch) no vuelve a subirlo
            registro.write_text("", encoding="utf-8")
            dist_arch = Path(d) / "arch_sin_zip"
            r = subprocess.run(
                [BASH, str(guion)],
                cwd=RAIZ,
                env={**ent_debian, "DIST": str(dist_arch), "GITHUB_JOB": "arch"},
                capture_output=True,
                text=True,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertNotIn("release upload", registro.read_text(encoding="utf-8"))

            # si el ZIP ya existe en la release, lo descarga y no lo vuelve a subir
            registro.write_text("", encoding="utf-8")
            dist_con = Path(d) / "con_zip"
            r = subprocess.run(
                [BASH, str(guion)],
                cwd=RAIZ,
                env={
                    **ent_debian,
                    "DIST": str(dist_con),
                    "GH_ACTIVOS": "Weave-9.9.9.zip\n",
                    "GH_ZIP_EXISTENTE": str(dist_sin / "Weave-9.9.9.zip"),
                },
                capture_output=True,
                text=True,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            llamadas = registro.read_text(encoding="utf-8")
            self.assertIn("release download v9.9.9", llamadas)
            self.assertNotIn("release upload", llamadas)


if __name__ == "__main__":
    unittest.main()
