"""Fase 4: el tablero es el kanban de Hermes (puente sobre `hermes kanban`, con un Hermes falso)."""

import json
import shutil
import subprocess
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

from weave import ejecutor, kanban, servidor
from tests import test_servidor

TARJETAS = [{"id": "t_abc", "title": "Revisar el informe", "status": "ready", "assignee": "ops", "priority": 2},
            {"id": "t_def", "title": "Arreglar el login", "status": "running", "assignee": None},
            {"id": "t_ghi", "title": "Cosa rara", "status": "en-el-limbo"}]


def falso(salida=None, codigo=0, llamadas=None):
    def correr(cmd, **_):
        if llamadas is not None:
            llamadas.append(cmd)
        return SimpleNamespace(returncode=codigo, stdout=json.dumps(TARJETAS) if salida is None else salida, stderr="")
    return correr


class TestKanban(unittest.TestCase):
    def test_listar_y_tablero(self):
        llamadas = []
        t = kanban.listar("hermes", falso(llamadas=llamadas))
        self.assertEqual(llamadas, [["hermes", "kanban", "list", "--json"]])
        self.assertEqual([(x["id"], x["estado"], x["asignado"]) for x in t],
                         [("t_abc", "ready", "ops"), ("t_def", "running", None), ("t_ghi", "otros", None)])
        col = kanban.tablero(t)
        self.assertEqual(list(col)[:8], kanban.ESTADOS)                   # todas las columnas, en el orden de Hermes
        self.assertEqual(([x["id"] for x in col["ready"]], col["done"], len(col["otros"])), (["t_abc"], [], 1))

    def test_json_envuelto_o_con_avisos_delante(self):
        self.assertEqual(len(kanban.listar("h", falso(json.dumps({"tasks": TARJETAS})))), 3)
        self.assertEqual(len(kanban.listar("h", falso("aviso: algo\n" + json.dumps(TARJETAS)))), 3)

    def test_fallos_que_se_dicen(self):
        with self.assertRaises(kanban.ErrorKanban) as e:
            kanban.listar("h", falso("no hay tablero"))
        self.assertIn("no devolvió JSON", str(e.exception))
        with self.assertRaises(kanban.ErrorKanban):
            kanban.listar("h", falso(codigo=2))
        with self.assertRaises(kanban.ErrorKanban):
            kanban.listar("h", falso(json.dumps({"otra": "cosa"})))

        def no_esta(cmd, **_):
            raise FileNotFoundError(cmd[0])

        def lento(cmd, **_):
            raise subprocess.TimeoutExpired(cmd, 60)
        for correr in (no_esta, lento):
            with self.assertRaises(kanban.ErrorKanban):
                kanban.listar("h", correr)

    def test_crear_valida_lo_que_va_a_la_linea_de_comandos(self):
        self.assertEqual(kanban.comando_crear("  Revisar   el informe ", "-- con detalle", "ops", ["py", "h"]),
                         ["py", "h", "kanban", "create", "Revisar el informe", "--body=-- con detalle", "--assignee", "ops",
                          "--json"])
        self.assertEqual(kanban.comando_crear("Solo título"), ["hermes", "kanban", "create", "Solo título", "--json"])
        for malo in ({"titulo": ""}, {"titulo": "--yolo"}, {"titulo": "x" * 300}, {"titulo": "ok", "asignado": "--board x"},
                     {"titulo": "ok", "cuerpo": "x" * 30_000}):
            with self.subTest(malo=malo), self.assertRaises(kanban.ErrorKanban):
                kanban.comando_crear(**malo)
        self.assertEqual(kanban.crear("Hola", hermes="h", correr=falso(json.dumps({"id": "t_new"}))), {"id": "t_new"})
        self.assertEqual(kanban.crear("Hola", hermes="h", correr=falso("creada t_new")), {"salida": "creada t_new"})


