"""Módulos y visor de punta a punta: API del panel, segundo origen, backend aprobado y capturas."""

import json
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from weave import ejecutor, modulos, servidor
from tests.test_ejecutor import FALSO
from tests.test_modulos import BACKEND, escribir_modulo
from tests.test_ramas import _repo

NAVEGADOR = [sys.executable, str(Path(__file__).with_name("navegador_falso.py"))]


class TestModulosAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp())
        cls.repo = _repo(cls.dir)
        (cls.repo / "web").mkdir()
        (cls.repo / "web" / "index.html").write_text("<html><head><title>w</title></head><body>hola</body></html>")
        (cls.repo / "web" / "app.js").write_text("console.log('hola')")
        from weave import ramas
        ramas.git("add", "web", cwd=cls.repo)
        ramas.git("commit", "-q", "-m", "web", cwd=cls.repo)
        db = cls.dir / "weave.db"
        mods = modulos.Modulos(cls.dir / "Weave-modulos", cls.dir / "datos")
        cls.mods = mods

        class Contenido(servidor.ManejadorContenido):
            ruta_db = db
            modulos = mods

        cls.cont = servidor.Servidor(("127.0.0.1", 0), Contenido)
        Contenido.puerto_principal = 1  # se rellena abajo

        class M(servidor.Manejador):
            ruta_db = db
            dir_bugs = cls.dir / "bugs"
            dir_capturas = cls.dir / "capturas"
            ejecutor = ejecutor.Ejecutor(db, hermes=FALSO)
            modulos = mods
            puerto_contenido = cls.cont.server_address[1]
            navegador = NAVEGADOR

        cls.srv = servidor.Servidor(("127.0.0.1", 0), M)
        Contenido.puerto_principal = cls.srv.server_address[1]
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        cls.curl = f"http://127.0.0.1:{cls.cont.server_address[1]}"
        for s in (cls.srv, cls.cont):
            threading.Thread(target=s.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        for s in (cls.srv, cls.cont):
            s.shutdown()
            s.server_close()
        shutil.rmtree(cls.dir, ignore_errors=True)

    def pedir(self, metodo, ruta, cuerpo=None, base=None, cabeceras=None):
        h = {"Content-Type": "application/json", "X-Weave": "1"} if metodo != "GET" else {}
        h.update(cabeceras or {})
        req = urllib.request.Request((base or self.url) + ruta, method=metodo, headers=h,
                                     data=json.dumps(cuerpo).encode() if metodo != "GET" else None)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                datos, tipo = r.read(), r.headers.get("Content-Type", "")
                return r.status, (json.loads(datos or b"null") if "json" in tipo else datos), dict(r.headers)
        except urllib.error.HTTPError as e:
            datos, tipo = e.read(), e.headers.get("Content-Type", "")
            e.close()
            return e.code, (json.loads(datos) if "json" in tipo else datos), dict(e.headers)

    def esperar(self, tid):
        for _ in range(200):
            _, t, _ = self.pedir("GET", f"/api/tareas/{tid}")
            if t["estado"] in ("lista", "error", "parada") and not t["trabajando"]:
                return t
            time.sleep(0.1)
        self.fail("la tarea no terminó")

    def preparar(self):
        st, d, _ = self.pedir("POST", "/api/modulos/preparar", {})
        self.assertEqual(st, 200, d)
        return d

    def test_1_preparar_entrevistar_y_crear(self):
        _, d, _ = self.pedir("GET", "/api/modulos")
        self.assertFalse(d["preparado"])
        d = self.preparar()
        self.assertTrue(d["preparado"])
        self.assertTrue(d["proyecto_id"])
        self.assertEqual(d["puerto_contenido"], self.cont.server_address[1])
        _, proys, _ = self.pedir("GET", "/api/proyectos")
        p = next(x for x in proys if x["id"] == d["proyecto_id"])
        self.assertEqual(p["comando_tests"], modulos.COMANDO_TESTS)

        st, r, _ = self.pedir("POST", "/api/modulos/entrevista", {"idea": "gasto de la semana", "ronda": 1})
        self.assertEqual(st, 200, r)
        self.assertFalse(r["completo"])
        hist = [{"pregunta": r["preguntas"][0]["texto"], "respuesta": "7 días"}]
        st, r, _ = self.pedir("POST", "/api/modulos/entrevista", {"idea": "gasto de la semana", "ronda": 2,
                                                                 "historial": hist})
        self.assertTrue(r["completo"], r)
        st, c, _ = self.pedir("POST", "/api/modulos/crear", {"idea": "gasto de la semana", "especificacion": r,
                                                            "historial": hist})
        self.assertEqual(st, 200, c)
        self.assertEqual(c["modulo"], "gasto-semanal")
        t = self.esperar(c["id"])
        self.assertEqual(t["proyecto_id"], d["proyecto_id"])
        _, evs, _ = self.pedir("GET", f"/api/tareas/{c['id']}/eventos")
        self.assertIn("Especificación acordada", evs[0]["texto"])
        # vista previa de la rama: lo que haya en su carpeta
        escribir_modulo(t["worktree"], "gasto-semanal")
        _, rama, _ = self.pedir("GET", f"/api/modulos/rama/{c['id']}")
        self.assertEqual([m["id"] for m in rama["modulos"]], ["gasto-semanal"])
        st, html, _ = self.pedir("GET", f"/mt/{c['id']}/gasto-semanal/", base=self.curl)
        self.assertEqual(st, 200)
        self.assertIn(b"/_weave/puente.js", html)
        # una tarea de otro proyecto no vale para la vista previa de módulos
        _, otro, _ = self.pedir("POST", "/api/proyectos", {"ruta": str(self.repo)})
        _, t2, _ = self.pedir("POST", "/api/tareas", {"proyecto_id": otro["id"], "texto": "escribe nada"})
        self.esperar(t2["id"])
        st, _, _ = self.pedir("GET", f"/api/modulos/rama/{t2['id']}")
        self.assertEqual(st, 400)

    def test_2_servir_modulo_con_puente_y_cabeceras(self):
        self.preparar()
        d = escribir_modulo(self.mods.ruta, "panel-a")
        (d / "estilo.css").write_text("p{color:red}")
        (self.mods.ruta / "secreto.txt").write_text("no")
        _, est, _ = self.pedir("GET", "/api/modulos")
        self.assertIn("panel-a", [m["id"] for m in est["modulos"]])
        st, _, h = self.pedir("GET", "/m/panel-a", base=self.curl)  # sin barra: redirige y sigue
        self.assertEqual(st, 200)
        st, html, h = self.pedir("GET", "/m/panel-a/", base=self.curl)
        self.assertTrue(html.startswith(b'<script src="/_weave/puente.js"></script>') or b"puente.js" in html)
        self.assertIn(f"frame-ancestors http://127.0.0.1:{self.srv.server_address[1]}", h["Content-Security-Policy"])
        st, css, h = self.pedir("GET", "/m/panel-a/estilo.css", base=self.curl)
        self.assertEqual((st, h["Content-Type"]), (200, "text/css; charset=utf-8"))
        st, js, h = self.pedir("GET", "/_weave/puente.js", base=self.curl)
        self.assertIn(b"window.weave", js)
        # Un backend puede tardar minutos (una importación grande): el puente lo espera 15 min,
        # no los 60 s del resto, o la pestaña da por perdida una llamada que sí termina.
        self.assertIn(b"ESPERA={backend:900000}", js)
        self.assertIn(b"ESPERA[tipo]||60000", js)
        for ruta in ("/m/panel-a/../secreto.txt", "/m/panel-a/%2e%2e/secreto.txt", "/m/no-existe/", "/api/tareas"):
            with self.subTest(ruta=ruta):
                st, _, _ = self.pedir("GET", ruta, base=self.curl)
                self.assertEqual(st, 404)
        st, _, _ = self.pedir("GET", "/m/panel-a/", base=self.curl, cabeceras={"Host": "evil.example"})
        self.assertEqual(st, 403)

    def test_3_backend_pide_aprobacion(self):
        self.preparar()
        escribir_modulo(self.mods.ruta, "con-back", backend=BACKEND +
                        "\n\ndef _no():\n    pass\n")
        st, r, _ = self.pedir("GET", "/api/modulos/con-back/b/hola?x=1", cabeceras={"X-Weave": "1"})
        self.assertEqual(st, 403)
        self.assertIn("aprobación", r["error"])
        _, info, _ = self.pedir("GET", "/api/modulos/con-back/backend")
        self.assertEqual(info["estado"], "pendiente")
        st, _, _ = self.pedir("POST", "/api/modulos/con-back/aprobar", {"hash": info["hash"]})
        self.assertEqual(st, 200)
        st, r, _ = self.pedir("GET", "/api/modulos/con-back/b/hola?x=1")
        self.assertEqual(st, 403)   # sin la cabecera del cliente, ni por GET: otra web no dispara el backend
        self.assertIn("X-Weave", r["error"])
        st, r, _ = self.pedir("GET", "/api/modulos/con-back/b/hola?x=1", cabeceras={"X-Weave": "1"})
        self.assertEqual((st, r), (200, {"ruta": "/hola", "v": 1}))
        # un backend que falla devuelve 500 con el error, sin tumbar nada
        (self.mods.ruta / "con-back" / "backend.py").write_text("def manejar(p):\n    return 1/0\n")
        _, info, _ = self.pedir("GET", "/api/modulos/con-back/backend")
        self.pedir("POST", "/api/modulos/con-back/aprobar", {"hash": info["hash"]})
        st, r, _ = self.pedir("POST", "/api/modulos/con-back/b/x", {"a": 1})
        self.assertEqual(st, 500)
        self.assertIn("ZeroDivisionError", r["error"])
        _, est, _ = self.pedir("GET", "/api/modulos")
        self.assertEqual(next(m for m in est["modulos"] if m["id"] == "con-back")["backend_estado"], "aprobado")

    def test_4_datos_del_modulo(self):
        self.preparar()
        _, r, _ = self.pedir("GET", "/api/modulos/uno/datos")
        self.assertIsNone(r["datos"])
        self.pedir("POST", "/api/modulos/uno/datos", {"datos": {"a": [1, 2]}})
        _, r, _ = self.pedir("GET", "/api/modulos/uno/datos")
        self.assertEqual(r["datos"], {"a": [1, 2]})

    def test_0_weave_nucleo(self):
        self.srv.RequestHandlerClass.raiz_weave = self.repo  # el repo temporal hace de núcleo
        _, w, _ = self.pedir("GET", "/api/weave")
        self.assertIsNone(w["nucleo"])
        self.assertEqual(w["raiz"], str(self.repo))
        st, r, _ = self.pedir("POST", "/api/weave/nucleo", {})
        self.assertEqual(st, 200, r)
        st, r2, _ = self.pedir("POST", "/api/weave/nucleo", {})  # repetirlo no duplica
        self.assertEqual(r2["id"], r["id"])
        _, w, _ = self.pedir("GET", "/api/weave")
        self.assertEqual(w["nucleo"], r["id"])
        _, proys, _ = self.pedir("GET", "/api/proyectos")
        p = next(x for x in proys if x["id"] == r["id"])
        self.assertEqual(p["comando_tests"], servidor.COMANDO_TESTS_NUCLEO)

    def test_4a_cuerpos_grandes_y_guardados_a_la_vez(self):
        # Caso real: el módulo MT5 subía trozos de 3 MB (4 MB en base64) y el tope general de
        # 1,2 MB cortaba la conexión a media subida: el panel solo veía «Failed to fetch».
        self.preparar()
        escribir_modulo(self.mods.ruta, "subidas", backend="def manejar(p):\n    return {'n': len(p['cuerpo']['datos_b64'])}\n")
        _, info, _ = self.pedir("GET", "/api/modulos/subidas/backend")
        self.pedir("POST", "/api/modulos/subidas/aprobar", {"hash": info["hash"]})
        trozo = "A" * (4 * 1024 * 1024)  # 3 MB de archivo, en base64
        st, r, _ = self.pedir("POST", "/api/modulos/subidas/b/subir", {"datos_b64": trozo})
        self.assertEqual((st, r), (200, {"n": len(trozo)}))
        # pasarse del tope da un 400 que se puede leer, no una conexión cortada
        st, r, _ = self.pedir("POST", "/api/modulos/subidas/b/subir", {"datos_b64": "A" * (9 * 1024 * 1024)})
        self.assertEqual(st, 400)
        self.assertIn("el máximo aquí es 8.0 MB", r["error"])
        st, r, _ = self.pedir("POST", "/api/modulos/subidas/datos", {"datos": "A" * (2 * 1024 * 1024)})
        self.assertEqual(st, 400)  # el resto de rutas siguen con su tope pequeño
        self.assertIn("1.1 MB", r["error"])
        # guardados simultáneos de los datos de un módulo: antes se pisaban el temporal
        errores = []

        def guardar(i):
            st, r, _ = self.pedir("POST", "/api/modulos/subidas/datos", {"datos": {"i": i, "relleno": "x" * 20000}})
            if st != 200:
                errores.append((st, r))

        hilos = [threading.Thread(target=guardar, args=(i,)) for i in range(16)]
        for h in hilos:
            h.start()
        for h in hilos:
            h.join()
        self.assertEqual(errores, [])
        _, r, _ = self.pedir("GET", "/api/modulos/subidas/datos")
        self.assertIn(r["datos"]["i"], range(16))
        self.assertEqual(list(self.mods.datos.glob("*.tmp")), [])

    def test_4c_un_fallo_interno_se_cuenta(self):
        from unittest import mock
        with mock.patch.object(self.mods, "leer_datos", side_effect=RuntimeError("algo raro")), \
                mock.patch.object(servidor.traceback, "print_exc"):
            st, r, _ = self.pedir("GET", "/api/modulos/uno/datos")
        self.assertEqual(st, 500)
        self.assertIn("RuntimeError: algo raro", r["error"])

    def test_4b_gasto_por_dia(self):
        st, r, _ = self.pedir("GET", "/api/gasto?dias=3")
        self.assertEqual(st, 200, r)
        self.assertEqual((r["dias"], r["estimacion"]), (3, True))
        self.assertIsInstance(r["filas"], list)
        _, r, _ = self.pedir("GET", "/api/gasto?dias=9999")
        self.assertEqual(r["dias"], 366)

    def test_5_visor_y_captura_a_una_tarea(self):
        _, p, _ = self.pedir("POST", "/api/proyectos", {"ruta": str(self.repo)})
        st, html, _ = self.pedir("GET", f"/v/p{p['id']}/web/", base=self.curl)
        self.assertEqual(st, 200)
        self.assertIn(b"<head><script src=\"/_weave/puente.js\"></script>", html)
        # el visor no sirve secretos ni .git, se escriba como se escriba: cualquier página que se
        # esté viendo podría pedirlos y leerlos
        (self.repo / "web" / ".env").write_text("CLAVE=secreta", encoding="utf-8")
        (self.repo / "web" / "credentials.json").write_text("{}", encoding="utf-8")
        for rel in ("web/.env", "web/credentials.json", ".git/config", ".GIT/config", ".git/HEAD"):
            st, _, _ = self.pedir("GET", f"/v/p{p['id']}/{rel}", base=self.curl)
            self.assertEqual(st, 404, rel)
        st, js, h = self.pedir("GET", f"/v/p{p['id']}/web/app.js", base=self.curl)
        self.assertEqual(h["Content-Type"], "text/javascript; charset=utf-8")
        self.assertNotIn(b"puente", js)
        _, f1, _ = self.pedir("GET", f"/api/visor/firma?origen=p{p['id']}&ruta=web/index.html")
        time.sleep(0.02)
        (self.repo / "web" / "app.js").write_text("console.log('cambiado y más largo')")
        _, f2, _ = self.pedir("GET", f"/api/visor/firma?origen=p{p['id']}&ruta=web/index.html")
        self.assertNotEqual(f1["firma"], f2["firma"])
        _, ori, _ = self.pedir("GET", "/api/visor/origenes")
        self.assertIn(f"p{p['id']}", [o["origen"] for o in ori["proyectos"]])
        self.assertTrue(ori["capturas"])
        # una tarea y su rama; la captura va a la tarea como imagen
        _, t, _ = self.pedir("POST", "/api/tareas", {"proyecto_id": p["id"], "texto": "escribe algo"})
        t = self.esperar(t["id"])
        st, r, _ = self.pedir("POST", "/api/visor/captura", {"origen": f"t{t['id']}", "ruta": "web/index.html",
                                                             "ancho": 375, "alto": 812, "tarea_id": t["id"],
                                                             "nota": "el botón se sale"})
        self.assertEqual(st, 200, r)
        self.assertTrue(r["enviada"], r)
        hecho = Path(r["archivo"]).with_suffix(".txt").read_text().splitlines()
        self.assertEqual(hecho[1], "375,812")
        self.assertTrue(hecho[0].endswith(f"/v/t{t['id']}/web/index.html"))
        st, png, h = self.pedir("GET", r["imagen"])
        self.assertEqual((st, h["Content-Type"]), (200, "image/png"))
        t = self.esperar(t["id"])
        self.assertEqual(Path(t["worktree"], "imagen_recibida.txt").read_text(), r["archivo"])
        _, evs, _ = self.pedir("GET", f"/api/tareas/{t['id']}/eventos")
        ultimo = [e for e in evs if e["tipo"] == "usuario"][-1]
        self.assertIn("el botón se sale", ultimo["texto"])
        st, r, _ = self.pedir("POST", "/api/visor/captura", {"origen": f"p{p['id']}", "ruta": "no/existe.html"})
        self.assertEqual(st, 400)


if __name__ == "__main__":
    unittest.main()
