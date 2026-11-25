"""Lista de tareas: búsqueda, filtro por proyecto, archivo y limpieza de archivadas viejas."""

import json
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path

from weave import ejecutor, servidor, tareas
from tests.test_ejecutor import FALSO

ELECCION = {"clase": "mecanica", "proveedor": "anthropic", "modelo": "claude-sonnet-5-5", "esfuerzo": "medium"}


class TestLista(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.con = tareas.conectar(self.dir / "weave.db")
        self.a = tareas.alta_proyecto(self.con, self.dir / "alfa")["id"]
        self.b = tareas.alta_proyecto(self.con, self.dir / "beta_x")["id"]

    def tearDown(self):
        self.con.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def crear(self, pid, texto, estado="lista"):
        tid = tareas.crear(self.con, pid, texto, ELECCION)
        tareas.actualizar(self.con, tid, estado=estado)
        return tid

    def ids(self, **kw):
        return [t["id"] for t in tareas.lista(self.con, **kw)]

    def test_buscar_por_titulo_y_proyecto(self):
        t1 = self.crear(self.a, "Arreglar el login")
        t2 = self.crear(self.b, "Cambiar colores")
        t3 = self.crear(self.b, "Login con Google")
        self.assertEqual(self.ids(q="login"), [t3, t1])
        self.assertEqual(self.ids(q="LOGIN google"), [t3])  # todas las palabras, sin mayúsculas
        self.assertEqual(self.ids(q="beta"), [t3, t2])  # por nombre de proyecto
        self.assertEqual(self.ids(q="alfa login"), [t1])
        self.assertEqual(self.ids(q="inexistente"), [])
        self.assertEqual(self.ids(), [t3, t2, t1])

    def test_buscar_no_trata_comodines(self):
        t1 = self.crear(self.a, "mejora_100% real")
        self.crear(self.a, "otra cosa")
        self.assertEqual(self.ids(q="100%"), [t1])
        self.assertEqual(self.ids(q="%"), [t1])
        self.assertEqual(self.ids(q="_"), [t1]) 
        self.assertEqual(self.ids(q="'; DROP TABLE tareas; --"), [])
        self.assertEqual(len(self.ids()), 2)

    def test_filtrar_por_proyecto(self):
        t1 = self.crear(self.a, "uno")
        t2 = self.crear(self.b, "dos")
        self.assertEqual(self.ids(proyecto_id=self.a), [t1])
        self.assertEqual(self.ids(proyecto_id=self.b, q="dos"), [t2])
        self.assertEqual(self.ids(proyecto_id=self.b, q="uno"), [])

    def test_archivar_y_desarchivar(self):
        t1 = self.crear(self.a, "vieja")
        t2 = self.crear(self.a, "nueva")
        tareas.archivar(self.con, t1)
        self.assertEqual(self.ids(), [t2])
        self.assertEqual(self.ids(archivadas=True), [t1])
        self.assertEqual(self.ids(archivadas=True, q="vieja"), [t1])
        self.assertEqual(self.ids(archivadas=True, q="nueva"), [])
        tareas.archivar(self.con, t1, False)
        self.assertEqual(self.ids(), [t2, t1])
        self.assertEqual(self.ids(archivadas=True), [])

    def test_no_se_archiva_una_tarea_trabajando(self):
        t = self.crear(self.a, "en curso", estado="trabajando")
        with self.assertRaises(ValueError):
            tareas.archivar(self.con, t)
        self.assertEqual(self.ids(), [t])
        with self.assertRaises(KeyError):
            tareas.archivar(self.con, 9999)

    def test_purga_solo_lo_archivado_hace_mas_de_dos_meses(self):
        vieja = self.crear(self.a, "vieja", estado="fusionada")
        reciente = self.crear(self.a, "reciente", estado="fusionada")
        sin_archivar = self.crear(self.a, "sin archivar", estado="fusionada")
        con_rama = self.crear(self.a, "con rama sin fusionar")
        tareas.actualizar(self.con, con_rama, rama="weave/t-x")
        tareas.evento(self.con, vieja, "usuario", "hola")
        for t in (vieja, reciente, con_rama):
            tareas.archivar(self.con, t)
        ahora = datetime.now(timezone.utc)
        hace = lambda d: (ahora - timedelta(days=d)).isoformat(timespec="milliseconds")
        for t, d in ((vieja, 61), (reciente, 59), (con_rama, 90)):
            self.con.execute("UPDATE tareas SET archivada = ? WHERE id = ?", (hace(d), t))
        self.con.commit()
        self.assertEqual(tareas.DIAS_ARCHIVO, 60)
        self.assertEqual(tareas.purgar_archivadas(self.con), 1)
        quedan = {r["id"] for r in self.con.execute("SELECT id FROM tareas")}
        self.assertEqual(quedan, {reciente, sin_archivar, con_rama})
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM eventos WHERE tarea_id = ?", (vieja,)).fetchone()[0], 0)
        self.assertEqual(tareas.purgar_archivadas(self.con), 0)
        # con la fecha de hoy dentro de 2 meses, la reciente también cae
        self.assertEqual(tareas.purgar_archivadas(self.con, ahora_utc=ahora + timedelta(days=10)), 1)

    def test_base_antigua_sin_columna_se_migra(self):
        import sqlite3
        ruta = self.dir / "vieja.db"
        c = sqlite3.connect(ruta)
        c.executescript(tareas.ESQUEMA)
        c.close()
        con = tareas.conectar(ruta)
        self.assertIn("archivada", {r[1] for r in con.execute("PRAGMA table_info(tareas)")})
        con.close()


class TestAPIArchivo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp())
        db = cls.dir / "weave.db"
        cls.db = db
        servidor._ULTIMA_PURGA[0] = 0.0

        class M(servidor.Manejador):
            ruta_db = db
            dir_bugs = cls.dir / "bugs"
            ejecutor = ejecutor.Ejecutor(db, hermes=FALSO)

        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), M)
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.con = tareas.conectar(db)
        cls.pa = tareas.alta_proyecto(cls.con, cls.dir / "alfa")["id"]
        cls.pb = tareas.alta_proyecto(cls.con, cls.dir / "beta")["id"]

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.con.close()
        shutil.rmtree(cls.dir, ignore_errors=True)

    def pedir(self, metodo, ruta, cuerpo=None):
        h = {"Content-Type": "application/json", "X-Weave": "1"} if metodo == "POST" else {}
        req = urllib.request.Request(self.url + ruta, method=metodo, headers=h,
                                     data=json.dumps(cuerpo or {}).encode() if metodo == "POST" else None)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            cuerpo = e.read()
            e.close()
            return e.code, json.loads(cuerpo)

    def nueva(self, pid, texto, estado="lista"):
        tid = tareas.crear(self.con, pid, texto, ELECCION)
        tareas.actualizar(self.con, tid, estado=estado)
        return tid

    def test_buscar_archivar_y_restaurar(self):
        t1 = self.nueva(self.pa, "Pantalla de ajustes zeta")
        t2 = self.nueva(self.pb, "Otra cosa zeta")
        st, r = self.pedir("GET", "/api/tareas?q=zeta")
        self.assertEqual([t["id"] for t in r], [t2, t1])
        st, r = self.pedir("GET", f"/api/tareas?q=zeta&proyecto={self.pa}")
        self.assertEqual([t["id"] for t in r], [t1])
        st, r = self.pedir("POST", f"/api/tareas/{t1}/archivar", {})
        self.assertEqual((st, r["archivada"]), (200, True))
        st, r = self.pedir("GET", "/api/tareas?q=zeta")
        self.assertEqual([t["id"] for t in r], [t2])
        st, r = self.pedir("GET", "/api/tareas?archivadas=1&q=zeta")
        self.assertEqual([(t["id"], bool(t["archivada"])) for t in r], [(t1, True)])
        st, r = self.pedir("GET", "/api/tareas")
        self.assertNotIn(t1, [t["id"] for t in r])
        st, r = self.pedir("POST", f"/api/tareas/{t1}/archivar", {"archivar": False})
        self.assertEqual((st, r["archivada"]), (200, False))
        st, r = self.pedir("GET", "/api/tareas?archivadas=1&q=zeta")
        self.assertEqual(r, [])

    def test_errores(self):
        st, _ = self.pedir("POST", "/api/tareas/99999/archivar", {})
        self.assertEqual(st, 400)
        t = self.nueva(self.pa, "trabajando ahora", estado="trabajando")
        tareas.actualizar(self.con, t, actualizada=tareas.ahora())
        st, r = self.pedir("POST", f"/api/tareas/{t}/archivar", {})
        self.assertEqual(st, 400)
        self.assertIn("trabajando", r["error"])

    def test_el_listado_limpia_las_archivadas_viejas(self):
        t = self.nueva(self.pa, "caducada", estado="descartada")
        tareas.archivar(self.con, t)
        viejo = (datetime.now(timezone.utc) - timedelta(days=70)).isoformat(timespec="milliseconds")
        self.con.execute("UPDATE tareas SET archivada = ? WHERE id = ?", (viejo, t))
        self.con.commit()
        servidor._ULTIMA_PURGA[0] = 0.0
        st, r = self.pedir("GET", "/api/tareas")
        self.assertEqual(st, 200)
        st, r = self.pedir("GET", "/api/tareas?archivadas=1&q=caducada")
        self.assertEqual(r, [])
        self.assertIsNone(self.con.execute("SELECT id FROM tareas WHERE id = ?", (t,)).fetchone())


if __name__ == "__main__":
    unittest.main()