class TestAPIKanban(unittest.TestCase):
    pedir = test_servidor.TestAPI.pedir

    def servidor_con(self, correr):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)

        class M(servidor.Manejador):
            ruta_db = d / "weave.db"
            ejecutor = ejecutor.Ejecutor(d / "weave.db", hermes="hermes-falso")
            kanban_correr = staticmethod(correr)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), M)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{srv.server_address[1]}"

    def test_tablero_y_crear(self):
        llamadas = []
        self.servidor_con(falso(llamadas=llamadas))
        st, d = self.pedir("GET", "/api/kanban")
        self.assertEqual((st, d["disponible"], d["total"], d["estados"]), (200, True, 3, kanban.ESTADOS))
        self.assertEqual(d["columnas"]["running"][0]["titulo"], "Arreglar el login")
        st, r = self.pedir("POST", "/api/kanban", {"titulo": "Nueva", "cuerpo": "hazlo"})
        self.assertEqual(st, 200, r)
        self.assertEqual(llamadas[-1], ["hermes-falso", "kanban", "create", "Nueva", "--body=hazlo", "--json"])
        st, e = self.pedir("POST", "/api/kanban", {"titulo": "--yolo"})
        self.assertEqual(st, 400, e)
        st, e = self.pedir("POST", "/api/kanban", {"titulo": "sin cabecera"}, {"X-Weave": "0"})
        self.assertEqual(st, 403)

    def test_sin_hermes_se_dice_y_no_es_un_error(self):
        def no_esta(cmd, **_):
            raise FileNotFoundError(cmd[0])
        self.servidor_con(no_esta)
        st, d = self.pedir("GET", "/api/kanban")
        self.assertEqual((st, d["disponible"]), (200, False))
        self.assertIn("No encuentro Hermes", d["error"])


class TestClienteTablero(unittest.TestCase):
    HTML = Path(servidor.__file__).parent / "vista" / "panel.html"

    def test_el_cliente_tiene_la_vista(self):
        t = self.HTML.read_text(encoding="utf-8")
        for trozo in ("'/tablero':()=>otraVista('tablero')", "v==='tablero'?await vistaTablero()", "else if(h==='#/tablero')",
                      "api('GET','/api/kanban')", "api('POST','/api/kanban',{titulo})", "no uno propio de weave"):
            with self.subTest(trozo=trozo):
                self.assertIn(trozo, t)

    @unittest.skipUnless(shutil.which("node"), "sin node")
    def test_columnas_y_tarjetas_escapadas(self):
        t = self.HTML.read_text(encoding="utf-8")
        bloque = t[t.index("/*tablero:ini*/"):t.index("/*tablero:fin*/")]
        datos = {"estados": kanban.ESTADOS, "columnas": kanban.tablero(kanban.listar("h", falso()))}
        codigo = ("const esc=x=>String(x).replace(/</g,'&lt;');\n" + bloque + "\nconst d=" + json.dumps(datos) +
                  ";console.log(JSON.stringify([columnasTablero(d).map(c=>[c.clave,c.nombre,c.tarjetas.length]),"
                  "tarjetaTablero({id:'t1',titulo:'<b>hola',asignado:'ops',prioridad:2})]))")
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "c.js").write_text(codigo, encoding="utf-8")
            r = subprocess.run([shutil.which("node"), str(Path(d) / "c.js")], capture_output=True, text=True,
                               encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        columnas, tarjeta = json.loads(r.stdout)
        # las columnas de trabajo salen siempre; triage, revisión y archivadas, solo si tienen algo; lo raro, al final
        self.assertEqual(columnas, [["todo", "por hacer", 0], ["ready", "listas", 1], ["running", "en marcha", 1],
                                    ["blocked", "bloqueadas", 0], ["done", "hechas", 0], ["otros", "otros", 1]])
        self.assertIn("&lt;b>hola", tarjeta)
        self.assertIn("t1 · ops · prioridad 2", tarjeta)


if __name__ == "__main__":
    unittest.main()
