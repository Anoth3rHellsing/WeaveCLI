"""Instalador de macOS en modo --simular (no instala nada; HOME temporal por si acaso)."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
INSTALAR = RAIZ / "instalar" / "macos" / "instalar.sh"
DESINSTALAR = RAIZ / "instalar" / "macos" / "desinstalar.sh"
DEL_PAQUETE = RAIZ / "instalar" / "macos" / "paquete" / "instalar-mac.sh"


def _bash():
    """Un bash que funcione (en Windows, el de Git; el de System32 es WSL y puede no estar)."""
    candidatos = [shutil.which("bash"), r"C:\Program Files\Git\bin\bash.exe"]
    for b in filter(None, candidatos):
        try:
            if subprocess.run([b, "-c", "true"], capture_output=True, timeout=20).returncode == 0:
                return b
        except (OSError, subprocess.TimeoutExpired):
            pass
    return None


BASH = _bash()


@unittest.skipUnless(BASH, "no hay bash para probar el instalador")
class TestInstalador(unittest.TestCase):
    def correr(self, script, *args, so=None, extra=None, preparar=None):
        casa = tempfile.mkdtemp()
        env = dict(os.environ, HOME=casa, HERMES_HOME=(Path(casa) / ".hermes").as_posix(), **(extra or {}))
        env.pop("WEAVE_SIN_PYTHON", None) if not (extra or {}).get("WEAVE_SIN_PYTHON") else None
        if so:
            env["WEAVE_SO"] = so
        antes = set(preparar(Path(casa))) if preparar else set()
        # Sin entrada: con una consola heredada (la ventana del instalador), `preguntar` se queda esperando un Intro.
        r = subprocess.run([BASH, str(script), *args], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", env=env, stdin=subprocess.DEVNULL, timeout=120)
        creado = [p for p in Path(casa).rglob("*") if p not in antes]
        shutil.rmtree(casa, ignore_errors=True)
        return r, creado

    @staticmethod
    def python_de_hermes(casa):
        """Un «Python de Hermes» de mentira en su almacén de herramientas: llama al Python de verdad."""
        d = casa / ".hermes" / "tools" / "python-3.14.9+20261021-darwin-arm64" / "bin"
        d.mkdir(parents=True)
        (d / "python3").write_text('#!/bin/sh\nexec "%s" "$@"\n' % Path(sys.executable).as_posix(),
                                   encoding="utf-8", newline="\n")
        (d / "python3").chmod(0o755)
        return [p for p in (casa / ".hermes").rglob("*")] + [casa / ".hermes"]

    def test_hermes_va_antes_que_python(self):
        r, _ = self.correr(INSTALAR, "--simular", "--si", so="Darwin")
        self.assertLess(r.stdout.index("Hermes Agent"), r.stdout.index("Python >= 3.12"))

    def test_sin_python_vale_el_que_trae_hermes(self):
        # Un Mac recién estrenado: sin Python 3.12, pero con el que Hermes trae para sí mismo.
        r, creado = self.correr(INSTALAR, "--simular", "--si", so="Darwin", extra={"WEAVE_SIN_PYTHON": "1"},
                                preparar=self.python_de_hermes)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("uso el que trae Hermes", r.stdout)
        self.assertIn("/.hermes/tools/python-3.14.9+20261021-darwin-arm64/bin/python3 -m venv", r.stdout)
        self.assertNotIn("python.org", r.stdout)
        self.assertEqual(creado, [])

    def test_sin_python_ni_el_de_hermes_ofrece_instalarlo(self):
        r, creado = self.correr(INSTALAR, "--simular", "--si", so="Darwin", extra={"WEAVE_SIN_PYTHON": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("No encuentro Python 3.12", r.stdout)
        if "brew install python@3.12" not in r.stdout:     # sin Homebrew: el instalador oficial
            self.assertRegex(r.stdout, r"curl .*https://www\.python\.org/ftp/python/(3\.\d+\.\d+)/python-\1-macos11\.pkg")
            self.assertRegex(r.stdout, r"open .*python-3\.\d+\.\d+-macos11\.pkg")
        self.assertEqual(creado, [])

    def test_sin_python_y_sin_contestar_se_para_diciendo_como(self):
        r, creado = self.correr(INSTALAR, "--simular", so="Darwin", extra={"WEAVE_SIN_PYTHON": "1"})
        self.assertEqual(r.returncode, 1)
        # Sin --si ni terminal, la primera pregunta ya es «no»: la de Hermes si falta, o la de Python.
        self.assertRegex(r.stderr, r"Weave necesita Hermes|Instala Python 3\.12\+")
        self.assertEqual(creado, [])

    def test_sin_crlf(self):
        for s in (INSTALAR, DESINSTALAR, DEL_PAQUETE):
            with self.subTest(s=s.name):
                self.assertNotIn(b"\r\n", s.read_bytes())  # con CRLF no corre en macOS

    def test_sintaxis(self):
        for s in (INSTALAR, DESINSTALAR, DEL_PAQUETE):
            with self.subTest(s=s.name):
                self.assertEqual(subprocess.run([BASH, "-n", str(s)], capture_output=True).returncode, 0)

    def test_simular_macos_no_toca_nada(self):
        r, creado = self.correr(INSTALAR, "--simular", "--si", so="Darwin")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for paso in ("Plugin de Weave en Hermes", "Comando «weave»", "Weave.command", "LaunchAgent",
                     "pip install pywebview==6.2.1", "Automejora", "Gateway de Hermes",
                     "gateway install --start-on-login --if-missing --start-now",
                     "gateway restart (si no hay tareas trabajando)",
                     "com.weave.panel.plist", "simulación: no se cambió nada"):
            with self.subTest(paso=paso):
                self.assertIn(paso, r.stdout)
        self.assertEqual(creado, [])  # ni un archivo en el HOME

    def test_desinstalar_simulado(self):
        def instalado(casa):
            for f in ("Desktop/Weave.command", ".local/bin/weave", ".weave/venv/bin/python", ".weave/panel.log",
                      "Library/LaunchAgents/com.weave.panel.plist"):
                (casa / f).parent.mkdir(parents=True, exist_ok=True)
                (casa / f).write_text("# Lanzador de Weave\n", encoding="utf-8", newline="\n")
            return list(casa.rglob("*"))
        r, creado = self.correr(DESINSTALAR, "--simular", "--todo", "--con-gateway", so="Darwin", preparar=instalado,
                                extra={"WEAVE_DESINSTALAR_SOLO_CARPETAS": "1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for paso in ("[simular] borrar", "Weave.command", "com.weave.panel.plist", ".local/bin/weave",
                     "Datos de Weave (--todo)", "Lo que no se toca", "simulación: no se cambió nada"):
            with self.subTest(paso=paso):
                self.assertIn(paso, r.stdout)
        self.assertEqual(creado, [])      # ni un archivo de más...
        r2, _ = self.correr(DESINSTALAR, "--simular")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)

    def test_desinstalar_opcion_desconocida(self):
        r, _ = self.correr(DESINSTALAR, "--nada")
        self.assertEqual(r.returncode, 2)

    def test_opcion_desconocida(self):
        r, _ = self.correr(INSTALAR, "--nada")
        self.assertEqual(r.returncode, 2)

    def test_preparar_repos_es_una_opcion(self):
        r, creado = self.correr(INSTALAR, "--simular", "--si", "--preparar-repos", so="Darwin")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(creado, [])

    def test_el_atajo_arranca_antes_el_gateway(self):
        t = INSTALAR.read_text(encoding="utf-8")
        self.assertLess(t.index('gateway ensure --timeout 30'), t.index('-m weave app --puerto'))

    def test_el_del_paquete_sin_paquete_lo_dice(self):
        # Suelto, sin las carpetas Weave y Weave-modulos al lado, no hay nada que instalar.
        r, creado = self.correr(DEL_PAQUETE, "--simular", "--si")
        self.assertEqual(r.returncode, 1)
        self.assertIn("Descomprime el ZIP entero", r.stderr)
        self.assertEqual(creado, [])


def _enlace(enlace, destino):
    """Un enlace a una carpeta como los que pone Weave: unión en Windows, enlace simbólico en lo demás."""
    if os.name == "nt":
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(enlace), str(destino)], capture_output=True)
        assert r.returncode == 0, r.stdout + r.stderr
    else:
        os.symlink(destino, enlace, target_is_directory=True)


@unittest.skipUnless(BASH, "no hay bash para probar el desinstalador")
class TestDesinstalarDeVerdad(unittest.TestCase):
    """El desinstalador corriendo de verdad, pero en una instalación de mentira: carpetas temporales y
    WEAVE_DESINSTALAR_SOLO_CARPETAS para que no mire procesos, launchctl ni Hermes."""

    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.inst = self.base / "inst" / "Weave"
        self.home = self.base / "casa"
        self.casa = self.home / ".weave"
        self.hermes = self.home / ".hermes"
        archivos = {
            self.inst / "instalar" / "macos" / "desinstalar.sh": DESINSTALAR.read_bytes(),
            self.inst / "weave" / "__init__.py": b"",
            self.inst / "data" / "weave.db": b"datos",
            self.hermes / ".env": b"CLAVE=no-se-toca",
            self.hermes / "skills" / "workshop" / "una" / "SKILL.md": b"del workshop",
            self.hermes / "skills" / "mia" / "SKILL.md": b"del usuario",
            self.casa / "rescate" / "abc123" / "weave" / "__init__.py": b"",
            self.home / ".local" / "bin" / "weave": b"#!/bin/sh\n# Lanzador de Weave (creado por instalar/macos/instalar.sh).\n",
        }
        for f in ("Desktop/Weave.command", "Library/LaunchAgents/com.weave.panel.plist", "Library/Logs/weave-panel.log",
                  ".weave/ventana.json", ".weave/panel.log", ".weave/venv/bin/python", ".weave/webview/x"):
            archivos[self.home / f] = b"x"
        for ruta, contenido in archivos.items():
            ruta.parent.mkdir(parents=True, exist_ok=True)
            ruta.write_bytes(contenido)
        (self.hermes / "plugins").mkdir()
        _enlace(self.casa / "rescate" / "abc123" / "data", self.inst / "data")
        _enlace(self.hermes / "plugins" / "weave-registro", self.inst / "weave")

    def correr(self, *args):
        env = dict(os.environ, HOME=self.home.as_posix(), HERMES_HOME=self.hermes.as_posix(),
                   WEAVE_DESINSTALAR_SOLO_CARPETAS="1")
        for k in ("WEAVE_MODULOS", "WEAVE_CINE", "WEAVE_SO"):
            env.pop(k, None)
        return subprocess.run([BASH, str(self.inst / "instalar" / "macos" / "desinstalar.sh"), *args],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
                              stdin=subprocess.DEVNULL, timeout=120)

    def test_sin_si_y_sin_nadie_a_quien_preguntar_no_toca_nada(self):
        r = self.correr()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("repite con --si", r.stderr)
        self.assertTrue((self.casa / "venv" / "bin" / "python").is_file())
        self.assertTrue(os.path.lexists(self.hermes / "plugins" / "weave-registro"))

    def test_quita_lo_suyo_y_no_toca_lo_enlazado_ni_los_datos(self):
        r = self.correr("--si")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for f in ("Desktop/Weave.command", "Library/LaunchAgents/com.weave.panel.plist", ".local/bin/weave",
                  ".weave/venv", ".weave/webview", ".weave/ventana.json", ".weave/rescate", ".hermes/plugins/weave-registro"):
            with self.subTest(quitado=f):
                self.assertFalse(os.path.lexists(self.home / f))
        for queda in (self.inst / "data" / "weave.db",            # la copia de rescate enlazaba esta carpeta
                      self.inst / "weave" / "__init__.py", self.casa / "panel.log", self.hermes / ".env",
                      self.home / "Library" / "Logs" / "weave-panel.log",
                      self.hermes / "skills" / "workshop" / "una" / "SKILL.md", self.hermes / "skills" / "mia" / "SKILL.md"):
            with self.subTest(queda=queda.name):
                self.assertTrue(queda.is_file())
        self.assertEqual((self.inst / "data" / "weave.db").read_bytes(), b"datos")
        self.assertIn("con --todo se borran", r.stdout)

    def test_todo_borra_tambien_los_datos_pero_no_hermes_ni_el_codigo(self):
        r = self.correr("--si", "--todo")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for f in (self.casa, self.inst / "data", self.hermes / "skills" / "workshop", self.hermes / "plugins" / "weave-registro",
                  self.home / "Library" / "Logs" / "weave-panel.log"):
            with self.subTest(quitado=f.name):
                self.assertFalse(os.path.lexists(f))
        for queda in (self.inst / "weave" / "__init__.py", self.hermes / ".env", self.hermes / "skills" / "mia" / "SKILL.md"):
            with self.subTest(queda=queda.name):
                self.assertTrue(queda.is_file())

    def test_los_horarios_weave_de_hermes_cron_se_quitan_y_los_demas_no(self):
        (self.hermes / "cron").mkdir()
        (self.hermes / "cron" / "jobs.json").write_text('{"jobs": [{"id": "1", "name": "weave-diario", "schedule": "0 7 * * *"}, {"id": "2", "name": "otro", "schedule": "every 2h"}]}', encoding="utf-8")
        r = self.correr("--simular")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("[simular] hermes cron remove weave-diario", r.stdout)
        self.assertNotIn("remove otro", r.stdout)
        # Sin Hermes a mano no puede quitarlo: lo dice, con la orden, y no da la desinstalación por buena.
        r = self.correr("--si")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("hermes cron remove weave-diario", r.stdout)
        self.assertIn("salvo 1 cosa(s)", r.stdout)

    def test_un_comando_weave_que_no_es_el_nuestro_no_se_toca(self):
        (self.home / ".local" / "bin" / "weave").write_bytes(b"#!/bin/sh\necho otro programa\n")
        r = self.correr("--si")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("no lo toco", r.stdout)
        self.assertTrue((self.home / ".local" / "bin" / "weave").is_file())


if __name__ == "__main__":
    unittest.main()
