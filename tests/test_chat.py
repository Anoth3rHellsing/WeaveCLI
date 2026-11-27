"""Chat de solo texto y secciones del cliente (chat, code, upgrades)."""

import json
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from weave import barrera, chat, ejecutor, enrutado, proyecto, servidor, tareas
from tests.test_ejecutor import FALSO
from tests.test_ramas import _repo


class TestChatUnidad(unittest.TestCase):
    def test_eleccion_barata_y_sensible(self):
        e = chat.eleccion(False)
        self.assertEqual((e["modelo"], e["proveedor"], e["esfuerzo"], e["origen"]),
                         ("deepseek-flash", "deepseek", "none", "weave"))
        e = chat.eleccion(True)
        self.assertEqual((e["modelo"], e["proveedor"]), ("claude-haiku-5-5", "anthropic"))

    def test_eleccion_manual_respeta_lo_sensible(self):
        with self.assertRaises(ValueError):
            chat.eleccion(True, manual={"modelo": "deepseek-flash"})
        e = chat.eleccion(False, manual={"modelo": "claude-haiku-5-5", "esfuerzo": "low"})
        self.assertEqual((e["proveedor"], e["origen"], e["esfuerzo"]), ("anthropic", "manual", "low"))

    def test_la_nota_no_cambia_la_clase(self):
        e = enrutado.leer()
        self.assertEqual(enrutado.clasificar(e, chat.NOTA), ("principal", "por defecto"))

    def test_carpeta_marcada_y_barrera(self):
        with tempfile.TemporaryDirectory() as d:
            c = chat.preparar(Path(d) / "weave.db")
            self.assertEqual(c.name, chat.NOMBRE_CARPETA)
            self.assertTrue(chat.es_carpeta_de_chat(c))
            self.assertFalse(chat.es_carpeta_de_chat(d))
            self.assertFalse(chat.es_carpeta_de_chat(None))
            for herramienta in ("terminal", "read_file", "write_file", "web_search"):
                with self.subTest(herramienta=herramienta):
                    r = barrera.revisar(herramienta, {"command": "ls"}, str(c))
                    self.assertEqual(r["action"], "block")
                    self.assertIn("solo texto", r["message"])
            self.assertIsNone(barrera.revisar("read_file", {}, d))  # fuera del chat, sin cambios

    def test_la_sesion_del_chat_gana_al_repo_que_lo_contiene(self):
        # data/ está dentro del repo de Weave: state.db dice git_repo_root = el repo, cwd = el chat
        with tempfile.TemporaryDirectory() as d:
            c = chat.preparar(Path(d) / "weave.db")
            st = Path(d) / "state.db"
            con = sqlite3.connect(st)
            con.execute("CREATE TABLE sessions (id TEXT, git_repo_root TEXT, cwd TEXT)")
            con.execute("INSERT INTO sessions VALUES ('s1', ?, ?)", (d, str(c)))
            con.execute("INSERT INTO sessions VALUES ('s2', ?, ?)", (d, d))
            con.commit()
            con.close()
            self.assertEqual(proyecto.carpeta_de_sesion("s1", st), str(c))
            self.assertEqual(proyecto.carpeta_de_sesion("s2", st), d)

    def test_relevo_lleva_la_conversacion_sin_repetir_el_ultimo_mensaje(self):
        evs = [{"tipo": "usuario", "texto": "hola"}, {"tipo": "fin", "texto": "buenas"},
               {"tipo": "sistema", "texto": "Escalada: x"}, {"tipo": "usuario", "texto": "sigue"}]
        t = chat.texto_relevo(evs, "sigue")
        self.assertIn("[usuario]\nhola", t)
        self.assertIn("[respuesta anterior]\nbuenas", t)
        self.assertEqual(t.count("[usuario]\nsigue"), 0)
        self.assertEqual(t.count("sigue"), 1 + t.count("sigues"))
        self.assertTrue(t.endswith("Mensaje nuevo del usuario:\nsigue"))


