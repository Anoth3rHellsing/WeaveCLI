"""Instalador de Windows en modo -Simular (no instala nada; LOCALAPPDATA temporal por si acaso)."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
CARPETA = RAIZ / "instalar" / "windows"
INSTALAR = CARPETA / "instalar.ps1"
DESINSTALAR = CARPETA / "desinstalar.ps1"
POWERSHELL = shutil.which("powershell") if os.name == "nt" else None


class TestCodificacionDeLosScripts(unittest.TestCase):
    """Corre en cualquier sistema: solo mira bytes. El 20-12-2026 `instalar-paquete.ps1` perdió
    su BOM en un commit y nadie lo vio, porque los tests de abajo solo corren en Windows."""

    def scripts(self, patron):
        encontrados = sorted((RAIZ / "instalar").rglob(patron))
        self.assertTrue(encontrados, patron)
        return encontrados

    def test_los_ps1_llevan_bom_y_crlf(self):
        # Sin BOM, PowerShell 5.1 (el de `powershell.exe`, que es el que lanzan INSTALAR.cmd y el
        # .exe) lee el archivo como ANSI y los acentos de los mensajes salen rotos.
        for s in self.scripts("*.ps1"):
            with self.subTest(s=str(s.relative_to(RAIZ))):
                b = s.read_bytes()
                self.assertTrue(b.startswith(b"\xef\xbb\xbf"), "falta el BOM de UTF-8")
                self.assertNotIn(b"\n", b.replace(b"\r\n", b""))
                b[3:].decode("utf-8")

    def test_los_cmd_van_con_crlf_y_sin_acentos(self):
        # cmd.exe no entiende UTF-8 sin `chcp`: los .cmd se quedan en ASCII.
        for s in self.scripts("*.cmd"):
            with self.subTest(s=str(s.relative_to(RAIZ))):
                b = s.read_bytes()
                self.assertNotIn(b"\n", b.replace(b"\r\n", b""))
                b.decode("ascii")


@unittest.skipUnless(POWERSHELL, "solo en Windows, con PowerShell")
class TestInstaladorWindows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # La app de escritorio de Claude a veces no deja a sus procesos leer estos .ps1
        # (25-11-2026): fuera de ella se leen bien. Ahí se saltan, diciendo por qué.
        for s in (INSTALAR, DESINSTALAR):
            try:
                s.read_bytes()
            except PermissionError:
                raise unittest.SkipTest(f"este proceso no puede leer {s.name}; córrelos fuera de la app de Claude")

    def correr(self, script, *args):
        local = tempfile.mkdtemp()
        env = dict(os.environ, LOCALAPPDATA=local, USERPROFILE=local)
        env.pop("HERMES_HOME", None)
        r = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), *args],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=180)
        # PowerShell guarda su propia caché (LOCALAPPDATA\Microsoft, USERPROFILE\AppData): no es del instalador.
        creado = [p for p in Path(local).rglob("*") if p.relative_to(local).parts[0] not in ("Microsoft", "AppData")]
        shutil.rmtree(local, ignore_errors=True)
        return r, creado

    def test_bom_y_crlf(self):
        # Sin BOM, PowerShell 5.1 lee los acentos como ANSI; los .cmd con LF dan guerra en cmd.
        for s in (INSTALAR, DESINSTALAR):
            with self.subTest(s=s.name):
                b = s.read_bytes()
                self.assertTrue(b.startswith(b"\xef\xbb\xbf"))
                self.assertNotIn(b"\n", b.replace(b"\r\n", b""))
        for c in ("instalar.cmd", "desinstalar.cmd"):
            with self.subTest(c=c):
                b = (CARPETA / c).read_bytes()
                self.assertNotIn(b"\n", b.replace(b"\r\n", b""))

    def test_sintaxis(self):
        for s in (INSTALAR, DESINSTALAR):
            with self.subTest(s=s.name):
                orden = ("$e=$null; [void][System.Management.Automation.Language.Parser]::ParseFile("
                         f"'{s}', [ref]$null, [ref]$e); exit $e.Count")
                r = subprocess.run([POWERSHELL, "-NoProfile", "-Command", orden], capture_output=True, timeout=60)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_simular_no_toca_nada(self):
        r, creado = self.correr(INSTALAR, "-Simular", "-Si")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for paso in ("Plugin de Weave en Hermes", "hermes gateway install --start-on-login", "panel.vbs",
                     "pip install pywebview==6.2.1", "Automejora",
                     "weave.cmd", "PATH del usuario", "Weave.lnk", "tarea programada", "simulación: no se cambió nada"):
            with self.subTest(paso=paso):
                self.assertIn(paso, r.stdout)
        self.assertEqual(creado, [])

    def test_sin_arranque(self):
        r, _ = self.correr(INSTALAR, "-Simular", "-Si", "-SinArranque")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("gateway install", r.stdout)
        self.assertNotIn("tarea programada", r.stdout)

    def test_desinstalar_simulado(self):
        r, creado = self.correr(DESINSTALAR, "-Simular")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("simulación: no se cambió nada", r.stdout)
        self.assertEqual(creado, [])


if __name__ == "__main__":
    unittest.main()
