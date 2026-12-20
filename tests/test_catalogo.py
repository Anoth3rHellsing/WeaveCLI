"""El catálogo diario de modelos (OpenRouter y models.dev), sin salir a la red."""

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from weave import catalogo, coste, precios

OPENROUTER = {"data": [
    {"id": "deepseek/deepseek-chat-v3:free", "name": "DeepSeek V3 (free)", "context_length": 64000,
     "pricing": {"prompt": "0", "completion": "0"}, "supported_parameters": ["tools", "temperature"],
     "architecture": {"output_modalities": ["text"]}},
    {"id": "meta/llama-libre:free", "name": "Llama libre", "pricing": {"prompt": "0", "completion": "0"},
     "supported_parameters": ["temperature"], "architecture": {"output_modalities": ["text"]},
     "is_open_weight": True, "hugging_face_id": "meta/llama-libre"},
    {"id": "openai/gpt-x", "name": "GPT X\x07 con\ncontrol", "context_length": 400000,
     "pricing": {"prompt": "0.00000125", "completion": "0.00001", "input_cache_read": "0.000000125"},
     "supported_parameters": ["tools"], "reasoning": {"supported_efforts": ["low", "high", "inventado"]},
     "architecture": {"output_modalities": ["text"]}, "is_open_weight": False},
    {"id": "openrouter/auto", "name": "Auto", "pricing": {"prompt": "-1", "completion": "-1"}},
    {"id": "black/pintor", "name": "Solo imágenes", "pricing": {"prompt": "0", "completion": "0"},
     "architecture": {"output_modalities": ["image"]}},
    {"id": "caro/por-peticion", "name": "Cobra por petición", "pricing": {"prompt": "0", "completion": "0", "request": "0.01"}},
    {"id": "--provider", "name": "bandera colada", "pricing": {"prompt": "0", "completion": "0"}},
    {"id": "deepseek/deepseek-chat-v3:free", "name": "repetido", "pricing": {"prompt": "5", "completion": "5"}},
    "basura",
]}
MODELS_DEV = {
    "google": {"models": {"gemini-3-pro": {"name": "Gemini 3 Pro", "tool_call": True, "limit": {"context": 1000000},
                                           "cost": {"input": 2, "output": 12, "cache_read": 0.2},
                                           "reasoning_options": [{"type": "effort", "values": ["low", "high"]}]},
                          "imagen-9": {"name": "Imagen", "modalities": {"output": ["image"]}, "cost": {"input": 1, "output": 1}},
                          "sin-precio": {"name": "Sin precio", "tool_call": False, "open_weights": True}}},
    "no-mapeado": {"models": {"x": {"cost": {"input": 1, "output": 1}}}},
}


def bajar_falso(url):
    return json.dumps(OPENROUTER if "openrouter" in url else MODELS_DEV).encode()


def bajar_roto(url):
    raise catalogo.ErrorCatalogo("sin red")


