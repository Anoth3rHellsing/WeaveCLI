"""El paquete para compartir: lleva solo lo versionado, nunca claves ni datos, y su instalador simula bien."""

import importlib.util
import os
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("empaquetar", RAIZ / "instalar" / "empaquetar.py")
empaquetar = importlib.util.module_from_spec(spec)
spec.loader.exec_module(empaquetar)

POWERSHELL = shutil.which("powershell") if os.name == "nt" else None


def _bash():
    """Un bash que funcione (en Windows, el de Git; el de System32 es WSL y puede no estar)."""
    for b in filter(None, [shutil.which("bash"), r"C:\Program Files\Git\bin\bash.exe"]):
        try:
            if subprocess.run([b, "-c", "true"], capture_output=True, timeout=20).returncode == 0:
                return b
        except (OSError, subprocess.TimeoutExpired):
            pass
    return None


BASH = _bash()
# Con forma de clave, pero armadas aquí: escritas enteras, este mismo archivo no pasaría la revisión.
CLAVE_FALSA = "sk-" + "ant-" + "api03-" + "Zx9" * 12
PRIVADA_FALSA = "-----BEGIN " + "RSA PRIVATE KEY-----"

WEAVE_FALSO = {
    "weave/__init__.py": "",
    "weave/nucleo.py": "VERSION = 1\n",
    "instalar/windows/instalar.ps1": "# instalador\n",
    "instalar/windows/paquete/INSTALAR.cmd": "@echo off\n",
    "instalar/windows/paquete/instalar-paquete.ps1": "# del paquete\n",
    "instalar/windows/paquete/LEEME.txt": "Léeme\n",
    "instalar/macos/paquete/instalar-mac.sh": "#!/bin/bash\n",
    "PLAN.md": "# Plan\nNota privada: gasté 23,88 USD en la tarea 8.\n",
    "docs/informe.md": "informe privado\n",
    "bugs/paquete-1.md": "bug privado\n",
    ".claude/launch.json": "{}\n",
    "AGENTS.md": "reglas\n",
    ".gitignore": "data/\n.env\nmuestras/\n",
}
SIN_VERSIONAR = {
    ".env": "ANTHROPIC_API_KEY=valor-que-no-debe-salir\n",
    "data/weave.db": "base",
    "muestras/uso.json": "{}",
    "apunte.txt": "sin añadir a git",
}


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@localhost",
                    "-c", "core.autocrlf=false", *args], check=True, capture_output=True)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="paq_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def repo(self, nombre, versionado, suelto=None):
        r = self.tmp / nombre
        for rel, texto in {**versionado, **(suelto or {})}.items():
            p = r / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(texto, encoding="utf-8", newline="")
        git(r, "init", "-q", "-b", "main")
        git(r, "add", "--", *versionado)
        git(r, "commit", "-q", "-m", "inicio")
        return r

    def armar(self, weave, **kw):
        kw.setdefault("entorno", {})
        salida = self.tmp / "salida" / "paquete.zip"
        r = empaquetar.armar(salida, weave, **kw)
        with zipfile.ZipFile(salida) as z:
            return r, {n[len(empaquetar.CARPETA_ZIP) + 1:]: z.read(n) for n in z.namelist()}


