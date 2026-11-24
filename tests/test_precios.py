"""Coherencia interna de Instructions/precios.yaml.

No comprueba que los precios sean los vigentes (eso es manual, contra las
páginas oficiales); comprueba que la tabla no tenga erratas evidentes.
"""

import unittest
from datetime import date

from weave import precios

CAMPOS = {"proveedor", "nombre", "entrada", "cache_lect", "salida"}


class TestPrecios(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.datos = precios.leer()
        cls.modelos = precios.modelos(cls.datos)

    def test_hay_modelos_de_los_dos_proveedores(self):
        proveedores = {m["proveedor"] for m in self.modelos.values()}
        self.assertEqual(proveedores, {"anthropic", "deepseek"})

    def test_campos_obligatorios_y_positivos(self):
        for clave, m in self.modelos.items():
            with self.subTest(modelo=clave):
                self.assertLessEqual(CAMPOS, m.keys())
                for campo, valor in m.items():
                    if isinstance(valor, float):
                        self.assertGreater(valor, 0, campo)

    def test_claude_escritura_cache_es_1_25x_y_2x(self):
        for clave, m in self.modelos.items():
            if m["proveedor"] != "anthropic":
                continue
            with self.subTest(modelo=clave):
                self.assertAlmostEqual(m["cache_escr_5m"], m["entrada"] * 1.25)
                self.assertAlmostEqual(m["cache_escr_1h"], m["entrada"] * 2)

    def test_deepseek_pico_es_el_doble_del_valle(self):
        for clave, m in self.modelos.items():
            if m["proveedor"] != "deepseek":
                continue
            for campo in ("entrada", "cache_lect", "salida"):
                with self.subTest(modelo=clave, campo=campo):
                    self.assertAlmostEqual(m[campo + "_pico"], m[campo] * 2)

    def test_haiku_escalones_contiguos(self):
        corto, largo = self.modelos["haiku-5.5"], self.modelos["haiku-5.5-largo"]
        self.assertEqual(corto["prompt_max"] + 1, largo["prompt_min"])

    def test_aviso_de_30_dias(self):
        verificado = date.fromisoformat(str(self.datos["verificado"]))
        self.assertEqual(precios.dias_sin_verificar(self.datos, verificado), 0)
        self.assertEqual(
            precios.dias_sin_verificar(self.datos, date(2026, 12, 25)), 31
        )

    def test_cuadra_con_hermes_en_llamadas_reales(self):
        """Tres llamadas reales del 24-11-2026 (muestras/, no versionado).

        Costes calculados a mano con la tabla; el esperado es el
        estimated_cost_usd que dio Hermes v0.23.4 en --usage-file.
        """
        M = 1_000_000
        h = self.modelos["haiku-5.5"]
        d = self.modelos["deepseek-flash"]
        casos = [
            # Haiku, primera llamada: 4 entrada, 15521 escritura caché 5 min, 4 salida
            (4 * h["entrada"] + 15521 * h["cache_escr_5m"] + 4 * h["salida"],
             0.001942525),
            # Haiku, segunda llamada: el mismo prefijo ya en caché
            (4 * h["entrada"] + 15521 * h["cache_lect"] + 4 * h["salida"],
             0.00015761),
            # DeepSeek Flash en valle (17:55 UTC, martes), sin razonamiento
            (11602 * d["entrada"] + 2 * d["salida"], 0.0017415),
        ]
        for calculado, hermes in casos:
            with self.subTest(hermes=hermes):
                self.assertAlmostEqual(calculado / M, hermes, places=9)

    def test_rechaza_formato_desconocido(self):
        import tempfile, os

        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False,
                                         encoding="utf-8") as f:
            f.write("  huerfana: 1\n")
        try:
            with self.assertRaises(ValueError):
                precios.leer(f.name)
        finally:
            os.unlink(f.name)


if __name__ == "__main__":
    unittest.main()
