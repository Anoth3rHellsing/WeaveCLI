"""Clasificador por reglas y enrutador sombra."""

import unittest
from datetime import datetime, timezone

from weave import enrutado, precios

D = precios.leer()
E = enrutado.leer()
VALLE = datetime(2026, 11, 24, 17, 55, tzinfo=timezone.utc)


class TestLectura(unittest.TestCase):
    def test_tabla_completa(self):
        self.assertEqual(set(E["reglas"]),
                         {"auxiliar", "exploracion", "mecanica", "principal", "dificil"})
        self.assertEqual(E["reglas"]["mecanica"]["modelo"], "deepseek-v4-pro")
        self.assertIsNone(E["reglas"]["principal"]["si_largo"])

    def test_todos_los_modelos_tienen_precio(self):
        for clase, r in E["reglas"].items():
            for m in (r["modelo"], r["si_sensible"], r["si_largo"]):
                if m:
                    with self.subTest(clase=clase, modelo=m):
                        enrutado._proveedor(D, m)

    def test_ninguna_opcion_sensible_es_deepseek(self):
        for clase, r in E["reglas"].items():
            with self.subTest(clase=clase):
                self.assertEqual(enrutado._proveedor(D, r["si_sensible"]), "anthropic")


class TestClasificar(unittest.TestCase):
    def test_casos(self):
        casos = [
            ("¿Por qué falla el test de login a veces?", "dificil"),
            ("Diseña la arquitectura del panel", "dificil"),
            ("Renombra la función calcular a coste", "mecanica"),
            ("Implementa el plan de la fase 2", "mecanica"),
            ("¿Dónde está definida la tabla runs?", "exploracion"),
            ("Escribe el mensaje de commit", "auxiliar"),
            ("Añade un comando nuevo al CLI", "principal"),
            ("Dame información del proyecto", "principal"),  # no es "format"
            ("Revisa los findings del informe", "principal"),  # no es "find"
            ("", "principal"),
        ]
        for mensaje, esperado in casos:
            with self.subTest(mensaje=mensaje):
                self.assertEqual(enrutado.clasificar(E, mensaje)[0], esperado)

    def test_prioridad_dificil_sobre_exploracion(self):
        clase, motivo = enrutado.clasificar(E, "Busca por qué falla el cuadre")
        self.assertEqual((clase, motivo), ("dificil", "por que fall*"))

    def test_terminaciones_con_asterisco(self):
        casos = [
            ("¿Por qué fallará el cuadre?", "dificil"),
            ("Estoy depurando el plugin", "dificil"),
            ("Arregla los tests rotos", "mecanica"),
            ("Formatear todo el módulo", "mecanica"),
            ("Buscando el origen del dato", "exploracion"),
            ("Mejora el clasificador", "principal"),  # 'clasifica' sigue siendo exacta
        ]
        for mensaje, esperado in casos:
            with self.subTest(mensaje=mensaje):
                self.assertEqual(enrutado.clasificar(E, mensaje)[0], esperado)

    def test_patron(self):
        import re
        self.assertTrue(re.search(enrutado._patron("fall*"), "fallara"))
        self.assertFalse(re.search(enrutado._patron("fall*"), "sinfallas"))
        self.assertFalse(re.search(enrutado._patron("find"), "findings"))

    def test_auxiliar_de_hermes_ignora_el_texto(self):
        self.assertEqual(enrutado.clasificar(E, "depura esto", auxiliar=True)[0], "auxiliar")


class TestElegir(unittest.TestCase):
    def test_eleccion_normal(self):
        self.assertEqual(enrutado.elegir(E, D, "mecanica", 5_000),
                         ("deepseek", "deepseek-v4-pro", "medium"))

    def test_sensible_nunca_deepseek(self):
        self.assertEqual(enrutado.elegir(E, D, "mecanica", 5_000, sensible=True)[1],
                         "claude-sonnet-5-5")
        self.assertEqual(enrutado.elegir(E, D, "exploracion", 200_000, sensible=True)[1],
                         "claude-haiku-5-5")

    def test_prompt_largo(self):
        self.assertEqual(enrutado.elegir(E, D, "exploracion", 100_000)[1], "claude-haiku-5-5")
        self.assertEqual(enrutado.elegir(E, D, "exploracion", 100_001)[1], "deepseek-flash")

    def test_id_con_prefijo_o_mayusculas(self):
        self.assertEqual(enrutado._proveedor(D, "anthropic/Claude-Opus-5-5"), "anthropic")

    def test_clase_desconocida_usa_principal(self):
        self.assertEqual(enrutado.elegir(E, D, "sin_clasificar", 10)[1], "claude-sonnet-5-5")


class TestSombra(unittest.TestCase):
    def test_reprecia_los_mismos_tokens(self):
        # Opus real, sombra mecánica → V4 Pro: 1M entrada + 100k salida en valle.
        usage = {"input_tokens": 1_000_000, "output_tokens": 100_000}
        s = enrutado.sombra(E, D, "mecanica", usage, VALLE)
        self.assertEqual(s["eleccion"], "deepseek-v4-pro/medium")
        self.assertAlmostEqual(s["coste_usd"], 0.66 + 0.198)

    def test_escritura_de_cache_en_deepseek_se_cobra_como_entrada(self):
        usage = {"cache_write_tokens": 1_000_000}
        s = enrutado.sombra(E, D, "mecanica", usage, VALLE)
        self.assertAlmostEqual(s["coste_usd"], 0.66)


if __name__ == "__main__":
    unittest.main()
