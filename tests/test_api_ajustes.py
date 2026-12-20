"""API de ajustes, catálogo de modelos y orquestador, de punta a punta con un Hermes falso."""

import shutil
import tempfile
import threading
import unittest
import unittest.mock
from http.server import ThreadingHTTPServer
from pathlib import Path

from weave import ajustes, ejecutor, servidor, tareas
from tests.test_catalogo import bajar_falso
from tests.test_ejecutor import FALSO
from tests.test_ramas import _repo
from tests import test_servidor


class TestAPIAjustes(unittest.TestCase):
    pedir, esperar = test_servidor.TestAPI.pedir, test_servidor.TestAPI.esperar

    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp())
        cls.repo = _repo(cls.dir)
        cls.db = db = cls.dir / "weave.db"
        env = cls.dir / "hermes.env"
        env.write_text("OPENROUTER_API_KEY=sk-or-valor-secreto-1234\n", encoding="utf-8")

        class M(servidor.Manejador):
            ruta_db = db
            dir_bugs = cls.dir / "bugs"
            ejecutor = ejecutor.Ejecutor(db, hermes=FALSO)
            env_hermes = env
            catalogo_bajar = staticmethod(bajar_falso)

        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), M)
        cls.puerto = cls.srv.server_address[1]
        cls.url = f"http://127.0.0.1:{cls.puerto}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        st, cls.p = cls.pedir(cls, "POST", "/api/proyectos", {"ruta": str(cls.repo), "comando_tests": "python -c \"print('ok')\""})
        assert st == 200, cls.p

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        shutil.rmtree(cls.dir, ignore_errors=True)

    def setUp(self):
        ajustes.ruta(self.db).unlink(missing_ok=True)

    def test_1_ajustes_de_fabrica_proveedores_y_claves(self):
        st, d = self.pedir("GET", "/api/ajustes")
        self.assertEqual(st, 200, d)
        self.assertTrue(d["ajustes"]["seleccion_automatica"])
        por = {p["id"]: p for p in d["proveedores"]}
        self.assertTrue(por["openrouter"]["con_clave"])
        self.assertGreater(len(por), 30)                       # todos los proveedores de Hermes
        self.assertNotIn("valor-secreto", repr(d))             # se dice si hay clave, nunca cuál
        self.assertEqual((d["ajustes"]["interfaz"], d["interfaces"]), ("open-coded", ["open-coded", "clean"]))
        self.assertEqual((d["ajustes"]["rendimiento"], d["rendimientos"]), ("auto", ["auto", "completo", "ahorro"]))
        st, m = self.pedir("GET", "/api/modelos")
        marca = {p["id"]: p["sensible_ok"] for p in m["proveedores"]}
        self.assertEqual((marca["anthropic"], marca["deepseek"], marca["openrouter"]), (True, False, False))
        self.assertNotIn("con_clave", repr(m))                 # esta ruta la leen los módulos: nada de las claves
        self.assertEqual(d["orquestador"]["director"]["modelo"], "claude-sonnet-5-5")
        self.assertEqual({m["clave"] for m in d["orquestador"]["equipo"]}, {"exploracion", "mecanica", "principal", "dificil"})

    def test_2_rendimiento(self):
        st, d = self.pedir("POST", "/api/ajustes", {"rendimiento": "ahorro"})
        self.assertEqual((st, d["ajustes"]["rendimiento"]), (200, "ahorro"))
        st, e = self.pedir("POST", "/api/ajustes", {"rendimiento": "turbo"})
        self.assertEqual(st, 400)
        self.assertIn("rendimiento", e["error"])
        st, d = self.pedir("GET", "/api/ajustes")
        self.assertEqual(d["ajustes"]["rendimiento"], "ahorro")      # lo que no vale no pisa lo guardado

    def test_2_guardar_valida(self):
        st, e = self.pedir("POST", "/api/ajustes", {"seleccion_automatica": False})
        self.assertEqual(st, 400)
        self.assertIn("modelo fijo", e["error"])
        st, e = self.pedir("POST", "/api/ajustes", {"modelo_code": {"proveedor": "openrouter", "modelo": "--yolo"}})
        self.assertEqual(st, 400)
        st, d = self.pedir("POST", "/api/ajustes", {"seleccion_automatica": False,
                                                     "modelo_code": {"proveedor": "deepseek", "modelo": "deepseek-flash", "esfuerzo": "low"}})
        self.assertEqual(st, 200, d)
        self.assertFalse(d["ajustes"]["seleccion_automatica"])
        # sin la cabecera del cliente no se cambian los ajustes (otra web abierta en el navegador)
        st, _ = self.pedir("POST", "/api/ajustes", {"seleccion_automatica": True}, {"X-Weave": "0"})
        self.assertEqual(st, 403)

    def test_2b_escalada_por_tests_y_tasa_de_exito(self):
        st, d = self.pedir("GET", "/api/ajustes")
        self.assertEqual(d["ajustes"]["escalada"], {"activa": True, "max": 2})
        st, d = self.pedir("POST", "/api/ajustes", {"escalada": {"max": 99}})       # por partes y con tope
        self.assertEqual(d["ajustes"]["escalada"], {"activa": True, "max": 4})
        st, d = self.pedir("POST", "/api/ajustes", {"escalada": {"activa": False}})
        self.assertEqual(d["ajustes"]["escalada"], {"activa": False, "max": 4})
        st, e = self.pedir("POST", "/api/ajustes", {"escalada": {"max": "muchas"}})
        self.assertEqual(st, 400, e)
        st, d = self.pedir("GET", "/api/exito")
        self.assertEqual((st, d["filas"], d["min_intentos"]), (200, [], 5))
        st, t = self.pedir("POST", "/api/tareas", {"proyecto_id": self.p["id"], "texto": "Renombra la función x"})
        self.esperar(t["id"])
        st, d = self.pedir("GET", "/api/exito?dias=1")
        self.assertEqual([(f["clase"], f["modelo"], f["esfuerzo"], f["intentos"], f["exitos"]) for f in d["filas"]],
                         [("mecanica", "deepseek-v4-pro", "medium", 1, 1)])
        self.assertAlmostEqual(d["filas"][0]["tasa"], 2 / 3)
        st, r = self.pedir("POST", f"/api/tareas/{t['id']}/tests", {})             # [T] a mano: el mismo intento
        st, d = self.pedir("GET", "/api/exito")
        self.assertEqual(d["filas"][0]["intentos"], 1)

    def test_3_la_seleccion_apagada_fija_el_modelo_de_las_tareas(self):
        self.pedir("POST", "/api/ajustes", {"seleccion_automatica": False,
                                            "modelo_code": {"proveedor": "deepseek", "modelo": "deepseek-flash", "esfuerzo": "low"}})
        st, e = self.pedir("POST", "/api/enrutar", {"proyecto_id": self.p["id"], "texto": "Diseña la arquitectura"})
        self.assertEqual((e["modelo"], e["origen"], e["orquestar"]), ("deepseek-flash", "ajustes", False), e)
        st, r = self.pedir("POST", "/api/tareas", {"proyecto_id": self.p["id"], "texto": "Diseña y escribe fijo"})
        t = self.esperar(r["id"])
        self.assertEqual((t["estado"], t["proveedor"], t["modelo"], t["esfuerzo"], t["eleccion"]),
                         ("lista", "deepseek", "deepseek-flash", "low", "ajustes"))
        # elegir a mano sigue mandando, con cualquier proveedor de Hermes
        st, e = self.pedir("POST", "/api/enrutar", {"proyecto_id": self.p["id"], "texto": "x",
                                                    "manual": {"proveedor": "openrouter", "modelo": "meta/llama-libre:free"}})
        self.assertEqual((e["proveedor"], e["modelo"], e["origen"]), ("openrouter", "meta/llama-libre:free", "manual"))
        st, e = self.pedir("POST", "/api/tareas", {"proyecto_id": self.p["id"], "texto": "x",
                                                   "manual": {"proveedor": "openrouter", "modelo": "-m"}})
        self.assertEqual(st, 400)

    def test_4_catalogo_y_modelos_gratuitos(self):
        st, d = self.pedir("GET", "/api/catalogo?proveedor=openrouter")
        self.assertEqual((st, d["modelos"]), (200, []))
        self.assertTrue(d["estado"]["openrouter"]["caducado"])
        st, d = self.pedir("POST", "/api/catalogo/refrescar")
        self.assertEqual(st, 200, d)
        self.assertTrue(d["resultado"]["openrouter"]["ok"])
        st, d = self.pedir("GET", "/api/catalogo?proveedor=openrouter&gratis=1")
        self.assertEqual([m["id"] for m in d["modelos"]], ["deepseek/deepseek-chat-v3:free", "meta/llama-libre:free"])
        st, d = self.pedir("GET", "/api/catalogo?q=gemini")
        self.assertEqual([(m["proveedor"], m["id"]) for m in d["modelos"]], [("gemini", "gemini-3-pro")])
        st, d = self.pedir("GET", "/api/catalogo?proveedor=nadie")
        self.assertEqual(st, 400)
        # los gratuitos y los favoritos aparecen para elegir, sin tocar precios.yaml
        self.pedir("POST", "/api/ajustes", {"favoritos": [{"proveedor": "gemini", "modelo": "gemini-3-pro", "nombre": "Gemini"}]})
        st, d = self.pedir("GET", "/api/modelos")
        por = {(m["proveedor"], m["id"]): m for m in d["modelos"]}
        self.assertEqual(por[("openrouter", "deepseek/deepseek-chat-v3:free")]["origen"], "gratis")
        self.assertTrue(por[("openrouter", "deepseek/deepseek-chat-v3:free")]["gratis"])
        self.assertEqual((por[("gemini", "gemini-3-pro")]["origen"], por[("gemini", "gemini-3-pro")]["entrada"]), ("favorito", 2))
        self.assertEqual(por[("deepseek", "deepseek-flash")]["origen"], "precios")
        self.assertIn({"id": "openrouter", "nombre": "OpenRouter", "color": "#19d3c5", "sensible_ok": False}, d["proveedores"])
        self.assertNotIn("con_clave", repr(d))   # esta ruta la leen los módulos: nada sobre las claves
        # un modelo que el catálogo marca sin herramientas no vale para una tarea de código
        st, e = self.pedir("POST", "/api/tareas", {"proyecto_id": self.p["id"], "texto": "escribe x",
                                                   "manual": {"proveedor": "openrouter", "modelo": "meta/llama-libre:free"}})
        self.assertEqual(st, 400, e)
        self.assertIn("herramientas", e["error"])

    def test_5_tarea_orquestada_por_la_api(self):
        st, e = self.pedir("POST", "/api/enrutar", {"proyecto_id": self.p["id"], "texto": "x", "orquestar": True})
        self.assertEqual((e["origen"], e["orquestar"], e["modelo"]), ("orquestador", True, "claude-sonnet-5-5"))
        st, r = self.pedir("POST", "/api/tareas", {"proyecto_id": self.p["id"], "orquestar": True,
                                                   "texto": "plan: mecanica=escribe alfa | exploracion=escribe beta"})
        self.assertEqual(st, 200, r)
        t = self.esperar(r["id"])
        self.assertEqual((t["estado"], t["modo"], t["modelo"]), ("lista", "orquestador", "claude-sonnet-5-5"), t)   # acaba el revisor
        st, ev = self.pedir("GET", f"/api/tareas/{r['id']}/eventos?desde=0")
        planes = [e["datos"]["orquestador"] for e in ev if e["tipo"] == "sistema" and (e["datos"] or {}).get("orquestador")]
        self.assertEqual([p["clave"] for p in planes[0]["plan"]], ["mecanica", "exploracion"])
        self.assertEqual([(p["paso"], p["de"], p["proveedor"]) for p in planes[1:3]], [(1, 2, "deepseek"), (2, 2, "anthropic")])
        self.assertEqual((planes[3]["revisor"]["modelo"], planes[4]["revision"]["cumple"]), ("claude-sonnet-5-5", True))
        # la lista trae el coste de todas en una consulta, con las mismas claves de antes
        st, lista = self.pedir("GET", "/api/tareas")
        fila = next(x for x in lista if x["id"] == r["id"])
        for k in ("coste_usd", "llamadas", "sin_precio", "tokens", "ultima_llamada", "trabajando", "seccion"):
            self.assertIn(k, fila)

    def test_6_escalar_a_otro_proveedor(self):
        st, r = self.pedir("POST", "/api/tareas", {"proyecto_id": self.p["id"], "texto": "escribe gamma"})
        self.esperar(r["id"])
        st, e = self.pedir("POST", f"/api/tareas/{r['id']}/escalar", {"modelo": "openai/gpt-x", "proveedor": "openrouter",
                                                                      "texto": "escribe delta"})
        self.assertEqual(st, 200, e)
        t = self.esperar(r["id"])
        self.assertEqual((t["estado"], t["proveedor"], t["modelo"]), ("lista", "openrouter", "openai/gpt-x"))
        st, e = self.pedir("POST", f"/api/tareas/{r['id']}/escalar", {"modelo": "--resume", "proveedor": "openrouter"})
        self.assertEqual(st, 400)
        st, e = self.pedir("POST", f"/api/tareas/{r['id']}/escalar", {"modelo": "openrouter:meta/otro"})   # proveedor:modelo
        self.assertEqual(st, 200, e)
        self.assertEqual(self.esperar(r["id"])["modelo"], "meta/otro")