class TestContenido(Base):
    def test_solo_lo_versionado_y_sin_notas(self):
        r, z = self.armar(self.repo("Weave", WEAVE_FALSO, SIN_VERSIONAR))
        self.assertEqual(sorted(k for k in z if "/" not in k), ["INSTALAR.cmd", "LEEME.txt", "instalar-mac.sh", "instalar-paquete.ps1"])
        for dentro in ("Weave/weave/__init__.py", "Weave/weave/nucleo.py", "Weave/instalar/windows/instalar.ps1",
                       "Weave/AGENTS.md", "Weave/.gitignore", "Weave/PLAN.md"):
            self.assertIn(dentro, z)
        for fuera in ("Weave/.env", "Weave/data/weave.db", "Weave/muestras/uso.json", "Weave/apunte.txt",
                      "Weave/docs/informe.md", "Weave/bugs/paquete-1.md", "Weave/.claude/launch.json"):
            self.assertNotIn(fuera, z)
        self.assertFalse(any(k.startswith("Weave/.git/") for k in z))
        self.assertNotIn(b"23,88", z["Weave/PLAN.md"])            # el plan va vacío, no el de quien empaqueta
        self.assertIn("Fase activa", z["Weave/PLAN.md"].decode("utf-8"))
        todo = b"".join(z.values())
        for privado in (b"valor-que-no-debe-salir", b"informe privado", b"bug privado"):
            self.assertNotIn(privado, todo)
        self.assertEqual(r["archivos"], len(z))
        self.assertEqual(r["modulos"], [])

    def test_con_notas_van_las_notas_y_nada_mas(self):
        _, z = self.armar(self.repo("Weave", WEAVE_FALSO, SIN_VERSIONAR), con_notas=True)
        self.assertIn(b"23,88", z["Weave/PLAN.md"])
        self.assertIn("Weave/docs/informe.md", z)
        self.assertNotIn("Weave/.env", z)
        self.assertNotIn("Weave/data/weave.db", z)

    def test_los_cambios_sin_commit_no_van(self):
        w = self.repo("Weave", WEAVE_FALSO)
        (w / "weave" / "nucleo.py").write_text("VERSION = 2  # a medias\n", encoding="utf-8")
        self.assertEqual(empaquetar.sin_guardar(w), ["weave/nucleo.py"])
        _, z = self.armar(w)
        # (git saca la copia con los finales de línea de este equipo)
        self.assertEqual(z["Weave/weave/nucleo.py"].replace(b"\r\n", b"\n"), b"VERSION = 1\n")

    def test_los_finales_de_linea_no_dependen_de_quien_empaqueta(self):
        # Empaquetado en Windows (git con autocrlf), el código tiene que llegar con LF a un Mac;
        # solo lo que .gitattributes manda con CRLF lo lleva.
        w = self.repo("Weave", dict(WEAVE_FALSO, **{".gitattributes": "*.cmd text eol=crlf\n*.sh text eol=lf\n",
                                                   "instalar/macos/instalar.sh": "#!/bin/bash\necho hola\n"}))
        subprocess.run(["git", "-C", str(w), "config", "core.autocrlf", "true"], check=True)
        _, z = self.armar(w)
        self.assertEqual(z["Weave/weave/nucleo.py"], b"VERSION = 1\n")
        self.assertEqual(z["Weave/instalar/macos/instalar.sh"], b"#!/bin/bash\necho hola\n")
        self.assertEqual(z["INSTALAR.cmd"], b"@echo off\r\n")

    def test_con_modulos(self):
        w = self.repo("Weave", WEAVE_FALSO)
        m = self.repo("Weave-modulos", {".weave-modulos": "x\n", "README.md": "contrato\n",
                                        "mod-a/modulo.json": "{}\n", "mod-a/backend.py": "def manejar(p):\n    return {}\n",
                                        "tests/test_contrato.py": "\n"}, {"mod-a/datos.sqlite3": "datos de uso"})
        r, z = self.armar(w, modulos=m)
        self.assertEqual(r["modulos"], ["mod-a"])
        self.assertIn("Weave-modulos/mod-a/backend.py", z)
        self.assertIn("Weave-modulos/.weave-modulos", z)
        self.assertNotIn("Weave-modulos/mod-a/datos.sqlite3", z)

    def test_una_carpeta_cualquiera_no_vale_de_modulos_ni_de_weave(self):
        w = self.repo("Weave", WEAVE_FALSO)
        otra = self.repo("Otra", {"a.txt": "a\n"})
        with self.assertRaises(empaquetar.ErrorPaquete):
            self.armar(w, modulos=otra)
        with self.assertRaises(empaquetar.ErrorPaquete):
            self.armar(otra)


