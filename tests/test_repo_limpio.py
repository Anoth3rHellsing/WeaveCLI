"""El repositorio no lleva datos de la máquina ni de la persona que lo desarrolla.

Mira solo los archivos versionados. Los ejemplos se escriben con nombres de
relleno (`Fulano`, `tú`, `example.com`); una carpeta personal o un correo de
verdad hacen fallar el test.

En una copia instalada desde un paquete, el plan, los horarios y los avisos son
de quien la usa: ahí puede escribir sus rutas y su zona, y esos archivos no se
miran.
"""

import re
import subprocess
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
CARPETA_PERSONAL = re.compile(r"(?:[A-Za-z]:[\\/]+Users[\\/]+|/Users/|/home/)([^\\/\"'`\s<>)]+)", re.I)
CORREO = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})\b")
NOMBRES_DE_RELLENO = {"fulano", "tú", "tu", "usuario", "user", "runner", "nombre", "ti", "x"}
DOMINIOS_DE_RELLENO = ("example.com", "example.org", "malo.example", "localhost", "github.com",
                       "anthropic.com", "google.com", "users.noreply.github.com")


DE_QUIEN_LA_USA = ("PLAN.md", "Instructions/horarios.yaml", "bugs/")


def es_copia_de_paquete():
    """El PLAN.md que pone instalar/empaquetar.py dice que la copia llegó en un paquete."""
    try:
        return "llegó en un paquete" in (RAIZ / "PLAN.md").read_text(encoding="utf-8")[:600]
    except OSError:
        return False


def versionados():
    r = subprocess.run(["git", "ls-files", "-z"], cwd=RAIZ, capture_output=True, timeout=30)
    if r.returncode != 0:
        return []
    return [RAIZ / n for n in r.stdout.decode("utf-8", "replace").split("\0") if n]


class TestRepoLimpio(unittest.TestCase):
    def setUp(self):
        self.archivos = versionados()
        if not self.archivos:
            self.skipTest("no es un repositorio git (paquete instalado)")
        self.de_paquete = es_copia_de_paquete()

    def textos(self):
        for p in self.archivos:
            if p.suffix.lower() in (".png", ".ico", ".icns") or not p.is_file():
                continue
            if p.name == "test_repo_limpio.py":
                continue
            if self.de_paquete and p.relative_to(RAIZ).as_posix().startswith(DE_QUIEN_LA_USA):
                continue
            yield p.relative_to(RAIZ).as_posix(), p.read_text(encoding="utf-8", errors="replace")

    def test_sin_carpetas_personales(self):
        for ruta, texto in self.textos():
            for m in CARPETA_PERSONAL.finditer(texto):
                with self.subTest(archivo=ruta, hallazgo=m.group(0)):
                    self.assertIn(m.group(1).strip(".,;:").lower(), NOMBRES_DE_RELLENO)

    def test_sin_correos_de_verdad(self):
        for ruta, texto in self.textos():
            for m in CORREO.finditer(texto):
                with self.subTest(archivo=ruta, hallazgo=m.group(0)):
                    self.assertTrue(m.group(1).lower().endswith(DOMINIOS_DE_RELLENO), m.group(0))

    def test_los_horarios_no_traen_la_zona_de_nadie(self):
        # la zona de quien desarrolla no viaja en el repo: de fábrica, UTC
        if self.de_paquete:
            self.skipTest("copia instalada: la zona es de quien la usa")
        texto = (RAIZ / "Instructions" / "horarios.yaml").read_text(encoding="utf-8")
        zonas = [l.split(":", 1)[1].strip() for l in texto.splitlines() if l.startswith("zona:")]
        self.assertEqual(zonas, ["UTC"])

    def test_el_codigo_no_lleva_rutas_de_una_maquina(self):
        # nada de unidades fijas en el código que se ejecuta (los tests y la ayuda sí ponen ejemplos)
        for ruta, texto in self.textos():
            if not ruta.startswith("weave/") or not ruta.endswith(".py"):
                continue
            with self.subTest(archivo=ruta):
                self.assertIsNone(re.search(r"""Path\(\s*r?["'][A-Za-z]:[\\/]""", texto))


class TestCopiaDePaquete(unittest.TestCase):
    def test_el_plan_del_paquete_se_reconoce(self):
        # la frase sale de instalar/empaquetar.py: si cambia allí, este test avisa
        texto = (RAIZ / "instalar" / "empaquetar.py").read_text(encoding="utf-8")
        self.assertIn("llegó en un paquete", texto)
        self.assertFalse(es_copia_de_paquete() and "## Fase 8" in (RAIZ / "PLAN.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
