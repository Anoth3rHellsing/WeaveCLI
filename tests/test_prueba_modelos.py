"""La prueba de los modelos gratuitos: un «hola» a cada uno, de uno en uno. Nada sale a internet."""
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from weave import directo, ejecutor, prueba_modelos, servidor

RAIZ = Path(__file__).resolve().parent.parent
MODELOS = [{"id": "casa/uno:free", "nombre": "Uno"}, {"id": "casa/dos:free", "nombre": "Dos"},
           {"id": "casa/tres:free", "nombre": "Tres"}]


class Falso:
    """Hace de `directo.llamar`: apunta cada llamada y cuántas hay a la vez."""

    def __init__(self, respuestas=None, puerta=None):
        self.respuestas = respuestas or {}
        self.llamadas, self.a_la_vez, self.maximo = [], 0, 0
        self.candado = threading.Lock()
        self.puerta = puerta

    def __call__(self, proveedor, modelo, mensajes, esfuerzo="none", **kw):
        with self.candado:
            self.llamadas.append((proveedor, modelo, mensajes, esfuerzo, kw))
            self.a_la_vez += 1
            self.maximo = max(self.maximo, self.a_la_vez)
        try:
            if self.puerta is not None:
                self.puerta.wait(10)
            r = self.respuestas.get(modelo, "¡Hola!")
            if isinstance(r, Exception):
                raise r
            return {"texto": r, "uso": {}, "fin": "stop", "modelo": modelo, "id": "x", "duracion": 0.25}
        finally:
            with self.candado:
                self.a_la_vez -= 1


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.db = self.dir / "weave.db"

    def prueba(self, falso, modelos=MODELOS, pausa=0, con_clave=True):
        return prueba_modelos.Prueba(self.db, llamar=falso, pausa=pausa, modelos=lambda: list(modelos),
                                     con_clave=lambda: con_clave)


