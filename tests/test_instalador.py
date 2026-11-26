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
        r = subprocess.run([BASH, str(script), *args], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", env=env, timeout=120)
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
        r, creado = self.correr(DESINSTALAR, "--simular")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("[simular] rm -f", r.stdout)
        self.assertEqual(creado, [])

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


if __name__ == "__main__":
    unittest.main()
