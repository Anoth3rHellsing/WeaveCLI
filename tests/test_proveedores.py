"""El catálogo de proveedores de Hermes y la regla de lo sensible."""

import tempfile
import unittest
from pathlib import Path

from weave import ajustes, proveedores


class TestProveedores(unittest.TestCase):
    def test_el_archivo_trae_los_proveedores_de_hermes(self):
        d = proveedores.leer()
        for pid in ("anthropic", "deepseek", "openrouter", "gemini", "openai-api", "xai", "ollama-cloud", "lmstudio"):
            self.assertIn(pid, d)
            self.assertTrue(d[pid]["nombre"])
        self.assertEqual(d["openrouter"]["clave_env"], "OPENROUTER_API_KEY")
        for pid, p in d.items():   # los colores, si están, son #rrggbb: acaban en el CSS del cliente
            if p.get("color"):
                self.assertRegex(p["color"], r"^#[0-9a-f]{6}$", pid)

    def test_no_guarda_ninguna_clave(self):
        texto = proveedores.RUTA.read_text(encoding="utf-8")
        for linea in texto.splitlines():
            if linea.strip().startswith("clave_env:"):   # el nombre de la variable, nunca su valor
                self.assertRegex(linea.split(":", 1)[1].strip(), r"^[A-Z][A-Z0-9_]*$")
        self.assertNotRegex(texto, r"sk-[A-Za-z0-9]{8,}")

    def test_modelo_valido_no_deja_pasar_banderas_ni_rutas_raras(self):
        for bueno in ("claude-sonnet-5-5", "deepseek/deepseek-chat-v3:free", "openai/gpt-5.1", "~moonshot/kimi@k2",
                      "meta-llama/llama-4-70b-instruct"):
            self.assertTrue(proveedores.modelo_valido(bueno), bueno)
        for malo in ("", None, "-m", "--provider", "a b", "a;b", "a\nb", "$(x)", "a" * 200, "a'b", 'a"b', "a|b"):
            self.assertFalse(proveedores.modelo_valido(malo), malo)

    def test_validar(self):
        proveedores.validar("openrouter", "deepseek/deepseek-chat-v3:free")
        proveedores.validar("custom:mi-servidor", "modelo-1")
        for prov, mod in (("no-existe", "x"), ("openrouter", "--yolo"), ("custom:", "x"), ("custom:a b", "x")):
            with self.assertRaises(ValueError):
                proveedores.validar(prov, mod)

    def test_lo_sensible_es_una_lista_de_permitidos(self):
        # no «todo menos DeepSeek»: cualquier proveedor nuevo queda fuera sin tocar nada
        self.assertEqual(proveedores.SENSIBLES, ("anthropic", "gemini"))   # cambiarla es decisión del usuario
        for pid in proveedores.leer():
            self.assertEqual(proveedores.permitido(pid, True), pid in ("anthropic", "gemini"), pid)
            self.assertTrue(proveedores.permitido(pid, False))
        self.assertFalse(proveedores.permitido("custom:local", True))
        with self.assertRaises(ValueError) as e:
            proveedores.exigir("openrouter", True)
        self.assertIn("sensible", str(e.exception))
        proveedores.exigir("openrouter", False)

    def test_lista_dice_si_hay_clave_sin_enseñarla(self):
        d = Path(tempfile.mkdtemp())
        env = d / ".env"
        env.write_text("# claves\nDEEPSEEK_API_KEY=sk-secreta-123456\nexport OPENROUTER_API_KEY='sk-or-otra'\nXAI_API_KEY=\n",
                       encoding="utf-8")
        lista = proveedores.lista(env, entorno={"ANTHROPIC_API_KEY": "sk-ant-x"})
        por = {p["id"]: p for p in lista}
        self.assertTrue(por["deepseek"]["con_clave"])
        self.assertTrue(por["openrouter"]["con_clave"])
        self.assertTrue(por["anthropic"]["con_clave"])
        self.assertFalse(por["xai"]["con_clave"])            # la variable está, pero vacía
        self.assertIsNone(por["lmstudio"]["con_clave"])      # local: no entra con clave
        self.assertTrue(por["anthropic"]["sensible_ok"])
        self.assertFalse(por["openrouter"]["sensible_ok"])
        self.assertNotIn("secreta", repr(lista))
        self.assertNotIn("sk-", repr(lista))


