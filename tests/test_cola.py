"""Fase 4: la cola (afinidad de caché, hora pico, estimación por rango) y su despachador."""

import os
import shutil
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from weave import ajustes, cola, ejecutor, registro, tareas
from tests.test_ramas import _repo

FALSO = [sys.executable, str(Path(__file__).with_name("hermes_falso.py"))]
# precios.yaml: pico de DeepSeek de lunes a viernes, 01:00-04:00 y 06:00-10:00 UTC
PICO = datetime(2026, 12, 21, 2, 30, tzinfo=timezone.utc)     # lunes
VALLE = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
SABADO = datetime(2026, 12, 19, 2, 30, tzinfo=timezone.utc)


def _t(i, proyecto=1, proveedor="deepseek", modelo="deepseek-v4-pro", clase="mecanica"):
    return {"id": i, "proyecto_id": proyecto, "proveedor": proveedor, "modelo": modelo, "clase": clase}


class TestOrden(unittest.TestCase):
    def test_mismo_proyecto_y_modelo_van_seguidas(self):
        cola_ = [_t(1), _t(2, proyecto=2), _t(3), _t(4, modelo="deepseek-flash"), _t(5, proyecto=2), _t(6)]
        self.assertEqual([t["id"] for t in cola.ordenar(cola_)], [1, 3, 6, 2, 5, 4])

    def test_sigue_con_el_grupo_de_la_ultima_que_salio(self):
        cola_ = [_t(1), _t(2, proyecto=2), _t(3)]
        self.assertEqual([t["id"] for t in cola.ordenar(cola_, ultima=cola.afinidad(_t(9, proyecto=2)))], [2, 1, 3])
        # una afinidad que ya no está en la cola no cambia nada
        self.assertEqual([t["id"] for t in cola.ordenar(cola_, ultima=(7, "x", "y"))], [1, 3, 2])

    def test_un_grupo_no_se_cuela_siempre(self):
        cola_ = [_t(1, proyecto=2), _t(2), _t(3)]
        de_1 = cola.afinidad(_t(0))
        self.assertEqual(cola.ordenar(cola_, de_1, seguidas=cola.MAX_SEGUIDAS - 1)[0]["id"], 2)
        self.assertEqual(cola.ordenar(cola_, de_1, seguidas=cola.MAX_SEGUIDAS)[0]["id"], 1)   # le toca al más antiguo

    def test_hora_pico(self):
        self.assertEqual(cola.fin_del_pico(PICO), datetime(2026, 12, 21, 4, 0, tzinfo=timezone.utc))
        self.assertIsNone(cola.fin_del_pico(VALLE))
        self.assertIsNone(cola.fin_del_pico(SABADO))
        ds, claude = _t(1), _t(2, proveedor="anthropic", modelo="claude-sonnet-5-5")
        self.assertIn("hasta las 04:00 UTC", cola.retenida(ds, PICO))
        self.assertIsNone(cola.retenida(claude, PICO))
        self.assertIsNone(cola.retenida(ds, VALLE))
        self.assertIsNone(cola.retenida(ds, PICO, esperar_valle=False))
        # en pico sale lo que no es de ese proveedor, aunque sea más nuevo; si solo hay de ese, nada
        self.assertEqual(cola.siguiente([ds, claude], ahora=PICO)["id"], 2)
        self.assertIsNone(cola.siguiente([ds], ahora=PICO))
        self.assertEqual(cola.siguiente([ds, claude], ahora=VALLE)["id"], 1)
        # con otra zona horaria la cuenta es la misma: la cola va en UTC
        from datetime import timedelta
        local = PICO.astimezone(timezone(timedelta(hours=-5)))
        self.assertEqual((local.hour, local.weekday()), (21, 6))    # domingo 21:30 en UTC-5
        self.assertIsNotNone(cola.retenida(ds, local))

    def test_percentiles_y_rango(self):
        self.assertEqual(cola._percentil([1.0], 0.9), 1.0)
        self.assertEqual(cola._percentil([1.0, 2.0, 3.0], 0.5), 2.0)
        hist = {("mecanica", "m"): [0.10, 0.20, 0.30, 0.40, 1.00], ("dificil", "m"): [2.0]}
        r = cola.rango(hist, "mecanica", "m")
        self.assertEqual((r["bajo"], r["tipico"], r["muestras"], r["base"]), (0.20, 0.30, 5, "clase y modelo"))
        self.assertAlmostEqual(r["alto"], 0.76)
        r = cola.rango(hist, "dificil", "m")              # pocas de su clase: las del modelo en cualquier clase
        self.assertEqual((r["muestras"], r["base"]), (6, "modelo"))
        self.assertIsNone(cola.rango(hist, "mecanica", "otro"))     # sin historial: no se inventa


