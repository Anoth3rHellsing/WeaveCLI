"""Clasificador por reglas y enrutador sombra."""

import unittest
from datetime import datetime, timezone

from weave import enrutado, precios

D = precios.leer()
E = enrutado.leer()
VALLE = datetime(2026, 11, 24, 17, 55, tzinfo=timezone.utc)


class TestLectura(unittest.TestCase):
    def test_las_senales_se_leen(self):
        # si alguien mete una sección entre "## Señales" y su tabla, esto avisa
        self.assertEqual([c for c, _ in E["senales"]], ["dificil", "mecanica", "exploracion", "auxiliar"])
        self.assertTrue(all(claves for _, claves in E["senales"]))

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

    def test_la_tarea_5_ya_no_cae_en_exploracion(self):
        t5 = ("Podrias crear un replacer de fondo de escritorio o entorno de windows que sea una extension de Weave, "
              "muestre progreso de tareas, notificaciones, frase del dia, notificaciones sonoras si necesita al usuario "
              "en una tarea, preservando el estilo de Weave. El proyecto de weave se encuentra en D:\\. Deje una copia "
              "en la carpeta de desktop companion.")
        self.assertEqual(enrutado.clasificar(E, t5)[0], "principal")
        self.assertEqual(enrutado.clasificar(E, "¿Dónde se encuentra el fichero?")[0], "exploracion")  # corta: sí lo es
        self.assertEqual(enrutado.clasificar(E, "Encuentra el fallo de login")[0], "exploracion")
        largo = "Busca " + "x " * 200
        clase, motivo = enrutado.clasificar(E, largo)
        self.assertEqual(clase, "principal")
        self.assertIn("encargo largo", motivo)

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


class TestEscalar(unittest.TestCase):
    def test_escalera(self):
        self.assertEqual(enrutado.escalar("claude-haiku-5-5", "low"), ("deepseek-v4-pro", "medium"))
        self.assertEqual(enrutado.escalar("claude-haiku-5-5", "low", sensible=True), ("claude-sonnet-5-5", "medium"))
        self.assertEqual(enrutado.escalar("claude-sonnet-5-5", "medium"), ("claude-opus-5-5", "high"))
        self.assertEqual(enrutado.escalar("claude-opus-5-5", "high", destino="claude-fable-5-2"), ("claude-fable-5-2", "high"))
        with self.assertRaises(ValueError):
            enrutado.escalar("claude-opus-5-5", "high")  # último peldaño
        with self.assertRaises(ValueError):
            enrutado.escalar("claude-haiku-5-5", "low", sensible=True, destino="deepseek-v4-pro")

    def test_escalar_desde_fable_no_baja_al_primer_peldano(self):
        with self.assertRaisesRegex(ValueError, "más alto"):
            enrutado.escalar("claude-fable-5-2", "high")
        self.assertEqual(enrutado.escalar("claude-fable-5-2", "high", destino="claude-opus-5-5")[0], "claude-opus-5-5")

    def test_destino_y_esfuerzo(self):
        self.assertEqual(enrutado.escalar("claude-haiku-5-5", "low", destino="claude-opus-5-5"), ("claude-opus-5-5", "medium"))
        self.assertEqual(enrutado.escalar("claude-haiku-5-5", "low", destino="claude-opus-5-5", esfuerzo="high"),
                         ("claude-opus-5-5", "high"))
        self.assertEqual(enrutado.escalar("claude-opus-5-5", "medium", destino="claude-opus-5-5", esfuerzo="high"),
                         ("claude-opus-5-5", "high"))  # mismo modelo, más esfuerzo: vale
        with self.assertRaises(ValueError):
            enrutado.escalar("claude-opus-5-5", "high", destino="claude-opus-5-5")
        with self.assertRaises(ValueError):
            enrutado.escalar("claude-opus-5-5", "high", destino="claude-sonnet-5-5", esfuerzo="ultra")

    def test_alias(self):
        self.assertEqual(enrutado.modelo_de_alias("Opus"), "claude-opus-5-5")
        self.assertEqual(enrutado.modelo_de_alias("pro"), "deepseek-v4-pro")
        self.assertEqual(enrutado.modelo_de_alias("claude-sonnet-5-5"), "claude-sonnet-5-5")
        self.assertIsNone(enrutado.modelo_de_alias("gpt"))
        for m in enrutado.ESCALERA + list(enrutado.ALIAS.values()):
            enrutado._proveedor(D, m)  # todos tienen precio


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
