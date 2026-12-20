"""Fase 4: presupuesto por tarea (tope en dólares y en vueltas)."""

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from weave import ajustes, ejecutor, presupuesto, registro, tareas
from tests.test_ramas import _repo

FALSO = [sys.executable, str(Path(__file__).with_name("hermes_falso.py"))]
SID = "local-falsa-presupuesto"


def _gasto(db, sesion, usd, n=1):
    con = tareas.conectar(db)
    registro.insertar(con, {"ts_utc": "2026-12-20T10:00:00Z", "proyecto": "p", "clase_tarea": "principal",
                            "proveedor": "deepseek", "modelo": "m", "sesion_id": sesion, "coste_usd": usd,
                            "api_request_id": f"{sesion}-{n}"})
    con.close()


class TestTopes(unittest.TestCase):
    def test_validacion(self):
        self.assertIsNone(presupuesto.tope_usd(None))
        self.assertIsNone(presupuesto.tope_usd(""))
        self.assertEqual(presupuesto.tope_usd("2.5"), 2.5)
        self.assertEqual(presupuesto.tope_vueltas("12"), 12)
        for malo in (0, -1, "mucho", 1e9):
            with self.assertRaises(ValueError):
                presupuesto.tope_usd(malo)
        for malo in (0, -3, "x", 2.5, 10**6):
            with self.assertRaises(ValueError):
                presupuesto.tope_vueltas(malo)

    def test_ajustes(self):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        db = d / "weave.db"
        self.assertEqual(ajustes.leer(db)["presupuesto"], {"usd": None, "vueltas": None})
        a = ajustes.guardar({"presupuesto": {"usd": 3}}, db)
        self.assertEqual(a["presupuesto"], {"usd": 3.0, "vueltas": None})
        a = ajustes.guardar({"presupuesto": {"vueltas": 8}}, db)        # por partes
        self.assertEqual(a["presupuesto"], {"usd": 3.0, "vueltas": 8})
        with self.assertRaises(ValueError):
            ajustes.guardar({"presupuesto": {"usd": -1}}, db)
        a = ajustes.guardar({"presupuesto": {"usd": None}}, db)
        self.assertEqual(a["presupuesto"], {"usd": None, "vueltas": 8})