class TestRevision(Base):
    def env(self, texto):
        p = self.tmp / "hermes" / ".env"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(texto, encoding="utf-8")
        return p

    def test_un_valor_del_env_dentro_bloquea_y_no_se_imprime(self):
        secreto = "clave-real-de-prueba-0123456789"
        w = self.repo("Weave", dict(WEAVE_FALSO, **{"weave/chapuza.py": f'CLAVE = "{secreto}"\n'}))
        with self.assertRaises(empaquetar.ErrorPaquete) as c:
            self.armar(w, ruta_env=self.env(f"# mis claves\nANTHROPIC_API_KEY={secreto}\nDEEPSEEK_API_KEY='otra-clave-larga'\n"))
        mensaje = str(c.exception)
        self.assertIn("Weave/weave/chapuza.py: contiene el valor de ANTHROPIC_API_KEY", mensaje)
        self.assertNotIn(secreto, mensaje)
        self.assertFalse((self.tmp / "salida" / "paquete.zip").exists())

    def test_sin_fugas_dice_que_claves_comprobo(self):
        w = self.repo("Weave", WEAVE_FALSO)
        r, _ = self.armar(w, ruta_env=self.env("ANTHROPIC_API_KEY=clave-que-no-esta-dentro\nCORTO_KEY=1\n"))
        self.assertEqual(r["secretos_comprobados"], ["ANTHROPIC_API_KEY"])

    def test_la_clave_tambien_se_busca_en_el_entorno(self):
        w = self.repo("Weave", dict(WEAVE_FALSO, **{"weave/chapuza.py": 'T = "token-del-entorno-987654"\n'}))
        with self.assertRaises(empaquetar.ErrorPaquete) as c:
            self.armar(w, ruta_env=self.env(""), entorno={"MI_TOKEN": "token-del-entorno-987654", "PATH": "C:\\Windows"})
        self.assertIn("MI_TOKEN", str(c.exception))

    def test_un_ajuste_que_no_es_clave_solo_avisa(self):
        w = self.repo("Weave", dict(WEAVE_FALSO, **{"weave/url.py": 'BASE = "https://api.ejemplo.test/v1"\n'}))
        r, _ = self.armar(w, ruta_env=self.env("SERVIDOR_BASE=https://api.ejemplo.test/v1\n"))
        self.assertEqual(r["avisos"], ["Weave/weave/url.py: contiene el valor de SERVIDOR_BASE"])

    def test_formas_de_clave_y_nombres_prohibidos(self):
        errores, _ = empaquetar.revisar({
            "Weave/a.py": f"K = '{CLAVE_FALSA}'".encode(),
            "Weave/b.txt": PRIVADA_FALSA.encode(),
            "Weave/config/.env": b"",
            "Weave/.env.local": b"",
            "Weave-modulos/m/lab.sqlite3": b"",
            "Weave/data/weave.db": b"",
            "Weave/auth.json": b"",
            "Weave/weave/keyboard.py": b"teclas",          # «key» en el nombre no es un secreto
            "Weave/docs/envio.md": b"sk-corto",
        })
        culpables = sorted({e.split(":")[0] for e in errores})
        self.assertEqual(culpables, ["Weave-modulos/m/lab.sqlite3", "Weave/.env.local", "Weave/a.py", "Weave/auth.json",
                                     "Weave/b.txt", "Weave/config/.env", "Weave/data/weave.db"])
        self.assertFalse(any(CLAVE_FALSA in e for e in errores))

    def test_las_palabras_propias_avisan_sin_bloquear(self):
        w = self.repo("Weave", dict(WEAVE_FALSO, **{"tests/test_x.py": "ruta = r'C:\\Users\\Fulano\\cosas'  # FULANO\n"}))
        r, _ = self.armar(w, palabras=["fulano", "", "no-aparece"])
        self.assertEqual(r["avisos"], ["Weave/tests/test_x.py: «fulano» aparece 2 vez/veces"])