class TestCostes(unittest.TestCase):
    def test_costes_por_lote_cuadra_con_el_de_una_tarea(self):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        con = tareas.conectar(d / "weave.db")
        filas = [{"id": 1, "sesion_id": "s1", "sesiones_previas": '["s0"]'}, {"id": 2, "sesion_id": "s2", "sesiones_previas": None},
                 {"id": 3, "sesion_id": None, "sesiones_previas": None}]
        runs = [("s0", None, 1.0, 10), ("s1", None, 2.0, 20), ("hija", "s1", 0.5, 5), ("s2", None, None, 7),
                ("otra", None, 9.0, 90), ("s2", "s1", 0.25, 1)]
        for i, (ses, madre, usd, tok) in enumerate(runs):
            con.execute("INSERT INTO runs (ts_utc, proyecto, clase_tarea, proveedor, modelo, sesion_id, sesion_madre, coste_usd, "
                        "tokens_entrada) VALUES (?, 'p', 'principal', 'x', 'y', ?, ?, ?, ?)", (f"2026-12-20T10:00:0{i}+00:00", ses, madre, usd, tok))
        con.commit()
        with unittest.mock.patch.object(tareas, "_LOTE", 1):   # un lote por sesión: los pares no se cuentan dos veces
            por_lotes = tareas.costes(con, filas)
        junto = tareas.costes(con, filas)
        self.assertEqual(por_lotes, junto)
        for f in filas:
            suelto = tareas.coste(con, tareas.sesiones(f))
            self.assertEqual({k: junto[f["id"]][k] for k in suelto}, suelto, f)
        self.assertEqual((junto[1]["coste_usd"], junto[1]["llamadas"], junto[1]["tokens"]), (3.75, 4, 36))
        self.assertEqual((junto[2]["llamadas"], junto[2]["sin_precio"]), (2, 1))
        self.assertEqual(junto[1]["ultima_llamada"], "2026-12-20T10:00:05+00:00")
        self.assertEqual(junto[3], {"coste_usd": 0.0, "llamadas": 0, "sin_precio": 0, "tokens": 0, "ultima_llamada": None})
        plan = " ".join(r[3] for r in con.execute("EXPLAIN QUERY PLAN SELECT 1 FROM runs WHERE sesion_madre IN ('a')"))
        self.assertIn("runs_madre", plan)   # con índice: no recorre la tabla
        con.close()


if __name__ == "__main__":
    unittest.main()
