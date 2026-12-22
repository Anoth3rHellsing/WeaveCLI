"""Lectura de data/ajustes.json cuando algo de dentro no vale."""

import json
import tempfile
import unittest
from pathlib import Path

from weave import ajustes


class TestLeer(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "weave.db"

    def escribir(self, texto):
        ajustes.ruta(self.db).write_text(texto, encoding="utf-8")

    def test_un_ajuste_no_valido_no_borra_los_demas(self):
        # antes, una interfaz desconocida (p. ej. al volver a una versión anterior) quitaba el tope de gasto
        self.escribir(json.dumps({"interfaz": "de-otra-version", "presupuesto": {"usd": 2.5, "vueltas": 7},
                                  "seleccion_automatica": False, "cola": {"a_la_vez": 2},
                                  "modelo_code": {"proveedor": "anthropic", "modelo": "claude-haiku-5-5", "esfuerzo": "low"}}))
        a = ajustes.leer(self.db)
        self.assertEqual(a["interfaz"], ajustes.DEFECTO["interfaz"])
        self.assertEqual(a["presupuesto"], {"usd": 2.5, "vueltas": 7})
        self.assertEqual((a["cola"]["a_la_vez"], a["seleccion_automatica"]), (2, False))
        ajustes.guardar({"catalogo_diario": False}, self.db)   # y guardar otra cosa no los pierde
        self.assertEqual(ajustes.leer(self.db)["presupuesto"]["usd"], 2.5)

    def test_sin_modelo_fijo_valido_vuelve_la_seleccion_automatica(self):
        self.escribir(json.dumps({"seleccion_automatica": False, "modelo_code": {"modelo": "--yolo"}, "cola": {"a_la_vez": 2}}))
        a = ajustes.leer(self.db)
        self.assertEqual((a["seleccion_automatica"], a["modelo_code"], a["cola"]["a_la_vez"]), (True, None, 2))

    def test_un_archivo_roto_o_que_no_es_un_objeto_vale_como_de_fabrica(self):
        for texto in ("{roto", "[1, 2]", "null", '"hola"'):
            with self.subTest(texto=texto):
                self.escribir(texto)
                self.assertEqual(ajustes.leer(self.db), ajustes.normalizar({}))


if __name__ == "__main__":
    unittest.main()
