"""Fase 6: progreso contado sobre tareas verificadas por tests, y tutorial del primer proyecto."""

import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from weave import chat, coste, consulta, ejecutor, precios, progreso, proyecto, registro, servidor, tareas, tutorial
from tests import test_servidor

FALSO = [sys.executable, str(Path(__file__).parent / "hermes_falso.py")]
ELECCION = {"proveedor": "deepseek", "modelo": "deepseek-v4-pro", "esfuerzo": "medium", "clase": "mecanica",
            "motivo": "prueba", "origen": "weave"}
HTML = Path(servidor.__file__).parent / "vista" / "panel.html"


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.db = self.dir / "weave.db"
        self.con = tareas.conectar(self.db)
        self.addCleanup(self.con.close)

    def alta(self, nombre, marca=None):
        d = self.dir / nombre
        d.mkdir()
        if marca:
            (d / marca).write_text("", encoding="utf-8")
        return tareas.alta_proyecto(self.con, d, "python -m unittest")["id"]

    def tarea(self, pid, estado, tests_ok=None, tipo=None, **mas):
        tid = tareas.crear(self.con, pid, "haz algo", ELECCION, tipo=tipo)
        tareas.actualizar(self.con, tid, estado=estado, tests_ok=tests_ok, **mas)
        return tid


class TestProgreso(Base):
    def test_solo_cuenta_lo_verificado_por_tests(self):
        a, b, c = self.alta("alfa"), self.alta("beta"), self.alta("charla", chat.MARCA)
        self.tarea(a, "fusionada", 1)
        self.tarea(a, "lista", 1)
        self.tarea(a, "lista", None)          # el agente dijo «listo», pero no hay tests: no cuenta
        self.tarea(a, "fusionada", 0)         # terminada con los tests en rojo: no cuenta
        self.tarea(a, "trabajando", 1)        # tests en verde de una vuelta anterior, pero sigue trabajando
        self.tarea(a, "parada")
        self.tarea(a, "descartada", 1)        # descartada: fuera de la cuenta
        self.tarea(a, "lista", 1, tipo="chat")   # un chat no es una tarea
        self.tarea(c, "lista", 1)
        d = progreso.de_proyectos(self.con, excluir=[c])
        alfa, beta = d["proyectos"]
        self.assertEqual((alfa["proyecto"], alfa["total"], alfa["verificadas"], alfa["sin_tests"], alfa["en_rojo"],
                          alfa["pendientes"], alfa["descartadas"], alfa["porcentaje"]), ("alfa", 6, 2, 1, 1, 2, 1, 33))
        self.assertEqual(alfa["texto"], "2 de 6 tareas verificadas por tests (33%) · 1 terminada(s) sin tests: no cuentan · "
                                         "1 terminada(s) con tests en rojo · 2 sin terminar")
        self.assertEqual((beta["proyecto"], beta["total"], beta["porcentaje"], beta["texto"]), ("beta", 0, None, "sin tareas todavía"))
        self.assertEqual((d["total"]["total"], d["total"]["verificadas"], d["total"]["porcentaje"]), (6, 2, 33))
        self.assertEqual(len(progreso.de_proyectos(self.con)["proyectos"]), 3)     # sin excluir, sale también el del chat

    def test_comando(self):
        a = self.alta("alfa")
        self.alta("charla", chat.MARCA)
        self.tarea(a, "lista", 1)
        dicho = []
        self.assertEqual(consulta.cmd_progreso(self.db, dicho.append), 0)
        texto = "\n".join(dicho)
        self.assertIn("alfa: 1 de 1 tareas verificadas por tests (100%)", texto)
        self.assertNotIn("charla", texto)
        self.assertIn("no lo que el agente dice", texto)


