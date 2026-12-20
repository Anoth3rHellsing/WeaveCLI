"""Entrevista antes de construir un módulo, con un Hermes falso."""

import shutil
import tempfile
import unittest
from pathlib import Path

from weave import entrevista as E
from tests.test_ejecutor import FALSO


class TestFormato(unittest.TestCase):
    def test_extraer_json(self):
        self.assertEqual(E.extraer_json('Aquí va:\n```json\n{"a": 1}\n```\nlisto'), {"a": 1})
        # las vallas de código de dentro son de la especificación: no se borran
        self.assertEqual(E.extraer_json('```json\n{"especificacion": "usa:\\n```js\\nx()\\n```"}\n```'),
                         {"especificacion": "usa:\n```js\nx()\n```"})
        with self.assertRaises(E.ErrorEntrevista):
            E.extraer_json("sin json")
        with self.assertRaises(E.ErrorEntrevista):
            E.extraer_json("{roto")

    def test_normalizar_preguntas(self):
        r = E.normalizar({"completo": False, "preguntas": [
            {"texto": "¿Color?", "tipo": "opcion", "opciones": ["rojo", "azul"]},
            {"texto": "¿Una sola opción?", "tipo": "multiple", "opciones": ["sola"]},  # pocas opciones: texto
            {"texto": "", "tipo": "texto"},  # vacía: fuera
            {"texto": "¿Raro?", "tipo": "desconocido"}]})
        self.assertFalse(r["completo"])
        self.assertEqual([p["tipo"] for p in r["preguntas"]], ["opcion", "texto", "texto"])
        self.assertEqual(r["preguntas"][0]["id"], "p1")
        with self.assertRaises(E.ErrorEntrevista):
            E.normalizar({"completo": False, "preguntas": []})

    def test_normalizar_completo(self):
        r = E.normalizar({"completo": True, "id": "Gasto Ñandú!", "nombre": "Gasto", "backend": "sí",
                          "especificacion": "algo"})
        self.assertEqual(r["id"], "gasto-nandu")
        self.assertFalse(r["backend"])  # solo true de verdad
        self.assertEqual(r["icono"], "◇")
        with self.assertRaises(E.ErrorEntrevista):
            E.normalizar({"completo": True, "especificacion": "  "})

    def test_prompt(self):
        p = E.prompt("un panel {raro}", [{"pregunta": "¿Qué?", "respuesta": "esto"}], E.MAX_RONDAS)
        self.assertTrue(p.startswith(E.MARCA))
        self.assertIn("un panel {raro}", p)
        self.assertIn("- P: ¿Qué?", p)
        self.assertIn("Es la última", p)

    def test_texto_tarea(self):
        t = E.texto_tarea("quiero ver el gasto", {"id": "gasto-semanal", "nombre": "Gasto", "backend": True,
                                                  "especificacion": "# Gasto"}, [{"pregunta": "¿Días?", "respuesta": "7"}])
        for trozo in ("README.md", "gasto-semanal/backend.py", "gasto-semanal/tests/test_gasto_semanal.py",
                      "termina el turno sin programar", "python correr_tests.py", "R: 7"):
            self.assertIn(trozo, t)


class TestRondas(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_preguntas_y_luego_especificacion(self):
        r = E.ronda("un panel de gasto", [], 1, False, self.dir, hermes=FALSO)
        self.assertFalse(r["completo"])
        self.assertEqual(r["preguntas"][0]["opciones"], ["7 días", "30 días"])
        r = E.ronda("un panel de gasto", [{"pregunta": "¿Qué periodo muestra?", "respuesta": "7 días"}], 2, False,
                    self.dir, hermes=FALSO)
        self.assertTrue(r["completo"])
        self.assertEqual(r["id"], "gasto-semanal")
        llamadas = (self.dir / "entrevista_llamadas.txt").read_text(encoding="utf-8").splitlines()
        self.assertEqual(llamadas[0], "deepseek-flash todo True")  # barato y sin herramientas peligrosas

    def test_sensible_va_a_claude(self):
        E.ronda("un panel", [], 1, True, self.dir, hermes=FALSO)
        self.assertTrue((self.dir / "entrevista_llamadas.txt").read_text().startswith("claude-haiku-5-5"))

    def test_reintenta_si_el_json_sale_mal(self):
        r = E.ronda("json roto por favor", [], 1, False, self.dir, hermes=FALSO)
        self.assertFalse(r["completo"])
        self.assertEqual(len((self.dir / "entrevista_llamadas.txt").read_text().splitlines()), 2)

    def test_sin_idea(self):
        with self.assertRaises(E.ErrorEntrevista):
            E.ronda("  ", [], 1, False, self.dir, hermes=FALSO)


if __name__ == "__main__":
    unittest.main()
