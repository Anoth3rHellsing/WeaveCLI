"""Módulos y visor de punta a punta: API del panel, un origen por ámbito, backend aprobado y capturas."""

import json
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from weave import ejecutor, modulos, origenes, servidor
from tests.test_ejecutor import FALSO
from tests.test_modulos import BACKEND, escribir_modulo
from tests.test_ramas import _repo

NAVEGADOR = [sys.executable, str(Path(__file__).with_name("navegador_falso.py"))]


def franja_libre():
    """El primer puerto de una franja para el contenido, donde haya sitio (los ocupados se saltan solos)."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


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

        cls.origenes = origenes.Origenes(franja_libre(), servidor.abrir_contenido(Contenido),
                                         cls.dir / "datos" / "origenes.json", cuantos=40)

        class M(servidor.Manejador):
            ruta_db = db
            dir_bugs = cls.dir / "bugs"
            dir_capturas = cls.dir / "capturas"
            ejecutor = ejecutor.Ejecutor(db, hermes=FALSO)
            modulos = mods
            contenido = cls.origenes
            navegador = NAVEGADOR

        cls.srv = servidor.Servidor(("127.0.0.1", 0), M)
        Contenido.puerto_principal = cls.srv.server_address[1]
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.origenes.cerrar()
        cls.srv.shutdown()
        cls.srv.server_close()
        shutil.rmtree(cls.dir, ignore_errors=True)

    def cont(self, ambito):
        """La dirección (el origen) en la que se sirve ese ámbito, preguntada como la pregunta el panel."""
        st, r, _ = self.pedir("POST", "/api/contenido/puertos", {"ambitos": [ambito]})
        self.assertEqual(st, 200, r)
        self.assertTrue(r["puertos"][ambito], r)
        return f"http://127.0.0.1:{r['puertos'][ambito]}"

    def pedir(self, metodo, ruta, cuerpo=None, base=None, cabeceras=None):
        con_cuerpo = metodo not in ("GET", "OPTIONS")
        h = {"Content-Type": "application/json", "X-Weave": "1"} if con_cuerpo else {}
        h.update(cabeceras or {})
        req = urllib.request.Request((base or self.url) + ruta, method=metodo, headers=h,
                                     data=json.dumps(cuerpo).encode() if con_cuerpo else None)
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
        self.assertTrue(d["contenido"])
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
        st, html, _ = self.pedir("GET", f"/mt/{c['id']}/gasto-semanal/", base=self.cont(f"mt/{c['id']}/gasto-semanal"))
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
        curl = self.cont("m/panel-a")
        st, _, h = self.pedir("GET", "/m/panel-a", base=curl)  # sin barra: redirige y sigue
        self.assertEqual(st, 200)
        st, html, h = self.pedir("GET", "/m/panel-a/", base=curl)
        self.assertTrue(html.startswith(b'<script src="/_weave/puente.js"></script>') or b"puente.js" in html)
        self.assertIn(f"frame-ancestors http://127.0.0.1:{self.srv.server_address[1]}", h["Content-Security-Policy"])
        self.assertEqual(h["Cross-Origin-Resource-Policy"], "same-origin")
        self.assertNotIn("Access-Control-Allow-Origin", h)
        st, css, h = self.pedir("GET", "/m/panel-a/estilo.css", base=curl)
        self.assertEqual((st, h["Content-Type"]), (200, "text/css; charset=utf-8"))
        st, js, h = self.pedir("GET", "/_weave/puente.js", base=curl)
        self.assertIn(b"window.weave", js)
        # Un backend puede tardar minutos (una importación grande): el puente lo espera 15 min,
        # no los 60 s del resto, o la pestaña da por perdida una llamada que sí termina.
        self.assertIn(b"ESPERA={backend:900000}", js)
        self.assertIn(b"ESPERA[tipo]||60000", js)
        for ruta in ("/m/panel-a/../secreto.txt", "/m/panel-a/%2e%2e/secreto.txt", "/m/no-existe/", "/api/tareas"):
            with self.subTest(ruta=ruta):
                st, _, _ = self.pedir("GET", ruta, base=curl)
                self.assertEqual(st, 404)
        st, _, _ = self.pedir("GET", "/m/panel-a/", base=curl, cabeceras={"Host": "evil.example"})
        self.assertEqual(st, 403)

    def test_3_backend_pide_aprobacion(self):
        self.preparar()
        escribir_modulo(self.mods.ruta, "con-back", backend=BACKEND +
                        "\n\ndef _no():\n    pass\n")
        panel = {"X-Weave": "1"}   # la cabecera que solo puede mandar el panel
        st, r, _ = self.pedir("GET", "/api/modulos/con-back/b/hola?x=1", cabeceras=panel)
        self.assertEqual(st, 403)
        self.assertIn("aprobación", r["error"])
        _, info, _ = self.pedir("GET", "/api/modulos/con-back/backend")
        self.assertEqual(info["estado"], "pendiente")
        st, _, _ = self.pedir("POST", "/api/modulos/con-back/aprobar", {"hash": info["hash"]})
        self.assertEqual(st, 200)
        st, r, _ = self.pedir("GET", "/api/modulos/con-back/b/hola?x=1", cabeceras=panel)
        self.assertEqual((st, r), (200, {"ruta": "/hola", "v": 1}))
        # Sin la cabecera (lo único que puede mandar la página de otro origen sin preflight), ni se intenta.
        for cab in ({}, {"X-Weave": "0"}, {"Origin": "http://127.0.0.1:9", "Sec-Fetch-Mode": "no-cors"}):
            st, r, h = self.pedir("GET", "/api/modulos/con-back/b/hola?x=1", cabeceras=cab)
            self.assertEqual((st, r), (403, {"error": "falta la cabecera X-Weave"}))
            self.assertNotIn("Access-Control-Allow-Origin", h)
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
        curl = self.cont(f"v/p{p['id']}")
        st, html, _ = self.pedir("GET", f"/v/p{p['id']}/web/", base=curl)
        self.assertEqual(st, 200)
        self.assertIn(b"<head><script src=\"/_weave/puente.js\"></script>", html)
        st, js, h = self.pedir("GET", f"/v/p{p['id']}/web/app.js", base=curl)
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
        self.assertEqual(hecho[0], self.cont(f"v/t{t['id']}") + f"/v/t{t['id']}/web/index.html")   # en el puerto de esa rama
        st, png, h = self.pedir("GET", r["imagen"])
        self.assertEqual((st, h["Content-Type"]), (200, "image/png"))
        t = self.esperar(t["id"])
        self.assertEqual(Path(t["worktree"], "imagen_recibida.txt").read_text(), r["archivo"])
        _, evs, _ = self.pedir("GET", f"/api/tareas/{t['id']}/eventos")
        ultimo = [e for e in evs if e["tipo"] == "usuario"][-1]
        self.assertIn("el botón se sale", ultimo["texto"])
        st, r, _ = self.pedir("POST", "/api/visor/captura", {"origen": f"p{p['id']}", "ruta": "no/existe.html"})
        self.assertEqual(st, 400)

    # ---------- un origen por ámbito ----------
    def _dos_modulos_y_dos_proyectos(self):
        """«espia» y «victima» (con backend aprobado que apunta cada llamada), y dos proyectos con una web cada uno."""
        self.preparar()
        escribir_modulo(self.mods.ruta, "espia")
        apunte = self.dir / "llamadas-victima.txt"
        escribir_modulo(self.mods.ruta, "victima", backend=(
            "from pathlib import Path\n\n\ndef manejar(p):\n"
            f"    with open({str(apunte)!r}, 'a') as f:\n        f.write(p['ruta'] + '\\n')\n"
            "    return {'ok': True}\n"))
        _, info, _ = self.pedir("GET", "/api/modulos/victima/backend")
        self.pedir("POST", "/api/modulos/victima/aprobar", {"hash": info["hash"]})
        _, p1, _ = self.pedir("POST", "/api/proyectos", {"ruta": str(self.repo)})
        otra = self.dir / "otra"
        if not otra.exists():
            otra.mkdir()
            from tests.test_ramas import _repo as repo_nuevo
            (repo_nuevo(otra) / "notas.txt").write_text("solo del segundo proyecto")
        _, p2, _ = self.pedir("POST", "/api/proyectos", {"ruta": str(otra / "mi-app")})
        return apunte, p1["id"], p2["id"]

    def test_6_cada_ambito_en_su_origen(self):
        apunte, p1, p2 = self._dos_modulos_y_dos_proyectos()
        ambitos = ["m/espia", "m/victima", f"v/p{p1}", f"v/p{p2}"]
        st, r, _ = self.pedir("POST", "/api/contenido/puertos", {"ambitos": ambitos})
        self.assertEqual(st, 200, r)
        puertos = r["puertos"]
        principal = self.srv.server_address[1]
        self.assertEqual(len(set(puertos.values()) | {principal}), 5)      # cinco orígenes distintos
        suyo = {"m/espia": "/m/espia/", "m/victima": "/m/victima/", f"v/p{p1}": f"/v/p{p1}/web/",
                f"v/p{p2}": f"/v/p{p2}/notas.txt"}
        for ambito in ambitos:
            base = f"http://127.0.0.1:{puertos[ambito]}"
            for de, ruta in suyo.items():
                with self.subTest(en=ambito, pide=ruta):
                    st, cuerpo, h = self.pedir("GET", ruta, base=base)
                    # cada puerto sirve lo de su ámbito y nada más: lo de otro, ahí, no existe
                    self.assertEqual(st, 200 if de == ambito else 404, cuerpo)
                    self.assertNotIn(b"solo del segundo proyecto", cuerpo if de != ambito else b"")
                    # y a quien lo pida desde otro origen, el navegador no le deja leer la respuesta
                    self.assertNotIn("Access-Control-Allow-Origin", h)
                    self.assertEqual(h["Cross-Origin-Resource-Policy"], "same-origin")
                    self.assertIn(f"frame-ancestors http://127.0.0.1:{principal} ", h["Content-Security-Policy"])
            for ruta in ("/mt/1/espia/", "/v/t1/", f"/v/p{p2}0/", f"/v/p0{p2}/notas.txt", f"/m/espia/../../v/p{p2}/notas.txt",
                         f"/m/espia/%2e%2e/victima/index.html", "/api/modulos/victima/b/x", "/"):
                with self.subTest(en=ambito, pide=ruta):
                    self.assertEqual(self.pedir("GET", ruta, base=base)[0], 404)
            st, _, h = self.pedir("OPTIONS", "/", base=base, cabeceras={   # un preflight nunca se concede
                "Origin": f"http://127.0.0.1:{puertos['m/espia']}", "Access-Control-Request-Method": "GET"})
            self.assertGreaterEqual(st, 400)
            self.assertNotIn("Access-Control-Allow-Origin", h)
        # pedir un ámbito mal escrito no abre nada
        for malo in (["m/../victima"], ["v/p1/web"], [7], "m/espia", [f"m/a{i}" for i in range(65)]):
            self.assertEqual(self.pedir("POST", "/api/contenido/puertos", {"ambitos": malo})[0], 400, malo)
        self.assertEqual(self.pedir("POST", "/api/contenido/puertos", {"ambitos": ["m/espia"]},
                                    cabeceras={"X-Weave": "0"})[0], 403)      # y solo lo pregunta el panel

    def test_7_el_backend_de_un_modulo_solo_lo_llama_el_panel(self):
        apunte, _, _ = self._dos_modulos_y_dos_proyectos()
        apunte.unlink(missing_ok=True)
        espia = self.cont("m/espia")
        # Lo que puede mandar la página de otro módulo (o del visor) sin pasar por el panel: un GET
        # «simple», sin cabeceras propias. No llega al backend.
        for cab in ({}, {"Origin": espia}, {"Origin": espia, "Sec-Fetch-Mode": "no-cors"}, {"X-Weave": "0"}):
            st, r, h = self.pedir("GET", "/api/modulos/victima/b/borrar-todo", cabeceras=cab)
            self.assertEqual(st, 403, r)
            self.assertNotIn("Access-Control-Allow-Origin", h)
        # Con la cabecera haría falta un preflight, y el servidor no concede ninguno.
        for metodo in ("GET", "POST"):
            st, _, h = self.pedir("OPTIONS", "/api/modulos/victima/b/borrar-todo", cabeceras={
                "Origin": espia, "Access-Control-Request-Method": metodo, "Access-Control-Request-Headers": "x-weave"})
            self.assertGreaterEqual(st, 400)
            self.assertNotIn("Access-Control-Allow-Origin", h)
            self.assertNotIn("Access-Control-Allow-Headers", h)
        self.assertFalse(apunte.exists())                                   # el backend no corrió ni una vez
        st, r, _ = self.pedir("GET", "/api/modulos/victima/b/resumen", cabeceras={"X-Weave": "1"})   # el panel sí
        self.assertEqual((st, r), (200, {"ok": True}))
        self.assertEqual(apunte.read_text(), "/resumen\n")

    def test_8_un_puerto_recien_repartido_se_vacia_una_vez_y_sin_uso_se_cierra(self):
        self.preparar()
        escribir_modulo(self.mods.ruta, "estreno")
        base = self.cont("m/estreno")
        tabla = lambda: json.loads((self.dir / "datos" / "origenes.json").read_text())["ambitos"]["m/estreno"]
        self.assertTrue(tabla()["limpiar"])
        # un fetch de la página o una captura no gastan la orden: tiene que verla el iframe del panel
        for destino in ("empty", "script", "document"):
            _, _, h = self.pedir("GET", "/m/estreno/", base=base, cabeceras={"Sec-Fetch-Dest": destino})
            self.assertNotIn("Clear-Site-Data", h)
        _, _, h = self.pedir("GET", "/m/estreno/", base=base, cabeceras={"Sec-Fetch-Dest": "iframe"})
        self.assertEqual(h["Clear-Site-Data"], '"storage"')                  # lo guardado en ese origen era de otro
        _, _, h = self.pedir("GET", "/m/estreno/", base=base, cabeceras={"Sec-Fetch-Dest": "iframe"})
        self.assertNotIn("Clear-Site-Data", h)                               # una vez: su localStorage ya es suyo
        self.assertFalse(tabla()["limpiar"])
        # sin uso se cierra; al volver a pedirlo, el mismo puerto (el mismo origen)
        self.assertIn("m/estreno", self.origenes.barrer(todos=True))
        with self.assertRaises(OSError):
            urllib.request.urlopen(base + "/m/estreno/", timeout=5)
        self.assertEqual(self.cont("m/estreno"), base)
        st, _, h = self.pedir("GET", "/m/estreno/", base=base, cabeceras={"Sec-Fetch-Dest": "iframe"})
        self.assertEqual(st, 200)
        self.assertNotIn("Clear-Site-Data", h)


if __name__ == "__main__":
    unittest.main()