class TestPrueba(Base):
    def test_manda_un_hola_a_cada_modelo_y_dice_cual_responde(self):
        falso = Falso({"casa/dos:free": directo.ErrorDirecto("OpenRouter contestó HTTP 429. Rate limit exceeded"),
                       "casa/tres:free": ""})
        p = self.prueba(falso)
        e = p.empezar()
        self.assertTrue(e["activa"])
        self.assertEqual(e["total"], 3)
        p.esperar(10)
        e = p.estado()
        self.assertFalse(e["activa"])
        self.assertFalse(e["parada"])
        self.assertEqual(e["hechos"], 3)
        self.assertEqual([(r["modelo"], r["estado"]) for r in e["resultados"]],
                         [("casa/uno:free", "ok"), ("casa/dos:free", "fallo"), ("casa/tres:free", "fallo")])
        self.assertIn("429", e["resultados"][1]["detalle"])
        self.assertEqual(e["resultados"][2]["detalle"], "contestó sin texto")
        self.assertEqual(e["resultados"][0]["segundos"], 0.2)   # round(0.25, 1)
        # a OpenRouter, un «hola» y nada más, sin esfuerzo y con una espera corta
        for proveedor, _, mensajes, esfuerzo, kw in falso.llamadas:
            self.assertEqual((proveedor, mensajes, esfuerzo), ("openrouter", [{"role": "user", "content": "hola"}], "none"))
            self.assertEqual(kw, {"espera": prueba_modelos.ESPERA_S})

    def test_nunca_dos_a_la_vez_y_espera_entre_uno_y_otro(self):
        falso = Falso()
        p = self.prueba(falso, pausa=0.15)
        p.empezar()
        p.esperar(10)
        self.assertEqual(falso.maximo, 1)
        self.assertEqual(len(falso.llamadas), 3)
        self.assertEqual(prueba_modelos.PAUSA_S, 30)   # lo que pidió el usuario: uno cada 30 segundos

    def test_la_pausa_se_respeta(self):
        esperas = []

        class Alto:
            def is_set(self):
                return False

            def wait(self, s):
                esperas.append(s)
                return False

        p = self.prueba(Falso(), pausa=30)
        p._e = {"activa": True, "empezo": "x", "acabo": None, "parada": False, "aviso": None, "ahora": None,
                "resultados": [{"modelo": m["id"], "nombre": m["nombre"], "estado": "pendiente", "detalle": "",
                                "segundos": None, "ts": None} for m in MODELOS]}
        p._correr(Alto())
        self.assertEqual(esperas, [30, 30])   # entre tres modelos, dos pausas: tras el último no se espera

    def test_no_se_puede_empezar_dos_veces(self):
        puerta = threading.Event()
        p = self.prueba(Falso(puerta=puerta))
        p.empezar()
        with self.assertRaisesRegex(prueba_modelos.ErrorPrueba, "en marcha"):
            p.empezar()
        puerta.set()
        p.esperar(10)

    def test_parar_deja_los_que_faltan_sin_probar(self):
        puerta = threading.Event()
        falso = Falso(puerta=puerta)
        p = self.prueba(falso, pausa=60)
        p.empezar()
        for _ in range(200):   # hasta que el primer «hola» esté en curso
            if falso.llamadas:
                break
            threading.Event().wait(0.02)
        p.parar()
        puerta.set()
        p.esperar(10)
        e = p.estado()
        self.assertFalse(e["activa"])
        self.assertTrue(e["parada"])
        self.assertEqual(len(falso.llamadas), 1)
        self.assertEqual([r["estado"] for r in e["resultados"]][1:], ["pendiente", "pendiente"])

    def test_sin_modelos_o_sin_clave_no_empieza(self):
        with self.assertRaisesRegex(prueba_modelos.ErrorPrueba, "catálogo"):
            self.prueba(Falso(), modelos=[]).empezar()
        falso = Falso()
        with self.assertRaisesRegex(prueba_modelos.ErrorPrueba, "OPENROUTER_API_KEY"):
            self.prueba(falso, con_clave=False).empezar()
        self.assertEqual(falso.llamadas, [])

    def test_clave_rechazada_corta_la_prueba(self):
        falso = Falso({"casa/uno:free": directo.ErrorDirecto("OpenRouter rechazó la clave OPENROUTER_API_KEY (HTTP 401).")})
        p = self.prueba(falso)
        p.empezar()
        p.esperar(10)
        e = p.estado()
        self.assertEqual(len(falso.llamadas), 1)
        self.assertIn("rechazó la clave", e["aviso"])

    def test_un_fallo_raro_no_corta_los_demas(self):
        falso = Falso({"casa/uno:free": RuntimeError("secreto-en-la-traza")})
        p = self.prueba(falso)
        p.empezar()
        p.esperar(10)
        e = p.estado()
        self.assertEqual([r["estado"] for r in e["resultados"]], ["fallo", "ok", "ok"])
        self.assertEqual(e["resultados"][0]["detalle"], "error inesperado (RuntimeError)")   # sin el texto del error

    def test_el_resultado_se_recuerda_tras_reiniciar(self):
        p = self.prueba(Falso())
        p.empezar()
        p.esperar(10)
        self.assertTrue((self.dir / prueba_modelos.ARCHIVO).is_file())
        otra = self.prueba(Falso())
        e = otra.estado()
        self.assertFalse(e["activa"])
        self.assertEqual(e["hechos"], 3)
        # una prueba que quedó a medias al cerrar Weave no sale como «en marcha»
        guardado = json.loads((self.dir / prueba_modelos.ARCHIVO).read_text(encoding="utf-8"))
        guardado["activa"], guardado["ahora"] = True, "casa/uno:free"
        (self.dir / prueba_modelos.ARCHIVO).write_text(json.dumps(guardado), encoding="utf-8")
        e = self.prueba(Falso()).estado()
        self.assertFalse(e["activa"])
        self.assertIsNone(e["ahora"])

    def test_sin_prueba_el_estado_esta_vacio(self):
        e = self.prueba(Falso()).estado()
        self.assertEqual((e["activa"], e["total"], e["resultados"], e["pausa"]), (False, 0, [], 0))