class TestCatalogo(unittest.TestCase):
    def setUp(self):
        self.db = Path(tempfile.mkdtemp()) / "weave.db"

    def test_openrouter_precios_por_millon_y_gratis(self):
        ms = {m["id"]: m for m in catalogo.normalizar_openrouter(OPENROUTER)}
        self.assertNotIn("--provider", ms)   # un id que parecería una bandera de Hermes no entra
        g = ms["deepseek/deepseek-chat-v3:free"]
        self.assertEqual((g["gratis"], g["entrada"], g["salida"], g["herramientas"], g["nombre"]),
                         (True, 0, 0, True, "DeepSeek V3 (free)"))   # y el repetido no lo pisa
        x = ms["openai/gpt-x"]
        self.assertEqual((x["entrada"], x["salida"], x["cache_lect"], x["contexto"], x["gratis"]), (1.25, 10, 0.125, 400000, False))
        self.assertEqual(x["esfuerzos"], ["low", "high"])
        self.assertNotIn("\n", x["nombre"])
        self.assertNotIn("\x07", x["nombre"])
        self.assertIsNone(ms["openrouter/auto"]["entrada"])     # -1: sin precio fijo, no «gratis»
        self.assertFalse(ms["openrouter/auto"]["gratis"])
        self.assertFalse(ms["caro/por-peticion"]["gratis"])     # cobra por petición
        self.assertFalse(ms["black/pintor"]["texto"])
        with self.assertRaises(catalogo.ErrorCatalogo):
            catalogo.normalizar_openrouter({"error": "x"})

    def test_models_dev_solo_los_proveedores_mapeados(self):
        d = catalogo.normalizar_models_dev(MODELS_DEV, {"gemini": "google", "xai": "xai"})
        self.assertEqual(list(d), ["gemini"])
        g = {m["id"]: m for m in d["gemini"]}["gemini-3-pro"]
        self.assertEqual((g["entrada"], g["salida"], g["cache_lect"], g["herramientas"], g["esfuerzos"]),
                         (2, 12, 0.2, True, ["low", "high"]))
        self.assertEqual(catalogo.mapa_models_dev()["gemini"], "google")

    def test_refrescar_guarda_y_se_puede_consultar(self):
        r = catalogo.refrescar(self.db, bajar=bajar_falso)
        self.assertTrue(r["openrouter"]["ok"] and r["models_dev"]["ok"], r)
        e = catalogo.estado(self.db)
        self.assertEqual((e["openrouter"]["modelos"], e["openrouter"]["gratis"], e["openrouter"]["caducado"]), (6, 2, False))
        self.assertEqual([m["id"] for m in catalogo.gratuitos(self.db)],   # los que admiten herramientas, primero
                         ["deepseek/deepseek-chat-v3:free", "meta/llama-libre:free"])
        self.assertEqual([m["id"] for m in catalogo.buscar("openrouter", "gpt", ruta_db=self.db)], ["openai/gpt-x"])
        self.assertEqual({m["proveedor"] for m in catalogo.buscar(q="", ruta_db=self.db)}, {"openrouter", "gemini"})
        self.assertNotIn("black/pintor", [m["id"] for m in catalogo.buscar("openrouter", gratis=True, ruta_db=self.db)])
        # pesos abiertos: lo que diga la fuente (is_open_weight en OpenRouter, open_weights en models.dev); si calla, no se supone
        abiertos = {m["id"]: m["abierto"] for m in catalogo.buscar(q="", ruta_db=self.db)}
        self.assertEqual((abiertos["meta/llama-libre:free"], abiertos["openai/gpt-x"], abiertos["deepseek/deepseek-chat-v3:free"],
                          abiertos["sin-precio"], abiertos["gemini-3-pro"]), (True, False, None, True, None))
        self.assertEqual(sorted(m["id"] for m in catalogo.buscar(q="", ruta_db=self.db, abiertos=True)),
                         ["meta/llama-libre:free", "sin-precio"])
        self.assertEqual([m["id"] for m in catalogo.buscar("openrouter", gratis=True, ruta_db=self.db, abiertos=True)],
                         ["meta/llama-libre:free"])
        self.assertEqual(catalogo.modelo("gemini", "gemini-3-pro", self.db)["contexto"], 1000000)
        self.assertIsNone(catalogo.modelo("gemini", "no-existe", self.db))

    def test_un_fallo_no_pisa_lo_guardado(self):
        catalogo.refrescar(self.db, bajar=bajar_falso)
        r = catalogo.refrescar(self.db, bajar=bajar_roto, ahora=datetime.now(timezone.utc) + timedelta(minutes=5))
        self.assertEqual((r["openrouter"]["ok"], r["openrouter"]["error"]), (False, "sin red"))
        e = catalogo.estado(self.db)
        self.assertEqual((e["openrouter"]["modelos"], e["openrouter"]["error"]), (6, "sin red"))
        # y una respuesta sin modelos válidos tampoco
        r = catalogo.refrescar(self.db, fuentes=("openrouter",), bajar=lambda url: b'{"data": []}')
        self.assertFalse(r["openrouter"]["ok"])
        self.assertEqual(len(catalogo.modelos("openrouter", self.db)), 6)
        r = catalogo.refrescar(self.db, fuentes=("openrouter",), bajar=lambda url: b"<html>no es json")
        self.assertFalse(r["openrouter"]["ok"])

    def test_tarifa_y_coste_de_un_modelo_que_no_esta_en_precios_yaml(self):
        catalogo.refrescar(self.db, bajar=bajar_falso)
        origen, t = catalogo.tarifa("openrouter", "openai/gpt-x", self.db)
        self.assertEqual((origen, t["entrada"], t["salida"], t["cache_lect"]), ("openrouter", 1.25, 10, 0.125))
        self.assertEqual(catalogo.tarifa("gemini", "gemini-3-pro", self.db)[0], "models.dev")
        self.assertIsNone(catalogo.tarifa("gemini", "sin-precio", self.db))
        self.assertIsNone(catalogo.tarifa("openrouter", "openrouter/auto", self.db))
        d = precios.leer()
        uso = {"input_tokens": 1_000_000, "output_tokens": 100_000}
        tarifa = lambda p, m: catalogo.tarifa(p, m, self.db)
        r = coste.coste(d, "openrouter", "openai/gpt-x", uso, catalogo=tarifa)
        self.assertAlmostEqual(r["coste_usd"], 1.25 + 1.0)
        self.assertEqual(r["tarifa"], "openrouter")       # de dónde salió el precio queda anotado
        r = coste.coste(d, "openrouter", "deepseek/deepseek-chat-v3:free", uso, catalogo=tarifa)
        self.assertEqual(r["coste_usd"], 0)
        r = coste.coste(d, "openrouter", "no/existe", uso, catalogo=tarifa)
        self.assertIsNone(r["coste_usd"])                 # sin precio: no se inventa
        r = coste.coste(d, "openrouter", "openai/gpt-x", uso, catalogo=None)
        self.assertIsNone(r["coste_usd"])

    def test_precios_yaml_manda_sobre_el_catalogo(self):
        d = precios.leer()
        uso = {"input_tokens": 1_000_000, "output_tokens": 0}
        propio = coste.coste(d, "deepseek", "deepseek-flash", uso, catalogo=None)
        con = coste.coste(d, "deepseek", "deepseek-flash", uso,
                          catalogo=lambda p, m: ("models.dev", {"entrada": 999, "salida": 999, "cache_lect": 999}))
        self.assertEqual(propio["coste_usd"], con["coste_usd"])
        self.assertNotEqual(con["tarifa"], "models.dev")

    def test_bajar_solo_https(self):
        for url in ("http://openrouter.ai/api/v1/models", "file:///etc/passwd", "ftp://x/y"):
            with self.assertRaises(catalogo.ErrorCatalogo):
                catalogo.bajar(url)


