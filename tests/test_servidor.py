"""API del cliente, de punta a punta, con un Hermes falso y un repo temporal."""

import json
import shutil
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from weave import ejecutor, servidor
from tests.test_ejecutor import FALSO
from tests.test_ramas import _repo


class TestAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp())
        cls.repo = _repo(cls.dir)
        db = cls.dir / "weave.db"

        class M(servidor.Manejador):
            ruta_db = db
            dir_bugs = cls.dir / "bugs"
            ejecutor = ejecutor.Ejecutor(db, hermes=FALSO)

        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), M)
        cls.puerto = cls.srv.server_address[1]
        cls.url = f"http://127.0.0.1:{cls.puerto}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        shutil.rmtree(cls.dir, ignore_errors=True)

    def pedir(self, metodo, ruta, cuerpo=None, cabeceras=None):
        h = {"Content-Type": "application/json", "X-Weave": "1"} if metodo == "POST" else {}
        h.update(cabeceras or {})
        req = urllib.request.Request(self.url + ruta, method=metodo, headers=h,
                                     data=json.dumps(cuerpo or {}).encode() if metodo == "POST" else None)
        try:
            with urllib.request.urlopen(req, timeout=120) as r:  # el alta encadena varias órdenes de git
                return r.status, json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            cuerpo = e.read()
            e.close()
            try:
                return e.code, json.loads(cuerpo)
            except json.JSONDecodeError:
                return e.code, cuerpo.decode("utf-8", "replace")

    def esperar(self, tid, estados=("lista", "error", "parada")):
        for _ in range(200):
            st, t = self.pedir("GET", f"/api/tareas/{tid}")
            if t["estado"] in estados and not t["trabajando"]:
                return t
            time.sleep(.1)
        self.fail(f"la tarea {tid} no terminó: {t}")

    def proyecto(self):
        st, p = self.pedir("POST", "/api/proyectos", {"ruta": str(self.repo), "comando_tests": "python -c \"print('ok')\""})
        self.assertEqual(st, 200, p)
        return p

    def test_seguridad(self):
        st, _ = self.pedir("POST", "/api/tareas", {"texto": "x"}, {"X-Weave": "0"})
        self.assertEqual(st, 403)
        st, _ = self.pedir("POST", "/api/tareas", {"texto": "x"}, {"Content-Type": "text/plain"})
        self.assertEqual(st, 403)
        st, _ = self.pedir("GET", "/api/tareas", cabeceras={"Host": "evil.example:80"})
        self.assertEqual(st, 403)
        st, _ = self.pedir("GET", "/api/tareas", cabeceras={"Host": f"localhost:{self.puerto}"})
        self.assertEqual(st, 200)

    def test_nadie_enmarca_el_cliente(self):
        with urllib.request.urlopen(self.url + "/", timeout=30) as r:
            self.assertEqual(r.headers["Content-Security-Policy"], "frame-ancestors 'self'")
            self.assertEqual(r.headers["X-Frame-Options"], "SAMEORIGIN")

    def test_proyectos_y_errores_de_alta(self):
        p = self.proyecto()
        self.assertEqual((p["nombre"], p["rama_actual"], p["sensible"]), ("mi-app", "main", False))
        st, e = self.pedir("POST", "/api/proyectos", {"ruta": str(self.dir / "no-existe")})
        self.assertEqual(st, 400)
        self.assertIn("no existe", e["error"])
        st, p2 = self.pedir("POST", f"/api/proyectos/{p['id']}/sensible", {"sensible": True})
        self.assertTrue(p2["sensible"])
        st, e = self.pedir("POST", "/api/enrutar", {"proyecto_id": p["id"], "texto": "Renombra la función"})
        self.assertEqual((e["clase"], e["proveedor"], e["sensible"]), ("mecanica", "anthropic", True))
        st, p2 = self.pedir("POST", f"/api/proyectos/{p['id']}/sensible", {"sensible": False})
        self.assertFalse(p2["sensible"])
        st, e = self.pedir("POST", "/api/enrutar", {"proyecto_id": p["id"], "texto": "Renombra la función"})
        self.assertEqual(e["modelo"], "deepseek-v4-pro")

    def test_tarea_de_punta_a_punta(self):
        p = self.proyecto()
        st, r = self.pedir("POST", "/api/tareas", {"proyecto_id": p["id"], "texto": "escribe notas"})
        self.assertEqual(st, 200, r)
        tid = r["id"]
        t = self.esperar(tid)
        self.assertEqual(t["estado"], "lista")
        st, ev = self.pedir("GET", f"/api/tareas/{tid}/eventos?desde=0")
        tipos = [e["tipo"] for e in ev]
        self.assertEqual(tipos[0], "usuario")
        self.assertIn("herramienta", tipos)
        st, ev2 = self.pedir("GET", f"/api/tareas/{tid}/eventos?desde={ev[-1]['id']}")
        self.assertEqual(ev2, [])
        st, d = self.pedir("GET", f"/api/tareas/{tid}/diff")
        self.assertIn("notas.txt", d["stat"])
        st, t = self.pedir("GET", f"/api/tareas/{tid}")
        self.assertEqual((t["diff_mas"], t["diff_menos"]), (1, 0))
        self.assertIn("tokens", t)
        st, a = self.pedir("GET", f"/api/tareas/{tid}/archivo?ruta=notas.txt")
        self.assertEqual((st, a["texto"].strip()), (200, "hecho por el agente"))  # \r\n en Windows
        st, e = self.pedir("GET", f"/api/tareas/{tid}/archivo?ruta=../../../secreto")
        self.assertEqual(st, 400)
        self.assertEqual(len(d["commits"]), 1)
        st, r = self.pedir("POST", f"/api/tareas/{tid}/tests")
        self.assertTrue(r["ok"])
        st, r = self.pedir("POST", f"/api/tareas/{tid}/mensaje", {"texto": "escribe mas"})
        self.assertEqual(st, 200)
        self.esperar(tid)
        st, r = self.pedir("POST", f"/api/tareas/{tid}/fusionar")
        self.assertEqual(st, 200, r)
        self.assertTrue((self.repo / "notas.txt").exists())
        self.assertTrue((self.repo / "mas.txt").exists())
        st, t = self.pedir("GET", f"/api/tareas/{tid}")
        self.assertEqual(t["estado"], "fusionada")
        st, r = self.pedir("POST", f"/api/tareas/{tid}/mensaje", {"texto": "otra"})
        self.assertEqual(st, 400)
        st, lista = self.pedir("GET", "/api/tareas")
        self.assertIn(tid, [x["id"] for x in lista])

    def test_descartar_y_validaciones(self):
        p = self.proyecto()
        st, e = self.pedir("POST", "/api/tareas", {"proyecto_id": p["id"], "texto": "   "})
        self.assertEqual(st, 400)
        st, r = self.pedir("POST", "/api/tareas", {"proyecto_id": p["id"], "texto": "escribe borrador"})
        tid = r["id"]
        t = self.esperar(tid)
        st, r = self.pedir("POST", f"/api/tareas/{tid}/descartar")
        self.assertEqual(st, 200)
        self.assertFalse(Path(t["worktree"]).exists())
        self.assertFalse((self.repo / "borrador.txt").exists())
        st, r = self.pedir("POST", f"/api/tareas/{tid}/fusionar")
        self.assertEqual(st, 400)
        st, m = self.pedir("GET", "/api/modelos")
        self.assertIn("deepseek-flash", [x["id"] for x in m["modelos"]])
        st, _ = self.pedir("GET", "/api/tareas/9999")
        self.assertEqual(st, 400)

    def test_merge_lleva_todo_y_pregunta_por_la_rama(self):
        p = self.proyecto()
        st, r = self.pedir("POST", "/api/tareas", {"proyecto_id": p["id"], "texto": "escribe fuente"})
        tid = r["id"]
        t = self.esperar(tid)
        w = Path(t["worktree"])
        # el usuario o el agente dejan un build ignorado DESPUÉS de la vuelta
        (w / ".gitignore").write_text("dist/\n", encoding="utf-8")
        (w / "dist").mkdir()
        (w / "dist" / "app.exe").write_bytes(b"MZ")
        st, d = self.pedir("GET", f"/api/tareas/{tid}/diff")
        self.assertEqual([x["ruta"] for x in d["ignorados"]], ["dist/app.exe"])
        st, r = self.pedir("POST", f"/api/tareas/{tid}/fusionar", {"borrar_rama": False})
        self.assertEqual((st, r["rama_borrada"], r["restos"]), (200, False, []), r)
        self.assertTrue((self.repo / "dist" / "app.exe").exists())  # llegó a main con el merge
        self.assertFalse(w.exists())  # la carpeta de trabajo se limpia siempre
        from weave import ramas
        self.assertIn(t["rama"], ramas.git("branch", cwd=self.repo).stdout)  # la rama se conservó
        ramas.git("branch", "-D", t["rama"], cwd=self.repo)
        st, d = self.pedir("GET", f"/api/tareas/{tid}/diff")  # cerrada: diff vacío, sin error
        self.assertEqual((st, d["ignorados"]), (200, []))
        st, r = self.pedir("POST", f"/api/proyectos/{p['id']}/limpiar")
        self.assertEqual(r["fallidas"], [])

    def test_alta_automatica_y_explorador(self):
        st, c = self.pedir("GET", "/api/carpetas?ruta=" + urllib.request.quote(str(self.dir)))
        self.assertEqual(st, 200)
        self.assertIn("mi-app", [x["nombre"] for x in c["carpetas"]])
        self.assertTrue(next(x for x in c["carpetas"] if x["nombre"] == "mi-app")["repo"])
        st, raiz = self.pedir("GET", "/api/carpetas")
        self.assertTrue(raiz["carpetas"])  # unidades o raíz
        st, n = self.pedir("POST", "/api/carpetas", {"ruta": str(self.dir), "nombre": "juego"})
        self.assertEqual(st, 200, n)
        st, e = self.pedir("POST", "/api/carpetas", {"ruta": str(self.dir), "nombre": "../fuera"})
        self.assertEqual(st, 400)
        (Path(n["ruta"]) / "test_juego.py").write_text("import unittest\n", encoding="utf-8")
        st, p = self.pedir("POST", "/api/proyectos", {"ruta": n["ruta"]})
        self.assertEqual(st, 200, p)
        self.assertEqual((p["nombre"], p["rama_actual"], p["comando_tests"]), ("juego", "main", "python -m unittest"))
        self.assertTrue(any("Commit inicial" in x for x in p["pasos"]))
        st, p2 = self.pedir("POST", "/api/proyectos", {"ruta": str(self.dir / "creada"), "crear": True})
        self.assertEqual((st, p2["nombre"]), (200, "creada"))
        st, r = self.pedir("POST", "/api/tareas", {"proyecto_id": p2["id"], "texto": "escribe hola"})
        t = self.esperar(r["id"])
        self.assertEqual(t["estado"], "lista")  # se puede trabajar enseguida, sin commits del usuario
        self.pedir("POST", f"/api/tareas/{r['id']}/descartar")

    def test_repetir_el_alta_no_pisa_el_comando_de_tests(self):
        d = self.dir / "repetido"
        d.mkdir()
        (d / "test_algo.py").write_text("import unittest\n", encoding="utf-8")
        st, p = self.pedir("POST", "/api/proyectos", {"ruta": str(d), "comando_tests": "python mis_tests.py"})
        self.assertEqual((st, p["comando_tests"]), (200, "python mis_tests.py"), p)
        st, p = self.pedir("POST", "/api/proyectos", {"ruta": str(d)})
        self.assertEqual((st, p["comando_tests"]), (200, "python mis_tests.py"), p)
        st, p = self.pedir("POST", "/api/proyectos", {"ruta": str(d), "comando_tests": "python otros.py"})
        self.assertEqual(p["comando_tests"], "python otros.py")   # si se escribe uno, ese

    def test_cuerpos_raros_se_rechazan_sin_fallo_interno(self):
        st, e = self.pedir("POST", "/api/tareas", ["no", "es", "un", "objeto"])
        self.assertEqual(st, 400, e)
        with socket.create_connection(("127.0.0.1", self.puerto), timeout=10) as s:   # antes se quedaba esperando
            s.sendall(b"POST /api/tareas HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nX-Weave: 1\r\n"
                      b"Content-Type: application/json\r\nContent-Length: -1\r\n\r\n" % self.puerto)
            self.assertIn(b" 400 ", s.recv(4096).split(b"\r\n")[0])

    def test_escalar_por_api(self):
        p = self.proyecto()
        st, r = self.pedir("POST", "/api/tareas", {"proyecto_id": p["id"], "texto": "Encuentra el bug y escribe arreglo"})
        tid = r["id"]
        self.esperar(tid)
        st, e = self.pedir("POST", f"/api/tareas/{tid}/escalar", {})
        self.assertEqual((st, e["a"], e["mensaje_enviado"]), (200, "deepseek-v4-pro · medium", False), e)
        st, e = self.pedir("POST", f"/api/tareas/{tid}/escalar", {"modelo": "opus", "esfuerzo": "high", "texto": "escribe fin"})
        self.assertEqual((st, e["a"], e["mensaje_enviado"]), (200, "claude-opus-5-5 · high", True))
        t = self.esperar(tid)
        self.assertEqual((t["modelo"], t["eleccion"]), ("claude-opus-5-5", "escalada"))
        st, e = self.pedir("POST", f"/api/tareas/{tid}/escalar", {"modelo": "nada"})
        self.assertEqual(st, 400)
        self.pedir("POST", f"/api/tareas/{tid}/descartar")

    def test_manual_y_sensible(self):
        p = self.proyecto()
        self.pedir("POST", f"/api/proyectos/{p['id']}/sensible", {"sensible": True})
        st, e = self.pedir("POST", "/api/tareas", {"proyecto_id": p["id"], "texto": "escribe x",
                                                   "manual": {"modelo": "deepseek-flash", "esfuerzo": "low"}})
        self.assertEqual(st, 400)
        self.assertIn("sensible", e["error"])
        self.pedir("POST", f"/api/proyectos/{p['id']}/sensible", {"sensible": False})

    def test_guardar_sin_modelo(self):
        # POST /api/tareas/<id>/guardar: lo que quedó en la carpeta va a la rama sin otra vuelta
        p = self.proyecto()
        _, r = self.pedir("POST", "/api/tareas", {"proyecto_id": p["id"], "texto": "escribe primero"})
        t = self.esperar(r["id"])
        (Path(t["worktree"]) / "suelto.txt").write_text("quedó sin guardar\n", encoding="utf-8")
        st, g = self.pedir("POST", f"/api/tareas/{t['id']}/guardar", {})
        self.assertEqual(st, 200, g)
        self.assertTrue(g["commit"])
        self.assertEqual(g["estado"], "lista")
        _, d = self.pedir("GET", f"/api/tareas/{t['id']}/diff")
        self.assertIn("suelto.txt", d["stat"])
        st, g = self.pedir("POST", "/api/tareas/99999/guardar", {})
        self.assertEqual(st, 400)