class TestDirecto(unittest.TestCase):
    def test_llamar_admite_una_espera_propia(self):
        import inspect
        self.assertIsNone(inspect.signature(directo.llamar).parameters["espera"].default)
        self.assertIn("timeout=espera or ESPERA_S", inspect.getsource(directo.llamar))


class TestAPI(Base):
    def setUp(self):
        super().setUp()
        db = self.db
        self.falso = Falso()
        prueba = self.prueba(self.falso)

        class Man(servidor.Manejador):
            ruta_db = db
            ejecutor = ejecutor.Ejecutor(db, hermes=str(self.dir / "no-hay-hermes"))
            pruebas = prueba

        self.p = prueba
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Man)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def pedir(self, metodo, ruta, cuerpo=None):
        h = {"Content-Type": "application/json", "X-Weave": "1"} if metodo == "POST" else {}
        req = urllib.request.Request(self.url + ruta, method=metodo, headers=h,
                                     data=json.dumps(cuerpo or {}).encode() if metodo == "POST" else None)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            b = e.read()
            e.close()
            return e.code, json.loads(b)

    def test_empezar_mirar_y_parar(self):
        st, e = self.pedir("GET", "/api/modelos/prueba")
        self.assertEqual((st, e["activa"], e["total"]), (200, False, 0))
        st, e = self.pedir("POST", "/api/modelos/prueba")
        self.assertEqual((st, e["total"]), (200, 3))
        self.p.esperar(10)
        st, e = self.pedir("GET", "/api/modelos/prueba")
        self.assertEqual((st, e["activa"], e["hechos"]), (200, False, 3))
        self.assertEqual([r["estado"] for r in e["resultados"]], ["ok", "ok", "ok"])
        st, e = self.pedir("POST", "/api/modelos/prueba/parar")
        self.assertEqual(st, 200)
        # la lista de modelos de siempre sigue en su ruta
        st, m = self.pedir("GET", "/api/modelos")
        self.assertEqual(st, 200)
        self.assertIn("modelos", m)

    def test_lo_que_no_se_puede_se_dice_como_400(self):
        self.p._con_clave = lambda: False
        st, e = self.pedir("POST", "/api/modelos/prueba")
        self.assertEqual(st, 400)
        self.assertIn("OPENROUTER_API_KEY", e["error"])
        self.assertEqual(self.falso.llamadas, [])


class TestPanel(unittest.TestCase):
    def setUp(self):
        self.html = (RAIZ / "weave" / "vista" / "panel.html").read_text(encoding="utf-8")
        self.js = self.html.split("/*prueba:ini", 1)[1].split("/*prueba:fin*/", 1)[0]

    def test_el_boton_esta_en_los_gratuitos_de_ajustes(self):
        seccion = self.html.split("gratuitos de openrouter hoy", 1)[1].split("buscar en el catálogo", 1)[0]
        self.assertIn('id="aj-pr"', seccion)
        self.assertIn("data-pr=", seccion)
        self.assertIn('id="aj-pt"', self.js)
        self.assertIn('id="aj-pp"', self.js)
        self.assertIn("'/api/modelos/prueba'", self.js)
        self.assertIn("'/api/modelos/prueba/parar'", self.js)

    def test_avisa_de_lo_que_tarda_y_ensena_el_avance(self):
        self.assertIn("puede tardar unos ${minPrueba(n,pausa)} min", self.js)
        self.assertIn("de uno en uno", self.js)
        self.assertIn("${p.hechos} de ${p.total}", self.js)
        self.assertIn("✓ responde", self.js)

    def test_el_cliente_mira_sin_prisa(self):
        self.assertNotIn("setInterval", self.js)
        self.assertIn("ahorro()?12000:5000", self.js)
        self.assertIn("if(!AJ.pr?.activa)return", self.js)   # sin prueba en marcha no pregunta nada


if __name__ == "__main__":
    unittest.main()
