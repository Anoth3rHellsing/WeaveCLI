"""Instalador de macOS en modo --simular (no instala nada; HOME temporal por si acaso)."""

import os
import shutil
import subprocess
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
    def correr(self, script, *args, so=None):
        casa = tempfile.mkdtemp()
        env = dict(os.environ, HOME=casa, HERMES_HOME=str(Path(casa) / ".hermes"))
        if so:
            env["WEAVE_SO"] = so
        r = subprocess.run([BASH, str(script), *args], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", env=env, timeout=120)
        creado = [p for p in Path(casa).rglob("*")]
        shutil.rmtree(casa, ignore_errors=True)
        return r, creado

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