class TestColaConHermesFalso(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.repo = _repo(self.dir)
        self.db = self.dir / "weave.db"
        self.llamadas = self.dir / "llamadas.txt"
        entorno = mock.patch.dict(os.environ, {"HERMES_FALSO_LLAMADAS": str(self.llamadas),
                                               "HERMES_FALSO_ESTADO": str(self.dir / "falso.json")})
        entorno.start()
        self.addCleanup(entorno.stop)
        self.ej = ejecutor.Ejecutor(self.db, hermes=FALSO)
        con = tareas.conectar(self.db)
        self.pid = tareas.alta_proyecto(con, self.repo, "python -c \"print('ok')\"")["id"]
        self.repo2 = _repo(Path(tempfile.mkdtemp(dir=self.dir)))
        self.pid2 = tareas.alta_proyecto(con, self.repo2, "python -c \"print('ok')\"")["id"]
        con.close()
        self.ahora = VALLE
        self.d = cola.Despachador(self.ej, self.db, ahora=lambda: self.ahora)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def t(self, tid):
        con = tareas.conectar(self.db)
        try:
            return tareas.tarea(con, tid)
        finally:
            con.close()

    def esperar(self, *ids):
        limite = time.time() + 30
        while time.time() < limite:
            if self.d.trabajando() == 0 and all(self.t(i)["estado"] not in ("preparando", "trabajando") for i in ids):
                return
            time.sleep(0.05)
        self.fail("la cola no terminó a tiempo")

    def test_en_cola_no_arranca_y_sale_en_orden_de_afinidad(self):
        a = self.ej.nueva(self.pid, "Renombra a; escribe uno", en_cola=True)       # deepseek-v4-pro, proyecto 1
        b = self.ej.nueva(self.pid2, "Renombra b; escribe dos", en_cola=True)      # proyecto 2
        c = self.ej.nueva(self.pid, "Renombra c; escribe tres", en_cola=True)      # proyecto 1 otra vez
        self.assertEqual([self.t(i)["estado"] for i in (a, b, c)], ["en_cola"] * 3)
        self.assertFalse(self.llamadas.exists())                                   # nadie ha llamado a Hermes
        with self.assertRaises(ValueError):
            self.ej.continuar(a, "sigue")                                          # aún no ha empezado
        with self.assertRaises(ValueError):
            self.ej.nueva(self.pid, "hola", tipo="chat", en_cola=True)
        orden = []
        for _ in range(3):
            lanzadas = self.d.una_pasada()
            self.assertEqual(len(lanzadas), 1)            # de una en una (cola.a_la_vez = 1)
            self.assertEqual(self.d.una_pasada(), [])     # mientras trabaja, no sale otra
            orden += lanzadas
            self.esperar(*lanzadas)
        self.assertEqual(orden, [a, c, b])               # las dos del proyecto 1, seguidas
        self.assertEqual([self.t(i)["estado"] for i in (a, b, c)], ["lista"] * 3)
        self.assertTrue((Path(self.t(c)["worktree"]) / "tres.txt").exists())
        self.assertEqual(self.d.una_pasada(), [])

    def test_si_el_usuario_se_adelanta_la_cola_no_para_su_tarea(self):
        tid = self.ej.nueva(self.pid, "Renombra a; escribe uno", en_cola=True)

        def adelantado(i, esperar=False):   # el usuario pulsó [Y] entre la lectura de la cola y el lanzamiento
            con = tareas.conectar(self.db)
            tareas.pasar(con, i, cola.ESTADO, "trabajando")
            con.close()
            raise ValueError("La tarea no está en cola.")

        with mock.patch.object(self.ej, "lanzar_de_cola", side_effect=adelantado):
            self.assertEqual(self.d.una_pasada(), [])
        self.assertEqual((self.t(tid)["estado"], self.t(tid)["error"]), ("trabajando", None))

    def test_parado_no_suelta_nada(self):
        tid = self.ej.nueva(self.pid, "Renombra a; escribe uno", en_cola=True)
        self.d.parar()   # el cliente se está cerrando: la tarea moriría con él
        self.assertEqual(self.d.una_pasada(), [])
        self.assertEqual(self.t(tid)["estado"], cola.ESTADO)

    def test_en_hora_pico_no_sale_lo_de_deepseek(self):
        ds = self.ej.nueva(self.pid, "Renombra a; escribe uno", en_cola=True)                 # deepseek
        cl = self.ej.nueva(self.pid, "Depura el bug intermitente; escribe dos", en_cola=True)  # claude-opus
        self.ahora = PICO
        self.assertEqual(self.d.una_pasada(), [cl])
        self.esperar(cl)
        self.assertEqual(self.d.una_pasada(), [])                 # la de DeepSeek espera al valle
        self.assertEqual(self.t(ds)["estado"], "en_cola")
        self.ahora = VALLE
        self.assertEqual(self.d.una_pasada(), [ds])
        self.esperar(ds)
        # con el ajuste apagado, sale también en pico
        ajustes.guardar({"cola": {"esperar_valle": False}}, self.db)
        otra = self.ej.nueva(self.pid, "Renombra z; escribe tres", en_cola=True)
        self.ahora = PICO
        self.assertEqual(self.d.una_pasada(), [otra])
        self.esperar(otra)

    def test_lanzar_ya_y_varias_a_la_vez(self):
        ajustes.guardar({"cola": {"a_la_vez": 2}}, self.db)
        ids = [self.ej.nueva(self.pid, f"Renombra; escribe f{i}", en_cola=True) for i in range(3)]
        self.ej.lanzar_de_cola(ids[2], esperar=True)               # el usuario la saca a mano
        self.assertEqual(self.t(ids[2])["estado"], "lista")
        with self.assertRaises(ValueError):
            self.ej.lanzar_de_cola(ids[2])                          # ya no está en cola
        self.assertEqual(self.d.una_pasada(), ids[:2])             # caben dos
        self.esperar(*ids)

    def test_una_tarea_sin_presupuesto_no_bloquea_la_cola(self):
        a = self.ej.nueva(self.pid, "Renombra; escribe uno", en_cola=True, presupuesto={"usd": 1})
        b = self.ej.nueva(self.pid, "Renombra; escribe dos", en_cola=True)
        con = tareas.conectar(self.db)
        tareas.actualizar(con, a, sesion_id="vieja")               # como si ya hubiera gastado
        registro.insertar(con, {"ts_utc": "2026-12-20T10:00:00Z", "proyecto": "p", "clase_tarea": "mecanica",
                                "proveedor": "deepseek", "modelo": "m", "sesion_id": "vieja", "coste_usd": 3.0,
                                "api_request_id": "r1"})
        con.close()
        self.assertEqual(self.d.una_pasada(), [b])
        self.esperar(b)
        t = self.t(a)
        self.assertEqual(t["estado"], "parada")
        self.assertIn("Presupuesto agotado", t["error"])

    def test_estimacion_por_rango(self):
        con = tareas.conectar(self.db)
        e = {"clase": "mecanica", "motivo": "x", "proveedor": "deepseek", "modelo": "deepseek-v4-pro", "esfuerzo": "medium"}
        for i, usd in enumerate([0.10, 0.20, 0.30, 0.40, 1.00]):   # cinco tareas ya hechas
            tid = tareas.crear(con, self.pid, "hecha", e)
            tareas.actualizar(con, tid, estado="lista", vueltas=1, sesion_id=f"s{i}")
            registro.insertar(con, {"ts_utc": "2026-12-20T10:00:00Z", "proyecto": "p", "clase_tarea": "mecanica",
                                    "proveedor": "deepseek", "modelo": "deepseek-v4-pro", "sesion_id": f"s{i}",
                                    "coste_usd": usd, "api_request_id": f"r{i}"})
        con.close()
        self.ej.nueva(self.pid, "Renombra; escribe uno", en_cola=True)
        self.ej.nueva(self.pid, "Renombra; escribe dos", en_cola=True)
        rara = self.ej.nueva(self.pid, "Depura el bug intermitente", en_cola=True)    # opus: sin historial
        con = tareas.conectar(self.db)
        est = cola.estimar(con)
        con.close()
        self.assertEqual((est["tareas"], est["sin_historial"], est["estimacion"]), (3, 1, True))
        self.assertAlmostEqual(est["bajo"], 0.40)
        self.assertAlmostEqual(est["tipico"], 0.60)
        self.assertAlmostEqual(est["alto"], 1.52)
        self.assertIsNone(est["por_tarea"][rara])
        texto = cola.texto_estimacion(est)
        self.assertIn("entre $0.40 y $1.52, típico $0.60", texto)
        self.assertIn("estimación", texto)
        self.assertIn("1 sin historial parecido", texto)
        self.assertEqual(cola.texto_estimacion({"tareas": 0, "sin_historial": 0}), "La cola está vacía.")


class TestAPICola(unittest.TestCase):
    from tests import test_servidor as _ts
    pedir, esperar = _ts.TestAPI.pedir, _ts.TestAPI.esperar

    def test_api(self):
        import threading
        from http.server import ThreadingHTTPServer
        from weave import servidor
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        repo, db = _repo(d), d / "weave.db"
        ej = ejecutor.Ejecutor(db, hermes=FALSO)

        class M(servidor.Manejador):
            ruta_db = db
            ejecutor = ej
            despachador = cola.Despachador(ej, db)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), M)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{srv.server_address[1]}"
        st, p = self.pedir("POST", "/api/proyectos", {"ruta": str(repo), "comando_tests": "python -c \"print('ok')\""})
        st, a = self.pedir("POST", "/api/tareas", {"proyecto_id": p["id"], "texto": "Renombra; escribe uno", "en_cola": True})
        self.assertEqual((st, a["en_cola"]), (200, True))
        st, b = self.pedir("POST", "/api/tareas", {"proyecto_id": p["id"], "texto": "Renombra; escribe dos", "en_cola": True,
                                                   "presupuesto": {"vueltas": 4}})
        st, c = self.pedir("GET", "/api/cola")
        self.assertEqual(st, 200, c)
        self.assertEqual([t["id"] for t in c["tareas"]], [a["id"], b["id"]])
        self.assertEqual((c["tareas"][1]["tope_vueltas"], c["tareas"][0]["rango"]), (4, None))
        self.assertEqual((c["estimacion"]["tareas"], c["estimacion"]["sin_historial"]), (2, 2))
        self.assertIn("no se puede estimar", c["texto"])
        self.assertEqual(c["ajustes"], {"a_la_vez": 1, "esperar_valle": True})
        st, t = self.pedir("GET", f"/api/tareas/{a['id']}")
        self.assertEqual((t["estado"], t["trabajando"]), ("en_cola", False))
        st, e = self.pedir("POST", f"/api/tareas/{a['id']}/mensaje", {"texto": "sigue"})
        self.assertEqual(st, 400, e)
        st, r = self.pedir("POST", f"/api/tareas/{a['id']}/lanzar", {})
        self.assertEqual(st, 200, r)
        self.esperar(a["id"])
        st, e = self.pedir("POST", f"/api/tareas/{a['id']}/lanzar", {})
        self.assertEqual(st, 400)
        st, r = self.pedir("POST", f"/api/tareas/{b['id']}/descartar", {})      # una tarea en cola se puede descartar
        self.assertEqual(st, 200, r)
        st, c = self.pedir("GET", "/api/cola")
        self.assertEqual(c["tareas"], [])
        st, e = self.pedir("POST", "/api/enrutar", {"proyecto_id": p["id"], "texto": "Renombra x"})
        self.assertIn("hora_pico", e)