class TestOrdenCatalogo(unittest.TestCase):
    def test_python_m_weave_catalogo(self):
        from weave import consulta
        db = Path(tempfile.mkdtemp()) / "weave.db"
        lineas = []
        consulta.cmd_catalogo(ruta_db=db, out=lineas.append)
        self.assertIn("sin bajar todavía", lineas[0])
        lineas.clear()
        consulta.cmd_catalogo(refrescar=True, gratis=True, ruta_db=db, bajar=bajar_falso, out=lineas.append)
        texto = "\n".join(lineas)
        self.assertIn("openrouter: 6 modelos", texto)
        self.assertIn("openrouter:deepseek/deepseek-chat-v3:free  —  gratis", texto)
        self.assertIn("meta/llama-libre:free  —  gratis · sin herramientas (solo CHAT)", texto)
        self.assertNotIn("gpt-x", texto)
        self.assertIn("estimación", texto)
        lineas.clear()
        consulta.cmd_catalogo(proveedor="gemini", ruta_db=db, out=lineas.append)
        self.assertIn("gemini:gemini-3-pro  —  2 / 12 USD por millón", "\n".join(lineas))


class TestCapturaConCatalogo(unittest.TestCase):
    def test_openrouter_contesta_con_otro_nombre_y_el_precio_es_el_del_pedido(self):
        from unittest import mock
        from weave import captura
        db = Path(tempfile.mkdtemp()) / "weave.db"
        catalogo.refrescar(db, bajar=bajar_falso)
        ev = {"provider": "openrouter", "model": "openai/gpt-x", "response_model": "gpt-x-2026-11-01",
              "usage": {"input_tokens": 1_000_000, "output_tokens": 0}}
        with mock.patch.object(coste.coste, "__defaults__", (None, lambda p, m: catalogo.tarifa(p, m, db))):
            f = captura.fila(ev, precios.leer())
        self.assertAlmostEqual(f["coste_usd"], 1.25)
        self.assertEqual(f["modelo"], "gpt-x-2026-11-01")   # se anota el que sirvió la llamada


class TestDiario(unittest.TestCase):
    def setUp(self):
        self.db = Path(tempfile.mkdtemp()) / "weave.db"
        self.llamadas = []

    def refrescar(self, ruta_db, fuentes):
        self.llamadas.append(tuple(fuentes))
        return catalogo.refrescar(ruta_db, fuentes, bajar=bajar_falso)

    def test_baja_lo_caducado_y_no_repite_en_el_dia(self):
        d = catalogo.Diario(self.db, refrescar=self.refrescar)
        self.assertEqual(sorted(d.pendientes()), ["models_dev", "openrouter"])
        d.una_pasada()
        d.una_pasada()
        self.assertEqual(self.llamadas, [("openrouter", "models_dev")])
        mañana = datetime.now(timezone.utc) + timedelta(days=1, minutes=1)
        self.assertEqual(sorted(d.pendientes(mañana)), ["models_dev", "openrouter"])

    def test_apagado_en_ajustes_no_baja_nada(self):
        d = catalogo.Diario(self.db, activo=lambda: False, refrescar=self.refrescar)
        d.una_pasada()
        self.assertEqual(self.llamadas, [])

    def test_tras_un_fallo_espera_a_la_hora_siguiente(self):
        d = catalogo.Diario(self.db, refrescar=lambda r, f: catalogo.refrescar(r, f, bajar=bajar_roto))
        d.una_pasada()
        self.assertEqual(d.pendientes(), [])
        self.assertEqual(sorted(d.pendientes(datetime.now(timezone.utc) + timedelta(hours=1, minutes=1))),
                         ["models_dev", "openrouter"])

    def test_un_dia_malo_no_mata_el_hilo(self):
        def revienta(ruta_db, fuentes):
            raise RuntimeError("boom")
        self.assertEqual(catalogo.Diario(self.db, refrescar=revienta).una_pasada(), {"error": "boom"})


if __name__ == "__main__":
    unittest.main()
