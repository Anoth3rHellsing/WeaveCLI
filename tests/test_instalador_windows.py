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
                           capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
                           stdin=subprocess.DEVNULL, timeout=180)  # sin consola heredada: nada se queda preguntando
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
        r, creado = self.correr(DESINSTALAR, "-Simular", "-Todo", "-ConGateway")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for paso in ("Cliente y ventana de Weave", "Accesos y comando weave", "Plugin de Weave en Hermes",
                     "Datos de Weave (-Todo)", "Lo que no se toca", "simulación: no se cambió nada"):
            with self.subTest(paso=paso):
                self.assertIn(paso, r.stdout)
        self.assertEqual(creado, [])


def _union(enlace, destino):
    """Una unión de carpetas, como las que pone Weave (no pide permisos de administrador)."""
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(enlace), str(destino)], capture_output=True)
    assert r.returncode == 0, r.stdout + r.stderr


@unittest.skipUnless(POWERSHELL, "solo en Windows, con PowerShell")
class TestDesinstalarDeVerdad(unittest.TestCase):
    """El desinstalador corriendo de verdad, pero en una instalación de mentira: carpetas temporales y
    WEAVE_DESINSTALAR_SOLO_CARPETAS para que no mire procesos, tarea programada, accesos ni PATH."""

    def setUp(self):
        try:
            guion = DESINSTALAR.read_bytes()
        except PermissionError:
            self.skipTest("este proceso no puede leer desinstalar.ps1; córrelo fuera de la app de Claude")
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.inst = self.base / "inst" / "Weave"
        self.casa = self.base / "casa" / ".weave"
        self.hermes = self.base / "local" / "hermes"
        archivos = {
            self.inst / "instalar" / "windows" / "desinstalar.ps1": guion,
            self.inst / "weave" / "__init__.py": b"",
            self.inst / "data" / "weave.db": b"datos",
            self.hermes / ".env": b"CLAVE=no-se-toca",
            self.hermes / "skills" / "workshop" / "una" / "SKILL.md": b"del workshop",
            self.hermes / "skills" / "mia" / "SKILL.md": b"del usuario",
            self.casa / "rescate" / "abc123" / "weave" / "__init__.py": b"",
        }
        for f in ("panel.vbs", "panel.vbs.antes-del-guardian", "abrir.vbs", "ventana.json", "panel.log",
                  "bin/weave.cmd", "venv/Scripts/python.exe", "webview/EBWebView/x"):
            archivos[self.casa / f] = b"x"
        for ruta, contenido in archivos.items():
            ruta.parent.mkdir(parents=True, exist_ok=True)
            ruta.write_bytes(contenido)
        (self.hermes / "plugins").mkdir()
        # Los dos enlaces que pone Weave: la copia de rescate usa los datos de siempre y el plugin apunta al código.
        _union(self.casa / "rescate" / "abc123" / "data", self.inst / "data")
        _union(self.hermes / "plugins" / "weave-registro", self.inst / "weave")

    def correr(self, *args):
        env = dict(os.environ, USERPROFILE=str(self.base / "casa"), LOCALAPPDATA=str(self.base / "local"),
                   WEAVE_DESINSTALAR_SOLO_CARPETAS="1")
        for k in ("HERMES_HOME", "WEAVE_MODULOS", "WEAVE_CINE"):
            env.pop(k, None)
        return subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                               str(self.inst / "instalar" / "windows" / "desinstalar.ps1"), *args],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
                              stdin=subprocess.DEVNULL, timeout=180)

    def test_sin_si_y_sin_nadie_a_quien_preguntar_no_toca_nada(self):
        r = self.correr()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("repite con -Si", r.stdout)
        self.assertTrue((self.casa / "venv" / "Scripts" / "python.exe").is_file())
        self.assertTrue(os.path.lexists(self.hermes / "plugins" / "weave-registro"))

    def test_quita_lo_suyo_y_no_toca_lo_enlazado_ni_los_datos(self):
        r = self.correr("-Si")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for f in ("panel.vbs", "panel.vbs.antes-del-guardian", "abrir.vbs", "ventana.json", "bin", "venv", "webview", "rescate"):
            with self.subTest(quitado=f):
                self.assertFalse(os.path.lexists(self.casa / f))
        self.assertFalse(os.path.lexists(self.hermes / "plugins" / "weave-registro"))   # el enlace, no el código
        for queda in (self.inst / "data" / "weave.db",            # la copia de rescate enlazaba esta carpeta
                      self.inst / "weave" / "__init__.py", self.casa / "panel.log", self.hermes / ".env",
                      self.hermes / "skills" / "workshop" / "una" / "SKILL.md", self.hermes / "skills" / "mia" / "SKILL.md"):
            with self.subTest(queda=queda.name):
                self.assertTrue(queda.is_file())
        self.assertEqual((self.inst / "data" / "weave.db").read_bytes(), b"datos")
        self.assertIn("con -Todo se borran", r.stdout)

    def test_todo_borra_tambien_los_datos_pero_no_hermes_ni_el_codigo(self):
        r = self.correr("-Si", "-Todo")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for f in (self.casa, self.inst / "data", self.hermes / "skills" / "workshop", self.hermes / "plugins" / "weave-registro"):
            with self.subTest(quitado=f.name):
                self.assertFalse(os.path.lexists(f))
        for queda in (self.inst / "weave" / "__init__.py", self.hermes / ".env", self.hermes / "skills" / "mia" / "SKILL.md"):
            with self.subTest(queda=queda.name):
                self.assertTrue(queda.is_file())

    def test_los_horarios_weave_de_hermes_cron_se_quitan_y_los_demas_no(self):
        (self.hermes / "cron").mkdir()
        (self.hermes / "cron" / "jobs.json").write_text('{"jobs": [{"id": "1", "name": "weave-diario", "schedule": "0 7 * * *"}, {"id": "2", "name": "otro", "schedule": "every 2h"}]}', encoding="utf-8")
        r = self.correr("-Simular")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("[simular] hermes cron remove weave-diario", r.stdout)
        self.assertNotIn("remove otro", r.stdout)
        # Sin Hermes a mano no puede quitarlo: lo dice, con la orden, y no da la desinstalación por buena.
        r = self.correr("-Si")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("hermes cron remove weave-diario", r.stdout)
        self.assertIn("salvo 1 cosa(s)", r.stdout)

    def test_un_plugin_que_no_es_el_enlace_de_weave_no_se_toca(self):
        plugin = self.hermes / "plugins" / "weave-registro"
        os.rmdir(plugin)                      # quita la unión, no lo enlazado
        plugin.mkdir()
        (plugin / "mio.py").write_bytes(b"x")
        r = self.correr("-Si")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("no la toco", r.stdout)
        self.assertTrue((plugin / "mio.py").is_file())


if __name__ == "__main__":
    unittest.main()