class TestAjustes(unittest.TestCase):
    def setUp(self):
        self.db = Path(tempfile.mkdtemp()) / "weave.db"

    def test_de_fabrica(self):
        a = ajustes.leer(self.db)
        self.assertTrue(a["seleccion_automatica"])
        self.assertFalse(a["orquestador"]["activo"])
        self.assertTrue(a["catalogo_diario"])

    def test_guardar_mezcla_y_valida(self):
        a = ajustes.guardar({"modelo_code": {"proveedor": "openrouter", "modelo": "deepseek/deepseek-chat-v3:free"},
                             "seleccion_automatica": False}, self.db)
        self.assertEqual(a["modelo_code"], {"proveedor": "openrouter", "modelo": "deepseek/deepseek-chat-v3:free",
                                            "esfuerzo": "medium"})
        a = ajustes.guardar({"orquestador": {"activo": True}}, self.db)   # lo demás del orquestador se conserva
        self.assertEqual((a["orquestador"]["activo"], a["orquestador"]["max_pasos"]), (True, 6))
        self.assertFalse(ajustes.leer(self.db)["seleccion_automatica"])
        a = ajustes.guardar({"orquestador": {"max_pasos": 99}}, self.db)
        self.assertEqual(a["orquestador"]["max_pasos"], ajustes.MAX_PASOS)

    def test_no_se_apaga_la_seleccion_sin_modelo_fijo(self):
        with self.assertRaises(ValueError) as e:
            ajustes.guardar({"seleccion_automatica": False}, self.db)
        self.assertIn("modelo fijo", str(e.exception))
        self.assertTrue(ajustes.leer(self.db)["seleccion_automatica"])   # y no se guardó a medias

    def test_rechaza_lo_que_acabaria_en_la_linea_de_hermes(self):
        for malo in ({"modelo_code": {"proveedor": "openrouter", "modelo": "--yolo"}},
                     {"modelo_chat": {"proveedor": "inventado", "modelo": "x"}},
                     {"modelo_code": {"proveedor": "anthropic", "modelo": "claude-opus-5-5", "esfuerzo": "; rm -rf"}},
                     {"favoritos": [{"proveedor": "openrouter", "modelo": "a b"}]},
                     {"orquestador": {"equipo": [{"clave": "x", "proveedor": "deepseek", "modelo": "-m"}]}},
                     {"orquestador": {"equipo": "todos"}},
                     "no es un objeto"):
            with self.assertRaises(ValueError, msg=malo):
                ajustes.guardar(malo, self.db)

    def test_equipo_y_favoritos(self):
        a = ajustes.guardar({"orquestador": {"equipo": [
            {"clave": "Gratis 1!", "proveedor": "openrouter", "modelo": "x/y:free", "esfuerzo": "low", "para": "resúmenes"}]},
            "favoritos": [{"proveedor": "gemini", "modelo": "gemini-3-pro"}, {"proveedor": "gemini", "modelo": "gemini-3-pro"}]},
            self.db)
        self.assertEqual(a["orquestador"]["equipo"], [{"proveedor": "openrouter", "modelo": "x/y:free", "esfuerzo": "low",
                                                       "clave": "gratis1", "para": "resúmenes"}])
        self.assertEqual(a["favoritos"], [{"proveedor": "gemini", "modelo": "gemini-3-pro", "nombre": "gemini-3-pro"}])
        with self.assertRaises(ValueError):   # dos miembros con la misma clave
            ajustes.guardar({"orquestador": {"equipo": [
                {"clave": "a", "proveedor": "deepseek", "modelo": "deepseek-flash"},
                {"clave": "a", "proveedor": "deepseek", "modelo": "deepseek-v4-pro"}]}}, self.db)

    def test_interfaz(self):
        self.assertEqual(ajustes.leer(self.db)["interfaz"], "open-coded")   # la de siempre, de fábrica
        self.assertEqual(ajustes.guardar({"interfaz": "Clean"}, self.db)["interfaz"], "clean")
        self.assertEqual(ajustes.leer(self.db)["interfaz"], "clean")
        with self.assertRaises(ValueError):
            ajustes.guardar({"interfaz": "<script>"}, self.db)
        self.assertEqual(ajustes.leer(self.db)["interfaz"], "clean")

    def test_un_archivo_roto_no_tumba_nada(self):
        ajustes.ruta(self.db).parent.mkdir(parents=True, exist_ok=True)
        ajustes.ruta(self.db).write_text("{esto no es json", encoding="utf-8")
        self.assertEqual(ajustes.leer(self.db), ajustes.normalizar({}))
        ajustes.ruta(self.db).write_text('{"seleccion_automatica": false}', encoding="utf-8")   # sin modelo fijo
        self.assertTrue(ajustes.leer(self.db)["seleccion_automatica"])


if __name__ == "__main__":
    unittest.main()