@unittest.skipUnless(POWERSHELL, "solo en Windows, con PowerShell")
class TestPaqueteReal(Base):
    """El paquete de verdad, armado con el árbol de trabajo de ahora (no con el último commit)."""

    @classmethod
    def setUpClass(cls):
        if not (RAIZ / ".git").exists():
            # Una copia instalada desde un paquete pasa estos tests antes de tener su repo.
            raise unittest.SkipTest("esta copia de Weave todavía no es un repo git")
        cls.dir = Path(tempfile.mkdtemp(prefix="paqreal_"))
        copia = cls.dir / "Weave"
        lista = subprocess.run(["git", "-C", str(RAIZ), "ls-files", "-co", "--exclude-standard", "-z"],
                               capture_output=True, check=True).stdout.decode("utf-8").split("\0")
        try:
            for rel in filter(None, lista):
                if (RAIZ / rel).is_file():
                    (copia / rel).parent.mkdir(parents=True, exist_ok=True)
                    (copia / rel).write_bytes((RAIZ / rel).read_bytes())
        except PermissionError as e:
            # La app de escritorio de Claude a veces no deja a sus procesos leer los .ps1 (25-11-2026).
            shutil.rmtree(cls.dir, ignore_errors=True)
            raise unittest.SkipTest(f"este proceso no puede leer {Path(e.filename).name}; córrelos fuera de la app de Claude")
        git(copia, "init", "-q", "-b", "main")
        git(copia, "add", "-A")
        git(copia, "commit", "-q", "-m", "copia de trabajo")
        modulos = cls.dir / "Weave-modulos"
        for rel, texto in {".weave-modulos": "x\n", "mod-a/modulo.json": '{"nombre": "A"}\n', "mod-a/index.html": "<p>a</p>\n"}.items():
            (modulos / rel).parent.mkdir(parents=True, exist_ok=True)
            (modulos / rel).write_text(texto, encoding="utf-8")
        git(modulos, "init", "-q", "-b", "main")
        git(modulos, "add", "-A")
        git(modulos, "commit", "-q", "-m", "módulos")
        cls.zip = cls.dir / "Weave.zip"
        cls.resumen = empaquetar.armar(cls.zip, copia, modulos, entorno={})
        with zipfile.ZipFile(cls.zip) as z:
            z.extractall(cls.dir / "fuera")
        cls.paquete = cls.dir / "fuera" / empaquetar.CARPETA_ZIP

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    def test_estructura(self):
        for rel in ("INSTALAR.cmd", "instalar-paquete.ps1", "instalar-mac.sh", "LEEME.txt", "Weave/weave/__init__.py",
                    "Weave/instalar/macos/instalar.sh", "Weave/weave/vista/panel.html",
                    "Weave/instalar/windows/instalar.ps1", "Weave/instalar/windows/desinstalar.cmd", "Weave/Instructions/precios.yaml",
                    "Weave/tests/test_ramas.py", "Weave/AGENTS.md", "Weave/PLAN.md", "Weave-modulos/mod-a/modulo.json"):
            with self.subTest(rel=rel):
                self.assertTrue((self.paquete / rel).is_file())
        for rel in ("Weave/data", "Weave/docs", "Weave/bugs", "Weave/.git", "Weave/.claude", "Weave/dist", "Weave/muestras"):
            with self.subTest(rel=rel):
                self.assertFalse((self.paquete / rel).exists())
        self.assertEqual(self.resumen["modulos"], ["mod-a"])

    def test_scripts_de_windows_con_bom_y_crlf(self):
        for rel, bom in (("instalar-paquete.ps1", True), ("Weave/instalar/windows/instalar.ps1", True),
                         ("INSTALAR.cmd", False), ("LEEME.txt", True)):
            with self.subTest(rel=rel):
                b = (self.paquete / rel).read_bytes()
                self.assertEqual(b.startswith(b"\xef\xbb\xbf"), bom)
                self.assertNotIn(b"\n", b.replace(b"\r\n", b""))

    def test_scripts_de_macos_con_lf_y_ejecutables(self):
        with zipfile.ZipFile(self.zip) as z:
            modo = {i.filename[len(empaquetar.CARPETA_ZIP) + 1:]: (i.create_system, i.external_attr >> 16) for i in z.infolist()}
        for rel in ("instalar-mac.sh", "Weave/instalar/macos/instalar.sh", "Weave/instalar/macos/desinstalar.sh"):
            with self.subTest(rel=rel):
                self.assertNotIn(b"\r", (self.paquete / rel).read_bytes())      # con CRLF no corre en macOS
                self.assertEqual(modo[rel], (3, 0o100755))
        self.assertEqual(modo["Weave/weave/__init__.py"], (3, 0o100644))

    @unittest.skipUnless(BASH, "no hay bash para probar el instalador de macOS")
    def test_simular_en_macos_recorre_todo_y_no_toca_nada(self):
        casa = Path(tempfile.mkdtemp(prefix="paqmac_"))
        self.addCleanup(shutil.rmtree, casa, True)
        env = dict(os.environ, HOME=str(casa), HERMES_HOME=str(casa / ".hermes"), WEAVE_SO="Darwin")
        env.pop("WEAVE_MODULOS", None)
        r = subprocess.run([BASH, str(self.paquete / "instalar-mac.sh"), "--simular", "--si"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", env=env, timeout=240)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for paso in ("/Weave -> ", "/Weave-modulos -> ", "git init y primer commit en", "Plugin de Weave en Hermes",
                     "gateway install --start-on-login", "Weave.command", "para que pongas tus claves",
                     "«revisar backend»", "simulación: no se cambió nada"):
            with self.subTest(paso=paso):
                self.assertIn(paso, r.stdout)
        self.assertEqual(list(casa.rglob("*")), [])

    def test_sintaxis_del_instalador_del_paquete(self):
        orden = ("$e=$null; [void][System.Management.Automation.Language.Parser]::ParseFile("
                 f"'{self.paquete / 'instalar-paquete.ps1'}', [ref]$null, [ref]$e); exit $e.Count")
        r = subprocess.run([POWERSHELL, "-NoProfile", "-Command", orden], capture_output=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def simular(self, *args):
        casa = Path(tempfile.mkdtemp(prefix="paqcasa_"))
        self.addCleanup(shutil.rmtree, casa, True)
        env = dict(os.environ, LOCALAPPDATA=str(casa), USERPROFILE=str(casa))
        env.pop("HERMES_HOME", None)
        env.pop("WEAVE_MODULOS", None)
        r = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                            str(self.paquete / "instalar-paquete.ps1"), "-Simular", "-Si", *args],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=240)
        creado = [p for p in casa.rglob("*") if p.relative_to(casa).parts[0] not in ("Microsoft", "AppData")]
        return r, creado, casa

    def test_simular_recorre_todo_y_no_toca_nada(self):
        r, creado, casa = self.simular()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for paso in (f"copiar {self.paquete / 'Weave'} -> {casa / 'Weave'}",
                     f"copiar {self.paquete / 'Weave-modulos'} -> {casa / 'Weave-modulos'}",
                     "Plugin de Weave en Hermes", "git init y primer commit en", "Weave.lnk", "tarea programada",
                     "para que pongas tus claves", "«revisar backend»", "simulación: no se cambió nada"):
            with self.subTest(paso=paso):
                self.assertIn(paso, r.stdout)
        self.assertEqual(creado, [])

    def test_destino_dentro_del_paquete_o_raiz_se_rechaza(self):
        for destino in (str(self.paquete / "dentro" / "Weave"), "C:\\"):
            with self.subTest(destino=destino):
                r, creado, _ = self.simular("-Destino", destino)
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertEqual(creado, [])


if __name__ == "__main__":
    unittest.main()