class TestUnSoloCliente(unittest.TestCase):
    """Con el arranque automático, abrir Weave a mano lanza un segundo servidor: no debe
    compartir el puerto ni marcar como paradas las tareas del primero."""

    def test_segundo_servidor_no_toca_nada(self):
        from weave import tareas
        d = Path(tempfile.mkdtemp())
        db = d / "weave.db"
        con = tareas.conectar(db)
        p = tareas.alta_proyecto(con, str(d))
        tid = tareas.crear(con, p["id"], "algo", {"proveedor": "anthropic", "modelo": "x", "esfuerzo": "low"})
        tareas.actualizar(con, tid, estado="trabajando")
        primero = servidor.Servidor(("127.0.0.1", 0), servidor.Manejador)
        antes = servidor.Manejador.ruta_db
        servidor.Manejador.ruta_db = db
        try:
            self.assertEqual(servidor.servir(primero.server_address[1]), 3)
            self.assertEqual(tareas.tarea(con, tid)["estado"], "trabajando")
        finally:
            servidor.Manejador.ruta_db = antes
            primero.server_close()
            con.close()
            shutil.rmtree(d, ignore_errors=True)

    def test_cliente_que_corta_no_deja_traza(self):
        import contextlib
        import io
        srv = servidor.Servidor(("127.0.0.1", 0), servidor.Manejador)
        try:
            for exc, traza in ((ConnectionAbortedError(), False), (ValueError("de verdad"), True)):
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    try:
                        raise exc
                    except Exception:
                        srv.handle_error(None, ("127.0.0.1", 1))
                self.assertEqual(bool(err.getvalue()), traza, type(exc).__name__)
        finally:
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