class TestClienteCola(unittest.TestCase):
    HTML = Path(ejecutor.__file__).parent / "vista" / "panel.html"

    def test_el_cliente_tiene_la_cola(self):
        t = self.HTML.read_text(encoding="utf-8")
        for trozo in ("'/cola':v=>cmdCola(v)", "en_cola:true", "v==='cola'?await vistaCola()", "else if(h==='#/cola')",
                      "B('y','lanzar ya')", "`/api/tareas/${tt.id}/lanzar`", 'id="aj-cv"', 'id="aj-cp"',
                      "cola:{esperar_valle:ev.target.checked}", "nunca una cifra"):
            with self.subTest(trozo=trozo):
                self.assertIn(trozo, t)

    @unittest.skipUnless(shutil.which("node"), "sin node")
    def test_el_rango_nunca_es_una_cifra(self):
        import json
        import subprocess
        t = self.HTML.read_text(encoding="utf-8")
        bloque = t[t.index("/*cola:ini*/"):t.index("/*cola:fin*/")]
        codigo = ("const usd=x=>'$'+x.toFixed(2),esc=x=>String(x);\n" + bloque + "\nconsole.log(JSON.stringify(["
                  "textoRango({bajo:0.4,tipico:0.6,alto:1.52}),textoRango(null),"
                  "filaCola({id:7,titulo:'t',proyecto:'p',modelo:'m',esfuerzo:'low',rango:null,retenida:'hora pico'},1)]))")
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "c.js").write_text(codigo, encoding="utf-8")
            r = subprocess.run([shutil.which("node"), str(Path(d) / "c.js")], capture_output=True, text=True,
                               encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        rango, sin, fila = json.loads(r.stdout)
        self.assertEqual((rango, sin), ("$0.40 – $1.52 · típico $0.60", "sin historial"))
        self.assertIn('data-ya="7"', fila)
        self.assertIn("hora pico", fila)


if __name__ == "__main__":
    unittest.main()
