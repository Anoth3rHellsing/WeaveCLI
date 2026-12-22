"""El README no promete comandos ni enlaces que no existen."""

import contextlib
import io
import re
import unittest
from pathlib import Path

from weave import consulta

RAIZ = Path(__file__).resolve().parent.parent
TEXTO = (RAIZ / "README.md").read_text(encoding="utf-8")
PANEL = (RAIZ / "weave" / "vista" / "panel.html").read_text(encoding="utf-8")


def ancla(titulo):
    """El ancla que GitHub pone a un título."""
    return re.sub(r"[^\w\- ]", "", titulo.lower()).replace(" ", "-")


class TestReadme(unittest.TestCase):
    def test_los_enlaces_llevan_a_algo(self):
        anclas = {ancla(t) for t in re.findall(r"^#+ (.+)$", TEXTO, re.M)}
        for destino in re.findall(r"\]\(([^)]+)\)", TEXTO):
            with self.subTest(destino=destino):
                if destino.startswith("#"):
                    self.assertIn(destino[1:], anclas)
                elif not destino.startswith("https://"):
                    self.assertTrue((RAIZ / destino).exists())

    def test_los_comandos_de_terminal_existen(self):
        ayuda = io.StringIO()
        with contextlib.redirect_stdout(ayuda), self.assertRaises(SystemExit):
            consulta.main(["--help"])
        existen = set(re.search(r"\{([a-z,]+)\}", ayuda.getvalue()).group(1).split(","))
        citados = set(re.findall(r"`weave ([a-z]+)", TEXTO))
        self.assertTrue(citados)
        self.assertEqual(citados - existen, set())
        self.assertEqual(existen - citados, set())   # y no se olvida ninguno

    def test_los_comandos_del_prompt_existen(self):
        citados = set(re.findall(r"`(/[a-z]+)", TEXTO))
        self.assertGreater(len(citados), 15)
        for c in citados:
            with self.subTest(comando=c):
                self.assertIn(f"'{c}':", PANEL)


if __name__ == "__main__":
    unittest.main()