class TestSecciones(unittest.TestCase):
    def setUp(self):
        self.con = tareas.conectar(":memory:")
        self.a = tareas.alta_proyecto(self.con, tempfile.gettempdir())["id"]
        self.e = {"proveedor": "deepseek", "modelo": "deepseek-flash", "esfuerzo": "none"}

    def test_lista_por_seccion(self):
        code = tareas.crear(self.con, self.a, "a", self.e)
        chat_id = tareas.crear(self.con, self.a, "b", self.e, tipo="chat")
        self.assertEqual([t["id"] for t in tareas.lista(self.con, seccion="chat")], [chat_id])
        self.assertEqual([t["id"] for t in tareas.lista(self.con, seccion="code")], [code])
        self.assertEqual(tareas.lista(self.con, seccion="upgrades"), [])
        self.assertEqual([t["id"] for t in tareas.lista(self.con, seccion="upgrades", ids_upgrades=[self.a])], [code])
        self.assertEqual(tareas.lista(self.con, seccion="code", ids_upgrades=[self.a]), [])
        self.assertEqual(len(tareas.lista(self.con)), 2)
        with self.assertRaises(ValueError):
            tareas.lista(self.con, seccion="otra")

    def test_seccion_de(self):
        t = tareas.tarea(self.con, tareas.crear(self.con, self.a, "a", self.e))
        self.assertEqual(tareas.seccion_de(t), "code")
        self.assertEqual(tareas.seccion_de(t, [self.a]), "upgrades")
        c = tareas.tarea(self.con, tareas.crear(self.con, self.a, "b", self.e, tipo="chat"))
        self.assertEqual(tareas.seccion_de(c, [self.a]), "chat")


class TestChatAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp())
        cls.repo = _repo(cls.dir)
        db = cls.dir / "data" / "weave.db"
        db.parent.mkdir()

        class M(servidor.Manejador):
            ruta_db = db
            dir_bugs = cls.dir / "bugs"
            ejecutor = ejecutor.Ejecutor(db, hermes=FALSO)
            raiz_weave = cls.repo  # el «núcleo» de la prueba: un repo temporal, no el de verdad

        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), M)
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        shutil.rmtree(cls.dir, ignore_errors=True)

    def pedir(self, metodo, ruta, cuerpo=None):
        # plazo holgado: el alta de un proyecto encadena varias órdenes de git, y con la máquina
        # cargada (Weave corre estos tests mientras otras ramas trabajan) pasan de 20 s
        h = {"Content-Type": "application/json", "X-Weave": "1"} if metodo == "POST" else {}
        req = urllib.request.Request(self.url + ruta, method=metodo, headers=h,
                                     data=json.dumps(cuerpo or {}).encode() if metodo == "POST" else None)
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.status, json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            cuerpo = e.read()
            e.close()
            return e.code, json.loads(cuerpo)

    def esperar(self, tid, limite=120):
        fin = time.monotonic() + limite
        while True:
            st, t = self.pedir("GET", f"/api/tareas/{tid}")
            if t["estado"] in ("lista", "error", "parada") and not t["trabajando"]:
                return t
            if time.monotonic() > fin:
                self.fail(f"la tarea {tid} no terminó: {t}")
            time.sleep(.1)

    def nuevo_chat(self, texto="hola", **extra):
        st, r = self.pedir("POST", "/api/tareas", dict({"tipo": "chat", "texto": texto}, **extra))
        self.assertEqual(st, 200, r)
        return r["id"]

    def test_chat_sin_rama_ni_tests_y_con_modelo_barato(self):
        tid = self.nuevo_chat("escribe notas")
        t = self.esperar(tid)
        self.assertEqual((t["estado"], t["tipo"], t["seccion"]), ("lista", "chat", "chat"))
        self.assertEqual((t["modelo"], t["esfuerzo"]), ("deepseek-flash", "none"))
        self.assertIsNone(t["worktree"])
        self.assertIsNone(t["rama"])
        self.assertIsNone(t["tests_ok"])
        st, ev = self.pedir("GET", f"/api/tareas/{tid}/eventos?desde=0")
        tipos = [e["tipo"] for e in ev]
        self.assertNotIn("tests", tipos)
        self.assertNotIn("error", tipos)
        self.assertFalse(any("Rama " in (e["texto"] or "") for e in ev))
        # corre en la carpeta del chat (donde el plugin bloquea las herramientas), no en un repo
        self.assertTrue((self.dir / "data" / chat.NOMBRE_CARPETA / "notas.txt").exists())
        self.assertFalse((self.repo / "notas.txt").exists())

    def test_chat_sigue_la_conversacion_y_escala(self):
        tid = self.nuevo_chat("primera")
        self.esperar(tid)
        st, _ = self.pedir("POST", f"/api/tareas/{tid}/mensaje", {"texto": "segunda"})
        self.assertEqual(st, 200)
        self.assertEqual(self.esperar(tid)["estado"], "lista")
        st, r = self.pedir("POST", f"/api/tareas/{tid}/escalar", {"modelo": "haiku", "texto": "tercera"})
        self.assertEqual(st, 200, r)
        t = self.esperar(tid)
        self.assertEqual((t["estado"], t["modelo"], t["vueltas"]), ("lista", "claude-haiku-5-5", 3))
        self.assertIsNone(t["worktree"])
        st, ev = self.pedir("GET", f"/api/tareas/{tid}/eventos?desde=0")
        aviso = [e["texto"] for e in ev if (e["texto"] or "").startswith("Escalada:")]
        self.assertEqual(len(aviso), 1)
        self.assertNotIn("rama", aviso[0])  # un chat no tiene rama
        # sin herramientas ni reglas al crear cada sesión (también la de la escalada); al retomar, nada
        lineas = (self.dir / "data" / chat.NOMBRE_CARPETA / "banderas.txt").read_text(encoding="utf-8").split()
        llamadas = [lineas[i:i + 3] for i in range(0, len(lineas), 3)]
        self.assertIn(["nueva", "todo", "True"], llamadas)
        self.assertIn(["resume", "None", "False"], llamadas)
        for ll in llamadas:
            self.assertIn(ll, (["nueva", "todo", "True"], ["resume", "None", "False"]))

    def test_chat_con_proyecto_sensible_va_a_claude(self):
        st, p = self.pedir("POST", "/api/proyectos", {"ruta": str(self.repo)})
        self.assertEqual(st, 200, p)
        self.pedir("POST", f"/api/proyectos/{p['id']}/sensible", {"sensible": True})
        try:
            tid = self.nuevo_chat("hola", proyecto_id=p["id"])
            t = self.esperar(tid)
            self.assertEqual((t["modelo"], t["proveedor"], t["proyecto_id"]), ("claude-haiku-5-5", "anthropic", p["id"]))
            self.assertIsNone(t["worktree"])
            st, e = self.pedir("POST", "/api/tareas", {"tipo": "chat", "texto": "x", "proyecto_id": p["id"],
                                                         "manual": {"modelo": "deepseek-flash"}})
            self.assertEqual(st, 400)
            self.assertIn("sensible", e["error"])
        finally:
            self.pedir("POST", f"/api/proyectos/{p['id']}/sensible", {"sensible": False})

    def test_el_proyecto_del_chat_no_sale_entre_los_del_usuario(self):
        self.esperar(self.nuevo_chat("hola"))  # sin dejar vueltas sueltas para el test siguiente
        st, ps = self.pedir("GET", "/api/proyectos")
        self.assertNotIn(chat.NOMBRE_CARPETA, [p["nombre"] for p in ps])
        st, o = self.pedir("GET", "/api/visor/origenes")
        self.assertNotIn(chat.NOMBRE_CARPETA, [p["nombre"] for p in o["proyectos"]])

    def test_las_listas_van_separadas_por_seccion(self):
        st, nuc = self.pedir("POST", "/api/weave/nucleo")
        self.assertEqual(st, 200, nuc)
        st, p = self.pedir("POST", "/api/proyectos", {"ruta": str(self.dir / "otro-proyecto"), "crear": True})
        self.assertEqual(st, 200, p)
        c = self.nuevo_chat("charla")
        st, a = self.pedir("POST", "/api/tareas", {"proyecto_id": p["id"], "texto": "escribe codigo"})
        st, u = self.pedir("POST", "/api/tareas", {"proyecto_id": nuc["id"], "texto": "escribe mejora"})
        for tid in (c, a["id"], u["id"]):
            self.esperar(tid)
        ids = lambda s: {t["id"] for t in self.pedir("GET", f"/api/tareas?seccion={s}")[1]}
        self.assertIn(c, ids("chat"))
        self.assertNotIn(a["id"], ids("chat") | ids("upgrades"))
        self.assertNotIn(u["id"], ids("chat") | ids("code"))
        self.assertIn(a["id"], ids("code"))
        self.assertIn(u["id"], ids("upgrades"))
        self.assertNotIn(c, ids("code") | ids("upgrades"))
        todas = {t["id"]: t["seccion"] for t in self.pedir("GET", "/api/tareas")[1]}
        self.assertEqual((todas[c], todas[a["id"]], todas[u["id"]]), ("chat", "code", "upgrades"))
        st, e = self.pedir("GET", "/api/tareas?seccion=otra")
        self.assertEqual(st, 400)


class TestCarpetaDelChat(unittest.TestCase):
    def test_es_un_repo_propio_para_que_hermes_no_toque_el_de_weave(self):
        import subprocess
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        subprocess.run(["git", "init", "-q", str(d)], check=True)          # como data/, que vive dentro del repo de Weave
        (d / "data").mkdir()
        c = chat.preparar(d / "data" / "weave.db")
        self.assertTrue((c / ".git").exists())
        raiz = subprocess.run(["git", "-C", str(c), "rev-parse", "--show-toplevel"], capture_output=True, text=True).stdout.strip()
        self.assertEqual(Path(raiz).resolve(), c.resolve())                 # su git es el suyo, no el de fuera
        self.assertTrue(chat.es_carpeta_de_chat(c))
        chat.preparar(d / "data" / "weave.db")                              # repetir no rompe nada


if __name__ == "__main__":
    unittest.main()
