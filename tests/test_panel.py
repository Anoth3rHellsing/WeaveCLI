"""Panel local: datos, paquete de bugs y servidor HTTP (en un puerto libre)."""

import json
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path

from weave import panel, registro, servidor

AHORA = datetime(2026, 11, 24, 15, 0).astimezone()


def _poblar(con):
    base = {"ts_utc": "2026-11-24T19:00:00.000+00:00", "proveedor": "deepseek"}
    filas = [
        dict(base, proyecto="almagre-deepseek", modelo="deepseek-v4-pro", clase_tarea="principal",
             turno_id="t1", coste_usd=0.30, coste_sombra=0.90, tokens_entrada=1000,
             tokens_cache_lect=3000, tokens_salida=500, tokens_razon=200, api_request_id="1"),
        dict(base, ts_utc="2026-11-24T19:20:00.000+00:00", proyecto="almagre-deepseek",
             modelo="deepseek-v4-pro", clase_tarea="principal", turno_id="t1", coste_usd=0.10,
             coste_sombra=0.30, tokens_entrada=100, api_request_id="2"),
        dict(base, proyecto="almagre-claude", proveedor="anthropic", modelo="claude-opus-5-5",
             clase_tarea="principal", turno_id="t2", coste_usd=2.00, coste_sombra=1.00,
             tokens_entrada=10, tokens_cache_escr_5m=90, api_request_id="3"),
        dict(base, proyecto="weave-pruebas", modelo="deepseek-flash", clase_tarea="mecanica",
             turno_id="t3", coste_usd=0.01, coste_sombra=0.02, api_request_id="4"),
    ]
    for f in filas:
        registro.insertar(con, f)