class TestTutorial(Base):
    def paso(self, **kw):
        d = tutorial.estado(self.con, ruta_db=self.db, **kw)
        return d, {p["id"]: p for p in d["pasos"]}

    def test_los_pasos_se_deducen_de_lo_que_hay(self):
        d, pasos = self.paso()
        self.assertEqual([p["id"] for p in d["pasos"]], ["proyecto", "encargo", "vuelta", "tests", "coste", "fusionar"])
        self.assertEqual((d["actual"], d["terminado"], d["proyecto"], d["tarea"], d["coste"]), ("proyecto", False, None, None, None))
        self.assertIn("no cuesta nada", pasos["proyecto"]["texto"])
        self.alta("charla", chat.MARCA)                       # la carpeta del chat no es «tu primer proyecto»
        self.assertEqual(self.paso()[0]["actual"], "proyecto")
        pid = self.alta("miapp")
        d, pasos = self.paso()
        self.assertEqual((d["actual"], d["proyecto"]["nombre"]), ("encargo", "miapp"))
        self.assertEqual(pasos["encargo"]["accion"], {"tipo": "encargo", "texto": tutorial.ENCARGO, "etiqueta": "usar el encargo sugerido"})
        tid = self.tarea(pid, "trabajando", sesion_id="s-tut")
        self.tarea(pid, "fusionada", 1)                        # una tarea posterior no cambia el tutorial: sigue la primera
        d, pasos = self.paso()
        self.assertEqual((d["actual"], d["tarea"]["id"]), ("vuelta", tid))
        tareas.actualizar(self.con, tid, estado="lista", vueltas=1, tests_ok=0)
        d, pasos = self.paso()
        self.assertEqual(d["actual"], "tests")
        self.assertIn("en rojo", pasos["tests"]["texto"])
        tareas.actualizar(self.con, tid, tests_ok=1)
        d, pasos = self.paso()
        self.assertEqual((d["actual"], d["coste"]["llamadas"]), ("coste", 0))     # trabajó y no hay gasto: se dice por qué
        self.assertIn("hermes gateway restart", pasos["coste"]["texto"])
        registro.insertar(self.con, {"ts_utc": "2026-12-20T10:00:00Z", "proyecto": "miapp", "clase_tarea": "mecanica",
                                     "proveedor": "deepseek", "modelo": "deepseek-v4-pro", "sesion_id": "s-tut",
                                     "coste_usd": 0.0123, "api_request_id": "tut-1"})
        d, pasos = self.paso()
        self.assertEqual(d["actual"], "fusionar")
        self.assertIn("1 llamada(s) al modelo y costó $0.0123 (estimación)", pasos["coste"]["texto"])
        self.assertTrue(d["coste"]["estimacion"])
        tareas.actualizar(self.con, tid, estado="fusionada")
        d, _ = self.paso()
        self.assertEqual((d["actual"], d["terminado"], [p["hecho"] for p in d["pasos"]]), (None, True, [True] * 6))

    def test_el_coste_se_ve_antes_de_gastar_y_sale_de_precios_yaml(self):
        datos = precios.leer()
        d, _ = self.paso()
        e = d["eleccion"]
        esperado = ejecutor.elegir_modelo(tutorial.ENCARGO, False)
        self.assertEqual((e["proveedor"], e["modelo"], e["esfuerzo"]), (esperado["proveedor"], esperado["modelo"], esperado["esfuerzo"]))
        _, m = coste.tarifa(datos, e["proveedor"], e["modelo"], tutorial.PREFIJO_TOKENS[1])
        self.assertEqual((d["precio"]["entrada"], d["precio"]["salida"], d["precio"]["cache_lect"]),
                         (m["entrada"], m["salida"], m["cache_lect"]))
        self.assertEqual(d["prefijo"]["tokens"], [11_600, 15_500])
        self.assertAlmostEqual(d["prefijo"]["bajo"], 11_600 * m["entrada"] / 1e6)
        self.assertAlmostEqual(d["prefijo"]["alto"], 15_500 * m["entrada"] / 1e6)
        self.assertLess(d["prefijo"]["en_cache"], d["prefijo"]["bajo"])
        self.assertIsNone(d["rango"])                          # sin historial no se estima: no se inventa un rango
        # un modelo fuera de precios.yaml: no se inventa su precio
        fijo = {"seleccion_automatica": False, "modelo_code": {"proveedor": "openrouter", "modelo": "casa/modelo-raro", "esfuerzo": "low"}}
        d, _ = self.paso(ajustes=fijo)
        self.assertEqual((d["eleccion"]["modelo"], d["precio"], d["prefijo"]), ("casa/modelo-raro", None, None))

    def test_un_primer_proyecto_sensible_solo_propone_anthropic(self):
        self.alta("privado", proyecto.MARCA_SENSIBLE)
        d, _ = self.paso()
        self.assertEqual((d["proyecto"]["sensible"], d["eleccion"]["proveedor"]), (True, "anthropic"))


class TestAPI(unittest.TestCase):
    pedir, esperar = test_servidor.TestAPI.pedir, test_servidor.TestAPI.esperar

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        db = self.dir / "weave.db"

        class M(servidor.Manejador):
            ruta_db = db
            dir_bugs = self.dir / "bugs"
            ejecutor = ejecutor.Ejecutor(db, hermes=FALSO)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), M)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{srv.server_address[1]}"

    def test_del_primer_proyecto_a_la_tarea_verificada(self):
        st, d = self.pedir("GET", "/api/tutorial")
        self.assertEqual((st, d["actual"], d["estimacion"]), (200, "proyecto", True))
        st, p = self.pedir("POST", "/api/proyectos", {"ruta": str(self.dir / "primero"), "crear": True,
                                                      "comando_tests": "python -c \"print('ok')\""})
        self.assertEqual(st, 200, p)
        st, d = self.pedir("GET", "/api/tutorial")
        self.assertEqual((d["actual"], d["proyecto"]["nombre"]), ("encargo", "primero"))
        st, g = self.pedir("GET", "/api/progreso")
        self.assertEqual((st, g["proyectos"][0]["texto"]), (200, "sin tareas todavía"))
        st, t = self.pedir("POST", "/api/tareas", {"proyecto_id": p["id"], "texto": "escribe uno"})
        self.assertEqual(st, 200, t)
        self.esperar(t["id"])
        st, d = self.pedir("GET", "/api/tutorial")
        hechos = {x["id"]: x["hecho"] for x in d["pasos"]}
        self.assertEqual((hechos["proyecto"], hechos["encargo"], hechos["vuelta"], hechos["tests"]), (True, True, True, True))
        self.assertEqual((d["actual"], d["tarea"]["id"]), ("coste", t["id"]))       # el Hermes falso no deja gasto en el registro
        st, g = self.pedir("GET", "/api/progreso")
        self.assertEqual((g["proyectos"][0]["verificadas"], g["proyectos"][0]["porcentaje"], g["total"]["total"]), (1, 100, 1))


