"""Función de coste, con casos calculados a mano sobre precios.yaml."""

import unittest
from datetime import datetime, timezone

from weave import coste, precios

D = precios.leer()
UTC = timezone.utc
# 24-11-2026 es martes.
MARTES_VALLE = datetime(2026, 11, 24, 17, 55, tzinfo=UTC)


def c(proveedor, modelo, ts=MARTES_VALLE, **usage):
    return coste.coste(D, proveedor, modelo, usage, ts)


class TestHoraPico(unittest.TestCase):
    def test_franjas(self):
        casos = [
            (datetime(2026, 11, 24, 0, 59, tzinfo=UTC), False),
            (datetime(2026, 11, 24, 1, 0, tzinfo=UTC), True),
            (datetime(2026, 11, 24, 3, 59, tzinfo=UTC), True),
            (datetime(2026, 11, 24, 4, 0, tzinfo=UTC), False),
            (datetime(2026, 11, 24, 6, 0, tzinfo=UTC), True),
            (datetime(2026, 11, 24, 9, 59, tzinfo=UTC), True),
            (datetime(2026, 11, 24, 10, 0, tzinfo=UTC), False),
            (datetime(2026, 11, 28, 2, 0, tzinfo=UTC), False),  # sábado
            (datetime(2026, 11, 30, 2, 0, tzinfo=UTC), True),   # lunes
        ]
        for ts, esperado in casos:
            with self.subTest(ts=ts):
                self.assertEqual(coste.es_hora_pico(D, ts), esperado)

    def test_hora_bogota(self):
        # Domingo 22:00 en Bogotá (UTC-5) = lunes 03:00 UTC: pico.
        from datetime import timedelta
        bogota = timezone(timedelta(hours=-5))
        self.assertTrue(coste.es_hora_pico(D, datetime(2026, 11, 29, 22, 0, tzinfo=bogota)))


class TestCoste(unittest.TestCase):
    def test_deepseek_valle_y_pico(self):
        # 1,000,000 sin caché + 1,000,000 de salida en Flash.
        valle = c("deepseek", "deepseek-flash", input_tokens=1_000_000, output_tokens=1_000_000)
        self.assertAlmostEqual(valle["coste_usd"], 0.15 + 0.60)
        self.assertFalse(valle["hora_pico"])
        pico = c("deepseek", "deepseek-flash", datetime(2026, 11, 24, 2, 0, tzinfo=UTC),
                 input_tokens=1_000_000, output_tokens=1_000_000)
        self.assertAlmostEqual(pico["coste_usd"], 0.30 + 1.20)
        self.assertTrue(pico["hora_pico"])

    def test_deepseek_lectura_cache(self):
        # V4 Pro: 200k de caché a 0.022 + 50k sin caché a 0.66 + 10k salida a 1.98
        r = c("deepseek", "deepseek-v4-pro", input_tokens=50_000,
              cache_read_tokens=200_000, output_tokens=10_000)
        self.assertAlmostEqual(r["coste_usd"], 0.0044 + 0.033 + 0.0198)

    def test_claude_escritura_5m_y_1h(self):
        # Sonnet 5.5: 30k escritos, de ellos 10k a 1 hora.
        # 20k * 2.50 + 10k * 4.00 = 0.05 + 0.04
        r = c("anthropic", "claude-sonnet-5-5", cache_write_tokens=30_000,
              cache_write_by_ttl=[["5m", 20_000], ["1h", 10_000]])
        self.assertAlmostEqual(r["coste_usd"], 0.09)
        self.assertEqual((r["escr_5m"], r["escr_1h"]), (20_000, 10_000))

    def test_desglose_por_ttl_como_dict(self):
        r = c("anthropic", "claude-sonnet-5-5", cache_write_tokens=30_000,
              cache_write_by_ttl={"5m": 20_000, "1h": 10_000})
        self.assertAlmostEqual(r["coste_usd"], 0.09)

    def test_claude_escritura_sin_desglose_es_5m(self):
        r = c("anthropic", "claude-opus-5-5", cache_write_tokens=100_000)
        self.assertAlmostEqual(r["coste_usd"], 0.5)  # 100k * 5.00

    def test_haiku_escalon(self):
        # 100,000 justos: escalón corto. 90k caché + 10k sin caché + 1k salida.
        corto = c("anthropic", "claude-haiku-5-5", input_tokens=10_000,
                  cache_read_tokens=90_000, output_tokens=1_000)
        self.assertEqual(corto["tarifa"], "haiku-5.5")
        self.assertAlmostEqual(corto["coste_usd"], (10_000 * 0.10 + 90_000 * 0.01 + 1_000 * 0.50) / 1e6)
        # Un token más y toda la petición pasa al escalón largo.
        largo = c("anthropic", "claude-haiku-5-5", input_tokens=10_001,
                  cache_read_tokens=90_000, output_tokens=1_000)
        self.assertEqual(largo["tarifa"], "haiku-5.5-largo")
        self.assertAlmostEqual(largo["coste_usd"], (10_001 * 0.50 + 90_000 * 0.05 + 1_000 * 2.50) / 1e6)

    def test_el_razonamiento_no_se_suma_dos_veces(self):
        r = c("deepseek", "deepseek-flash", output_tokens=1_000, reasoning_tokens=800)
        self.assertAlmostEqual(r["coste_usd"], 1_000 * 0.60 / 1e6)

    def test_id_con_prefijo_de_proveedor(self):
        r = c("anthropic", "anthropic/claude-opus-5-5", output_tokens=1_000_000)
        self.assertAlmostEqual(r["coste_usd"], 20.0)

    def test_modelo_desconocido_no_inventa_precio(self):
        r = c("anthropic", "claude-opus-4-6", output_tokens=1_000)
        self.assertIsNone(r["coste_usd"])
        r = c("deepseek", "claude-opus-5-5", output_tokens=1_000)  # proveedor cruzado
        self.assertIsNone(r["coste_usd"])

    def test_usage_vacio(self):
        self.assertEqual(c("deepseek", "deepseek-flash")["coste_usd"], 0)
        self.assertEqual(coste.coste(D, "deepseek", "deepseek-flash", None, MARTES_VALLE)["coste_usd"], 0)


if __name__ == "__main__":
    unittest.main()