class TestResumen(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        (self.dir / "almagre-claude" / "dist").mkdir(parents=True)
        (self.dir / "almagre-claude" / "dist" / "pelicula.html").write_text("<p>peli</p>", encoding="utf-8")
        self.con = registro.conectar(":memory:")
        _poblar(self.con)

    def tearDown(self):
        self.con.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_proyectos_y_comparativa(self):
        r = panel.resumen(self.con, dir_peliculas=self.dir, ahora=AHORA)
        p = {x["proyecto"]: x for x in r["proyectos"]}
        self.assertEqual(list(p)[0], "almagre-claude")  # ordenado por coste
        self.assertTrue(p["almagre-claude"]["pelicula"])
        self.assertFalse(p["almagre-deepseek"]["pelicula"])
        self.assertAlmostEqual(p["almagre-deepseek"]["coste"], 0.40)
        self.assertEqual(p["almagre-deepseek"]["tareas"], 1)
        self.assertEqual(p["almagre-deepseek"]["minutos"], 20.0)
        self.assertEqual(p["almagre-deepseek"]["acierto_cache"], round(3000 / 4100, 3))
        self.assertAlmostEqual(r["hoy"]["total"], 2.41)

    def test_sombra_con_exclusion(self):
        todo = panel.resumen(self.con, dir_peliculas=self.dir, ahora=AHORA)["sombra"]
        sin = panel.resumen(self.con, ["weave-pruebas"], self.dir, AHORA)["sombra"]
        self.assertAlmostEqual(todo["real"], 2.41)
        self.assertAlmostEqual(sin["real"], 2.40)
        self.assertAlmostEqual(sin["ahorro"], 2.40 - 2.20)
        self.assertEqual(sin["excluidos"], ["weave-pruebas"])
        json.dumps(todo)  # serializable

    def test_fugas_de_proyectos_sensibles(self):
        base = {"ts_utc": "2026-11-24T19:30:00.000+00:00", "clase_tarea": "x", "proyecto": "secreto",
                "sensible": 1}
        registro.insertar(self.con, dict(base, proveedor="anthropic", modelo="claude-opus-5-5",
                                         api_request_id="s1"))  # permitido
        registro.insertar(self.con, dict(base, proveedor="nous", modelo="nous/welcome",
                                         tarea_aux="vision", api_request_id="s2"))
        registro.insertar(self.con, dict(base, proveedor="nous", modelo="nous/welcome",
                                         tarea_aux="vision", api_request_id="s3"))
        r = panel.resumen(self.con, dir_peliculas=self.dir, ahora=AHORA)
        self.assertEqual(len(r["fugas"]), 1)
        f = r["fugas"][0]
        self.assertEqual((f["proyecto"], f["proveedor"], f["tarea"], f["llamadas"]),
                         ("secreto", "nous", "vision", 2))
        from weave import consulta
        texto = consulta.texto_fugas(registro.fugas_sensibles(self.con, "2026"))
        self.assertIn("FUGA", texto)
        self.assertIn("secreto: 2 llamada(s) a nous/welcome (vision)", texto)
        self.assertIsNone(consulta.texto_fugas([]))

    def test_sin_fugas_si_no_hay_sensibles(self):
        self.assertEqual(panel.resumen(self.con, dir_peliculas=self.dir, ahora=AHORA)["fugas"], [])

    def test_paquete_markdown(self):
        ruta = panel.escribir_paquete({
            "bugs": [{"donde": "panel", "gravedad": "alta", "que": "El botón no hace nada\nAl pulsar Enviar."},
                     {"donde": "otro", "gravedad": "baja", "que": "   "}],  # vacío: se ignora
            "valoraciones": {"almagre-claude": {"nota": "4", "comentario": "Buena cámara"},
                             "../malo": {"nota": "5"}},
            "preferida": "almagre-claude", "notas": "nada más"},
            self.dir / "bugs", datetime(2026, 11, 24, 15, 30))
        t = ruta.read_text(encoding="utf-8")
        self.assertEqual(ruta.name, "paquete-20261124-153000.md")
        self.assertIn("Bugs: 1.", t)
        self.assertIn("### 1. El botón no hace nada", t)
        self.assertIn("- Gravedad: alta", t)
        self.assertIn("Al pulsar Enviar.", t)
        self.assertIn("**almagre-claude**: 4/5. Buena cámara", t)
        self.assertNotIn("malo", t)
        self.assertIn("Preferida: almagre-claude", t)

    def test_paquete_sin_bugs(self):
        t = panel.escribir_paquete({}, self.dir / "bugs", AHORA).read_text(encoding="utf-8")
        self.assertIn("Sin bugs", t)

    def test_valoracion_vacia_no_se_escribe(self):
        t = panel.escribir_paquete({"valoraciones": {"almagre-claude": {"nota": "", "comentario": ""}}},
                                   self.dir / "bugs", AHORA).read_text(encoding="utf-8")
        self.assertNotIn("Valoración", t)
        t = panel.escribir_paquete({"valoraciones": {"almagre-claude": {"comentario": "lenta"}}},
                                   self.dir / "bugs2", AHORA).read_text(encoding="utf-8")
        self.assertIn("**almagre-claude**: sin nota. lenta", t)


class TestServidor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp())
        (cls.dir / "pelis" / "almagre-claude" / "dist").mkdir(parents=True)
        (cls.dir / "pelis" / "almagre-claude" / "dist" / "pelicula.html").write_text("<p>peli</p>", encoding="utf-8")
        (cls.dir / "secreto.txt").write_text("no", encoding="utf-8")
        con = registro.conectar(cls.dir / "weave.db")
        _poblar(con)
        con.close()

        class M(servidor.Manejador):
            ruta_db = cls.dir / "weave.db"
            dir_peliculas = cls.dir / "pelis"
            dir_bugs = cls.dir / "bugs"

        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), M)
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        shutil.rmtree(cls.dir, ignore_errors=True)

    def get(self, ruta):
        with urllib.request.urlopen(self.url + ruta, timeout=5) as r:
            return r.status, r.read().decode("utf-8")

    def test_pagina_y_api(self):
        st, html = self.get("/")
        self.assertEqual(st, 200)
        self.assertIn("Informe sombra", html)
        st, cuerpo = self.get("/api/resumen?excluir=weave-pruebas")
        datos = json.loads(cuerpo)
        self.assertEqual(datos["sombra"]["excluidos"], ["weave-pruebas"])

    def test_pelicula_y_rutas_prohibidas(self):
        self.assertEqual(self.get("/peli/almagre-claude")[1], "<p>peli</p>")
        for ruta in ("/peli/..%2Fsecreto.txt", "/peli/../secreto.txt", "/peli/no-existe", "/nada"):
            with self.subTest(ruta=ruta):
                with self.assertRaises(urllib.error.HTTPError) as e:
                    self.get(ruta)
                self.assertEqual(e.exception.code, 404)
                e.exception.close()

    def test_post_paquete(self):
        req = urllib.request.Request(self.url + "/api/paquete", method="POST",
                                     data=json.dumps({"bugs": [{"que": "x", "donde": "panel"}]}).encode(),
                                     headers={"Content-Type": "application/json", "X-Weave": "1"})
        with urllib.request.urlopen(req, timeout=5) as r:
            j = json.loads(r.read())
        self.assertTrue(j["ok"])
        self.assertEqual(len(list((self.dir / "bugs").glob("paquete-*.md"))), 1)
        malo = urllib.request.Request(self.url + "/api/paquete", method="POST", data=b"{no json",
                                      headers={"Content-Type": "application/json", "X-Weave": "1"})
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(malo, timeout=5)
        self.assertEqual(e.exception.code, 400)
        e.exception.close()


if __name__ == "__main__":
    unittest.main()