class TestCliente(unittest.TestCase):
    def test_el_cliente_tiene_las_vistas(self):
        t = HTML.read_text(encoding="utf-8")
        for trozo in ("api('GET','/api/progreso')", "barraProgreso(prog[p.id])", "'/tutorial':()=>otraVista('tutorial')",
                      "v==='tutorial'?await vistaTutorial()", "else if(h==='#/tutorial')", "api('GET','/api/tutorial')",
                      'data-vista="tutorial"', "escribe /tutorial", "todos los importes son estimaciones"):
            with self.subTest(trozo=trozo):
                self.assertIn(trozo, t)

    @unittest.skipUnless(shutil.which("node"), "sin node")
    def test_barra_coste_y_pasos(self):
        t = HTML.read_text(encoding="utf-8")
        bloque = t[t.index("/*progreso:ini*/"):t.index("/*progreso:fin*/")]
        d = {"eleccion": {"modelo": "deepseek-v4-pro", "esfuerzo": "medium", "clase": "mecanica"}, "tarea": None,
             "precio": {"entrada": 0.66, "salida": 1.98, "cache_lect": 0.022},
             "prefijo": {"tokens": [11600, 15500], "bajo": 0.007656, "alto": 0.01023, "en_cache": 0.000341},
             "rango": None, "coste": None}
        codigo = ("const usd=n=>n==null?'—':'$'+(Math.abs(n)<1?n.toFixed(4):n.toFixed(2)),esc=x=>String(x).replace(/</g,'&lt;');\n"
                  + bloque + "\nconst d=" + json.dumps(d) + ";console.log(JSON.stringify(["
                  "barraProgreso({total:4,verificadas:1,porcentaje:25},8),barraProgreso({total:0},4),barraProgreso({total:2,verificadas:2,porcentaje:100},4),"
                  "costeTutorial(d),costeTutorial({...d,precio:null,prefijo:null,tarea:{id:1},coste:{coste_usd:0.0123,llamadas:2,sin_precio:1},"
                  "rango:{bajo:0.01,tipico:0.02,alto:0.05}}),"
                  "pasoTutorial({id:'encargo',titulo:'Pide <algo>',texto:'t',hecho:false,accion:{etiqueta:'usar'}},1,'encargo'),"
                  "pasoTutorial({id:'proyecto',titulo:'a',texto:'t',hecho:true,accion:{etiqueta:'ir'}},0,'encargo')]))")
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "c.js").write_text(codigo, encoding="utf-8")
            r = subprocess.run([shutil.which("node"), str(Path(tmp) / "c.js")], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        b1, b0, b2, antes, despues, actual, hecho = json.loads(r.stdout)
        self.assertEqual((b1, b0, b2), ("[██░░░░░░] 25%", "[░░░░] sin tareas", "[████] 100%"))
        self.assertIn("que elegiría weave para el encargo sugerido: deepseek-v4-pro · medium (clase mecanica)", antes[0])
        self.assertIn("$0.6600 entrada · $1.98 salida · $0.0220 lectura de caché", antes[1])
        self.assertIn("entre $0.0077 y $0.0102 a precio de entrada", antes[2])
        self.assertIn("todavía no hay historial", antes[3])
        self.assertIn("aún no has gastado nada", antes[4])
        self.assertIn("de tu tarea", despues[0])
        self.assertIn("no invento su precio", despues[1])
        self.assertIn("entre $0.0100 y $0.0500 (típico $0.0200)", despues[2])
        self.assertIn("lleva $0.0123 en 2 llamada(s) (1 sin precio conocido: cuentan cero)", despues[3])
        self.assertIn("[→] 2. Pide &lt;algo>", actual)
        self.assertIn('data-paso="encargo"', actual)
        self.assertIn("[✓] 1. a", hecho)
        self.assertNotIn("data-paso", hecho)                    # solo el paso que toca lleva botón


if __name__ == "__main__":
    unittest.main()