class TestPresupuesto(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.repo = _repo(self.dir)
        self.db = self.dir / "weave.db"
        self.llamadas = self.dir / "llamadas.txt"
        entorno = mock.patch.dict(os.environ, {"HERMES_FALSO_LLAMADAS": str(self.llamadas), "HERMES_FALSO_SID": SID,
                                               "HERMES_FALSO_ESTADO": str(self.dir / "falso.json")})
        entorno.start()
        self.addCleanup(entorno.stop)
        self.ej = ejecutor.Ejecutor(self.db, hermes=FALSO)
        con = tareas.conectar(self.db)
        self.pid = tareas.alta_proyecto(con, self.repo, "python -c \"print('ok')\"")["id"]
        con.close()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def t(self, tid):
        con = tareas.conectar(self.db)
        try:
            return tareas.tarea(con, tid), tareas.eventos(con, tid)
        finally:
            con.close()

    def hechas(self):
        return len(self.llamadas.read_text(encoding="utf-8").splitlines()) if self.llamadas.exists() else 0

    def test_tope_de_vueltas_para_y_pregunta(self):
        tid = self.ej.nueva(self.pid, "escribe uno", presupuesto={"vueltas": 2}, esperar=True)
        self.ej.continuar(tid, "escribe dos", esperar=True)
        t, _ = self.t(tid)
        self.assertEqual((t["estado"], t["vueltas"], t["tope_vueltas"]), ("lista", 2, 2))
        with self.assertRaises(ValueError) as e:        # llegó al tope: no arranca otra vuelta
            self.ej.continuar(tid, "escribe tres", esperar=True)
        self.assertIn("Presupuesto agotado", str(e.exception))
        self.assertIn("/presupuesto vueltas", str(e.exception))
        self.assertEqual(self.hechas(), 2)
        con = tareas.conectar(self.db)                   # el usuario sube el tope y la tarea sigue
        self.assertIsNone(presupuesto.fijar(con, tid, vueltas=5)["agotado"])
        con.close()
        self.ej.continuar(tid, "escribe tres", esperar=True)
        self.assertEqual(self.hechas(), 3)

    def test_el_tope_corta_tambien_las_vueltas_automaticas(self):
        con = tareas.conectar(self.db)
        repo2 = _repo(Path(tempfile.mkdtemp(dir=self.dir)))
        pid = tareas.alta_proyecto(con, repo2)["id"]
        con.close()
        # tests en rojo: Weave pediría el arreglo en una segunda vuelta, pero el tope es una
        tid = self.ej.nueva(pid, "rompe tests por favor", presupuesto={"vueltas": 1}, esperar=True)
        t, ev = self.t(tid)
        self.assertEqual((self.hechas(), t["estado"], t["tests_ok"]), (1, "parada", 0))
        self.assertIn("Presupuesto agotado", t["error"])
        agotado = [e for e in ev if (e["datos"] or {}).get("presupuesto")]
        self.assertEqual(agotado[-1]["datos"]["presupuesto"]["agotado"], "vueltas")

    def test_tope_en_dolares_antes_de_la_vuelta(self):
        tid = self.ej.nueva(self.pid, "escribe uno", presupuesto={"usd": 1}, esperar=True)
        t, _ = self.t(tid)
        self.assertEqual((t["estado"], t["sesion_id"], t["tope_usd"]), ("lista", SID, 1.0))
        _gasto(self.db, SID, 0.4, 1)
        self.ej.continuar(tid, "escribe dos", esperar=True)      # 0.4 de 1: sigue
        _gasto(self.db, SID, 0.7, 2)
        with self.assertRaises(ValueError) as e:                  # 1.1 de 1: para y pregunta
            self.ej.continuar(tid, "escribe tres", esperar=True)
        self.assertIn("$1.1000 (estimación)", str(e.exception))
        self.assertIn("/presupuesto 5", str(e.exception))

    def test_tope_en_dolares_corta_la_vuelta_en_marcha(self):
        _gasto(self.db, SID, 5.0)   # lo que la sesión habrá gastado en cuanto exista
        with mock.patch.object(ejecutor, "INTERVALO_PRESUPUESTO", 0), mock.patch.object(ejecutor, "ESPERA_FIN", 0.5):
            tid = self.ej.nueva(self.pid, "duerme un rato", presupuesto={"usd": 1}, esperar=True)
        t, ev = self.t(tid)
        self.assertEqual(t["estado"], "parada")
        self.assertIn("Presupuesto agotado: la tarea lleva $5.0000", t["error"])
        self.assertFalse(any(e["texto"] == "Parada por el usuario." for e in ev))

    def test_los_topes_de_ajustes_valen_para_las_tareas_nuevas_y_no_para_el_chat(self):
        ajustes.guardar({"presupuesto": {"usd": 2, "vueltas": 9}}, self.db)
        tid = self.ej.nueva(self.pid, "escribe uno", esperar=True)
        t, _ = self.t(tid)
        self.assertEqual((t["tope_usd"], t["tope_vueltas"]), (2.0, 9))
        otra = self.ej.nueva(self.pid, "escribe dos", presupuesto={"usd": None}, esperar=True)   # esta, sin tope en dólares
        t, _ = self.t(otra)
        self.assertEqual((t["tope_usd"], t["tope_vueltas"]), (None, 9))
        chat = self.ej.nueva(self.pid, "hola", tipo="chat", esperar=True)
        t, _ = self.t(chat)
        self.assertEqual((t["tope_usd"], t["tope_vueltas"]), (None, None))

    def test_sin_topes_no_cambia_nada(self):
        tid = self.ej.nueva(self.pid, "escribe uno", esperar=True)
        t, ev = self.t(tid)
        con = tareas.conectar(self.db)
        e = presupuesto.estado(con, t)
        con.close()
        self.assertEqual((t["estado"], e["agotado"], e["usd"]), ("lista", None, None))


from tests import test_servidor  # noqa: E402


class TestAPIyCliente(unittest.TestCase):
    pedir, esperar = test_servidor.TestAPI.pedir, test_servidor.TestAPI.esperar

    def test_api(self):
        import threading
        from http.server import ThreadingHTTPServer
        from weave import servidor
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        repo, db = _repo(d), d / "weave.db"

        class M(servidor.Manejador):
            ruta_db = db
            ejecutor = ejecutor.Ejecutor(db, hermes=FALSO)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), M)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{srv.server_address[1]}"
        pedir = self.pedir
        st, p = pedir("POST", "/api/proyectos", {"ruta": str(repo), "comando_tests": "python -c \"print('ok')\""})
        st, e = pedir("POST", "/api/tareas", {"proyecto_id": p["id"], "texto": "escribe uno", "presupuesto": {"usd": -2}})
        self.assertEqual(st, 400, e)
        st, t = pedir("POST", "/api/tareas", {"proyecto_id": p["id"], "texto": "escribe uno", "presupuesto": {"vueltas": 1}})
        self.assertEqual(st, 200, t)
        self.esperar(t["id"])
        st, d1 = pedir("GET", f"/api/tareas/{t['id']}")
        self.assertEqual((d1["tope_vueltas"], d1["tope_usd"], d1["vueltas"]), (1, None, 1))
        st, e = pedir("POST", f"/api/tareas/{t['id']}/mensaje", {"texto": "escribe dos"})
        self.assertEqual(st, 400)
        self.assertIn("Presupuesto agotado", e["error"])
        st, e = pedir("POST", f"/api/tareas/{t['id']}/presupuesto", {})            # solo consultar
        self.assertEqual((st, e["agotado"]), (200, "vueltas"))
        st, e = pedir("POST", f"/api/tareas/{t['id']}/presupuesto", {"vueltas": "x"})
        self.assertEqual(st, 400)
        st, e = pedir("POST", f"/api/tareas/{t['id']}/presupuesto", {"vueltas": None, "usd": 4})
        self.assertEqual((e["agotado"], e["tope_vueltas"], e["tope_usd"], e["usd"]), (None, None, 4.0, 0))
        st, e = pedir("POST", f"/api/tareas/{t['id']}/mensaje", {"texto": "escribe dos"})
        self.assertEqual(st, 200, e)
        self.esperar(t["id"])

    @unittest.skipUnless(shutil.which("node"), "sin node")
    def test_el_comando_del_cliente(self):
        import json
        import subprocess
        html = (Path(ejecutor.__file__).parent / "vista" / "panel.html").read_text(encoding="utf-8")
        for trozo in ("'/presupuesto':v=>cmdPresupuesto(v)", 'id="aj-pu"', 'id="aj-pv"', "presupuesto:{usd:",
                      "`/api/tareas/${tt.id}/presupuesto`"):
            self.assertIn(trozo, html)
        bloque = html[html.index("/*presupuesto:ini*/"):html.index("/*presupuesto:fin*/")]
        casos = ["/presupuesto 2.5", "/presupuesto vueltas 30", "/presupuesto no", "/presupuesto 3 vueltas 20",
                 "/presupuesto $1,5", "/presupuesto vueltas no", "/tope usd 4", "/presupuesto", "/presupuesto muchos",
                 "/presupuesto vueltas 2.5", "/presupuesto -1"]
        codigo = ("const usd=x=>'$'+x;\n" + bloque + "\nconsole.log(JSON.stringify(" + json.dumps(casos)
                  + ".map(parsearPresupuesto).concat([textoPresupuesto({usd:1,tope_usd:2,vueltas:3,tope_vueltas:null,agotado:null})])))")
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "p.js").write_text(codigo, encoding="utf-8")
            r = subprocess.run([shutil.which("node"), str(Path(d) / "p.js")], capture_output=True, text=True,
                               encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [{"usd": 2.5}, {"vueltas": 30}, {"usd": None}, {"usd": 3, "vueltas": 20},
                                                {"usd": 1.5}, {"vueltas": None}, {"usd": 4}, None, None, None, None,
                                                "presupuesto: $1 est. de $2 · sin tope de vueltas"])


if __name__ == "__main__":
    unittest.main()
