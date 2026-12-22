"""Tareas y ejecutor con un Hermes falso (sin gastar en modelos)."""

import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from weave import ejecutor, ramas, tareas
from tests.test_ramas import _repo

FALSO = [sys.executable, str(Path(__file__).with_name("hermes_falso.py"))]


class TestInterpretar(unittest.TestCase):
    def test_lineas(self):
        self.assertEqual(ejecutor.interpretar("Session: local-abc\n"), ("sesion", "local-abc", None))
        self.assertEqual(ejecutor.interpretar('{"type": "text", "text": "ho"}'), ("texto", "ho", None))
        t, n, d = ejecutor.interpretar('{"type": "tool_use", "name": "terminal", "input": {"command": "ls"}}')
        self.assertEqual((t, n, d["input"]), ("herramienta", "terminal", {"command": "ls"}))
        t, _, d = ejecutor.interpretar('{"type": "result", "session_id": "s", "exit_code": 0, "text": "x"}')
        self.assertEqual((t, d["session_id"]), ("fin", "s"))
        self.assertIsNone(ejecutor.interpretar("   \n"))
        self.assertEqual(ejecutor.interpretar("aviso suelto")[0], "sistema")

    def test_eleccion_de_weave_y_manual(self):
        e = ejecutor.elegir_modelo("Renombra la función x", sensible=False)
        self.assertEqual((e["clase"], e["modelo"], e["origen"]), ("mecanica", "deepseek-v4-pro", "weave"))
        e = ejecutor.elegir_modelo("Renombra la función x", sensible=True)
        self.assertEqual(e["proveedor"], "anthropic")
        with self.assertRaises(ValueError):
            ejecutor.elegir_modelo("x", sensible=True, manual={"modelo": "deepseek-flash"})
        e = ejecutor.elegir_modelo("x", sensible=False, manual={"modelo": "claude-haiku-5-5", "esfuerzo": "low"})
        self.assertEqual((e["proveedor"], e["origen"]), ("anthropic", "manual"))

    def test_la_nota_de_rama_no_cambia_la_clase(self):
        from weave import enrutado
        e = enrutado.leer()
        nota = ejecutor.nota_rama("weave/t1", "main", "app")
        self.assertEqual(enrutado.clasificar(e, nota), ("principal", "por defecto"))
        self.assertEqual(enrutado.clasificar(e, nota + "Renombra la función x")[0], "mecanica")
        self.assertIn("No hagas commit, push ni merge", nota)
        self.assertIn("write_file, patch", nota)  # los archivos, con sus herramientas
        self.assertIn("python -c", nota)          # lo que Hermes bloquea en este modo

    def test_comando(self):
        t = {"proveedor": "deepseek", "modelo": "deepseek-flash", "esfuerzo": "low", "sesion_id": None}
        c = ejecutor.comando(t, "p.md", "hermes")
        self.assertEqual(c[:4], ["hermes", "chat", "--query-file", "p.md"])
        self.assertNotIn("--resume", c)
        self.assertIn("--resume", ejecutor.comando(dict(t, sesion_id="s1"), "p.md", ["py", "f"]))
        self.assertNotIn("-t", c)  # una tarea de código lleva todas las herramientas
        self.assertNotIn("-t", ejecutor.comando(dict(t, tipo=None), "p.md", "hermes"))
        ch = ejecutor.comando(dict(t, tipo="chat"), "p.md", "hermes")
        self.assertEqual(ch[-3:], ["-t", "todo", "--ignore-rules"])  # chat: sin herramientas ni reglas
        ch = ejecutor.comando(dict(t, tipo="chat", sesion_id="s1"), "p.md", "hermes")
        self.assertNotIn("-t", ch)  # al retomar no se repiten: el gateway ya las tiene congeladas
        self.assertIn("--resume", ch)


class TestEjecutor(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.repo = _repo(self.dir)
        self.db = self.dir / "weave.db"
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

    def test_tarea_completa_en_su_rama(self):
        tid = self.ej.nueva(self.pid, "Por favor escribe informe", esperar=True)
        t, ev = self.t(tid)
        self.assertEqual(t["estado"], "lista", ev)
        self.assertEqual(t["rama"], f"weave/t{tid}")
        self.assertTrue(t["sesion_id"].startswith("local-falsa"))
        self.assertTrue(t["ultimo_commit"])
        tipos = [e["tipo"] for e in ev]
        self.assertEqual(tipos[0], "usuario")
        self.assertIn("herramienta", tipos)
        self.assertIn("fin", tipos)
        texto = "".join(e["texto"] for e in ev if e["tipo"] == "texto")
        self.assertEqual(texto, "Listo: ñandú y tildes.")  # trozos juntados y UTF-8 intacto
        # el trabajo está en la rama, no en main
        self.assertTrue((Path(t["worktree"]) / "informe.txt").exists())
        self.assertFalse((self.repo / "informe.txt").exists())
        # el commit de la vuelta lleva el resumen del agente, no solo el título del encargo
        log = ramas.git("log", "-1", "--format=%B", t["rama"], cwd=self.repo).stdout.strip()
        self.assertEqual(log.splitlines()[0], f"Weave t{tid}: Listo: ñandú y tildes.")
        self.assertTrue(log.endswith("Encargo: Por favor escribe informe"))
        ok, _ = ramas.fusionar(self.repo, t["rama"], t["base"], "merge")
        self.assertTrue(ok)
        self.assertTrue((self.repo / "informe.txt").exists())
        ramas.descartar(self.repo, t["worktree"], t["rama"])

    def test_fallo_al_guardar_no_pierde_la_vuelta(self):
        # Caso real (tarea 8): git no podía guardar, la vuelta quedaba en error y cada
        # «continúa» pagaba otra vuelta del modelo para chocar con lo mismo.
        with mock.patch.object(ramas, "_guardar", side_effect=ramas.ErrorGit("git add -A …: fatal: sin sitio")):
            tid = self.ej.nueva(self.pid, "escribe informe", esperar=True)
        t, ev = self.t(tid)
        self.assertEqual(t["estado"], "error")
        self.assertIn("pulsa [G]", t["error"])
        self.assertIn("sin sitio", t["error"])
        self.assertIsNone(t["ultimo_commit"])
        self.assertTrue((Path(t["worktree"]) / "informe.txt").exists())  # el trabajo sigue ahí
        # se guarda después sin modelo: este ejecutor no tiene ningún Hermes que llamar
        sin_hermes = ejecutor.Ejecutor(self.db, hermes=["no-existe-este-hermes"])
        r = sin_hermes.guardar_pendiente(tid)
        self.assertTrue(r["commit"])
        self.assertEqual((r["estado"], r["tests_ok"]), ("lista", 1))
        t, ev = self.t(tid)
        self.assertIsNone(t["error"])
        self.assertIn("informe.txt", ramas.git("ls-tree", "-r", "--name-only", t["rama"], cwd=self.repo).stdout)
        self.assertEqual([e["tipo"] for e in ev].count("usuario"), 1)  # ni una vuelta más
        log = ramas.git("log", "-1", "--format=%s", t["rama"], cwd=self.repo).stdout
        self.assertIn("Listo: ñandú y tildes.", log)  # el commit lleva el resumen de aquella vuelta
        self.assertIsNone(sin_hermes.guardar_pendiente(tid)["commit"])  # repetirlo no rompe nada
        with self.assertRaises(ValueError):
            sin_hermes.guardar_pendiente(99999)
        ramas.descartar(self.repo, t["worktree"], t["rama"])

    def test_mientras_corren_los_tests_no_entra_otra_orden(self):
        # la vuelta ya está «lista», pero sus tests siguen usando la carpeta
        dentro, sigue = threading.Event(), threading.Event()

        def lentos(ruta, comando, timeout=600):
            dentro.set()
            sigue.wait(20)
            return True, "ok"

        with mock.patch.object(ramas, "correr_tests", side_effect=lentos), mock.patch.object(ejecutor, "ESPERA_HILO", 0.1):
            tid = self.ej.nueva(self.pid, "escribe uno")
            hilo = self.ej.hilos[tid]
            try:
                self.assertTrue(dentro.wait(20))
                self.assertEqual(self.t(tid)[0]["estado"], "lista")
                with self.assertRaisesRegex(ValueError, "corriendo los tests"):
                    self.ej.continuar(tid, "escribe dos")
            finally:
                sigue.set()
                hilo.join(20)
            # guardar sin modelo también corre los tests en la carpeta
            dentro.clear()
            sigue.clear()
            g = threading.Thread(target=self.ej.guardar_pendiente, args=(tid,))
            g.start()
            try:
                self.assertTrue(dentro.wait(20))
                with self.assertRaises(ValueError):
                    self.ej.continuar(tid, "escribe dos")
            finally:
                sigue.set()
                g.join(20)
        self.assertFalse(self.ej.trabajando(tid))
        self.ej.continuar(tid, "escribe dos", esperar=True)   # y al acabar, sigue como siempre
        self.assertEqual(self.t(tid)[0]["estado"], "lista")

    def test_dos_ordenes_a_la_vez_lanzan_una_sola_vuelta(self):
        tid = self.ej.nueva(self.pid, "escribe uno", esperar=True)
        juntos, fallos = threading.Barrier(2), []

        def libre(t):   # los dos han leído ya la tarea «lista» cuando intentan tomarla
            juntos.wait(20)

        def mandar():
            try:
                self.ej.continuar(tid, "escribe dos", esperar=True)
            except ValueError as e:
                fallos.append(str(e))

        with mock.patch.object(self.ej, "_exigir_sesiones_libres", side_effect=libre):
            hilos = [threading.Thread(target=mandar) for _ in range(2)]
            for h in hilos:
                h.start()
            for h in hilos:
                h.join(30)
        self.assertEqual(len(fallos), 1, fallos)
        t, ev = self.t(tid)
        self.assertEqual(t["vueltas"], 2)
        self.assertEqual(sum(1 for e in ev if e["tipo"] == "usuario"), 2)

    def test_si_la_primera_vuelta_no_abre_sesion_la_siguiente_lleva_el_encargo(self):
        self.ej.hermes = ["no-existe-este-hermes"]
        tid = self.ej.nueva(self.pid, "Por favor escribe informe", esperar=True)
        t, _ = self.t(tid)
        self.assertEqual((t["estado"], t["sesion_id"]), ("error", None))
        self.ej.hermes = FALSO
        self.ej.continuar(tid, "continúa", esperar=True)
        t, ev = self.t(tid)
        self.assertEqual(t["estado"], "lista", ev)
        self.assertTrue((Path(t["worktree"]) / "informe.txt").exists())   # el modelo supo qué se pedía

    def test_candado_viejo_se_avisa_en_la_tarea(self):
        tid = self.ej.nueva(self.pid, "escribe uno", esperar=True)
        t, _ = self.t(tid)
        candado = Path(ramas.git("rev-parse", "--absolute-git-dir", cwd=t["worktree"]).stdout.strip()) / "index.lock"
        candado.write_bytes(b"")
        os.utime(candado, (time.time() - 3600, time.time() - 3600))
        self.ej.continuar(tid, "ahora escribe dos", esperar=True)
        t, ev = self.t(tid)
        self.assertEqual(t["estado"], "lista", t["error"])
        self.assertTrue(any("candado de git viejo" in (e["texto"] or "") for e in ev))
        ramas.descartar(self.repo, t["worktree"], t["rama"])

    def test_mensaje_commit(self):
        m = ejecutor.mensaje_commit(6, "Teclados", "## Hecho\n\n- **Arreglé** el `apply` del teclado\n1. Tests: 32\n")
        self.assertEqual(m, "Weave t6: Hecho\n\nArreglé el apply del teclado\nTests: 32\n\nEncargo: Teclados")
        self.assertEqual(ejecutor.mensaje_commit(6, "Teclados", None), "Weave t6: Teclados")
        self.assertEqual(ejecutor.mensaje_commit(6, "Teclados", " \n "), "Weave t6: Teclados")
        largo = ejecutor.mensaje_commit(6, "T", "palabra " * 40 + "\n" + "x" * 4000)
        asunto, cuerpo = largo.split("\n\n")[0], largo.split("\n\n")[1]
        self.assertLessEqual(len(asunto), ejecutor.MAX_ASUNTO)
        self.assertTrue(asunto.endswith("…"))
        self.assertLessEqual(len(cuerpo), ejecutor.MAX_CUERPO_COMMIT + 2)

    def test_continuar_usa_la_misma_sesion(self):
        tid = self.ej.nueva(self.pid, "escribe uno", esperar=True)
        sid = self.t(tid)[0]["sesion_id"]
        self.ej.continuar(tid, "ahora escribe dos", esperar=True)
        t, ev = self.t(tid)
        self.assertEqual((t["estado"], t["sesion_id"], t["vueltas"]), ("lista", sid, 2))
        self.assertEqual([e["texto"] for e in ev if e["tipo"] == "usuario"], ["escribe uno", "ahora escribe dos"])
        self.assertEqual(len(ramas.commits(self.repo, t["rama"], t["base"])), 2)
        ramas.descartar(self.repo, t["worktree"], t["rama"])

    def test_el_hermes_falso_rechaza_retomar_con_otro_modelo(self):
        # salvaguarda: si Weave volviera a mandar -m distinto con --resume, esto lo cazaría
        tid = self.ej.nueva(self.pid, "Encuentra el archivo y escribe uno", esperar=True)
        con = tareas.conectar(self.db)
        tareas.actualizar(con, tid, modelo="claude-opus-5-5")  # sin pasar por escalar
        con.close()
        self.ej.continuar(tid, "escribe dos", esperar=True)
        t, ev = self.t(tid)
        self.assertEqual(t["estado"], "error")
        self.assertTrue(any("creation overrides are unsupported on resume" in (e["texto"] or "") for e in ev))
        ramas.descartar(self.repo, t["worktree"], t["rama"])

    def test_escalar_abre_sesion_nueva_con_relevo(self):
        tid = self.ej.nueva(self.pid, "Encuentra el archivo y escribe uno", esperar=True)
        t, _ = self.t(tid)
        self.assertEqual((t["modelo"], t["esfuerzo"]), ("claude-haiku-5-5", "low"))
        sid_vieja = t["sesion_id"]
        antes, despues = self.ej.escalar(tid, "opus", texto="ahora escribe dos", esperar=True)
        self.assertEqual((antes, despues), ("claude-haiku-5-5 · low", "claude-opus-5-5 · medium"))
        t, ev = self.t(tid)
        self.assertEqual((t["modelo"], t["proveedor"], t["eleccion"], t["estado"], t["relevo"]),
                         ("claude-opus-5-5", "anthropic", "escalada", "lista", 0))
        self.assertNotEqual(t["sesion_id"], sid_vieja)  # sesión nueva
        self.assertEqual(tareas.sesiones(t), [sid_vieja, t["sesion_id"]])  # el coste cuenta las dos
        textos = [e["texto"] or "" for e in ev]
        self.assertTrue(any(x.startswith("Escalada: claude-haiku-5-5 · low → claude-opus-5-5 · medium") for x in textos))
        self.assertIn("init · claude-opus-5-5", textos)
        self.assertTrue(any("[recibí el relevo]" in x for x in textos))  # le llegó el relevo
        self.assertTrue((Path(t["worktree"]) / "dos.txt").exists())
        # y una vuelta más, ya sin relevo, retoma la sesión de Opus sin error
        self.ej.continuar(tid, "escribe tres", esperar=True)
        t, _ = self.t(tid)
        self.assertEqual(t["estado"], "lista")
        with self.assertRaises(ValueError):
            self.ej.escalar(tid, "gpt")
        ramas.descartar(self.repo, t["worktree"], t["rama"])

    def _proyecto_sin_tests(self):
        con = tareas.conectar(self.db)
        repo2 = _repo(Path(tempfile.mkdtemp(dir=self.dir)))
        pid = tareas.alta_proyecto(con, repo2)["id"]  # sin comando de tests
        con.close()
        return pid, repo2

    def test_sin_tests_weave_los_pide_y_los_corre(self):
        pid, repo2 = self._proyecto_sin_tests()
        tid = self.ej.nueva(pid, "escribe hola", esperar=True)
        t, ev = self.t(tid)
        textos = [e["texto"] or "" for e in ev]
        self.assertTrue(any(x.startswith("(Weave) No encuentro tests") for x in textos))  # se los pidió
        pedido = next(e for e in ev if (e["texto"] or "").startswith("(Weave)"))
        self.assertTrue(pedido["datos"]["automatico"])
        self.assertEqual((t["estado"], t["tests_ok"], t["vueltas"]), ("lista", 1, 2))
        self.assertTrue(any("Comando de tests detectado" in x for x in textos))
        con = tareas.conectar(self.db)
        self.assertEqual(tareas.proyecto(con, pid)["comando_tests"], "python -m unittest discover -s tests -t .")
        con.close()
        ramas.descartar(repo2, t["worktree"], t["rama"])

    def test_tests_en_rojo_se_piden_arreglar_una_vez(self):
        pid, repo2 = self._proyecto_sin_tests()
        tid = self.ej.nueva(pid, "rompe tests por favor", esperar=True)
        t, ev = self.t(tid)
        textos = [e["texto"] or "" for e in ev]
        self.assertTrue(any(x.startswith("Tests en rojo") for x in textos))
        self.assertTrue(any(x.startswith("(Weave) Los tests están en rojo") for x in textos))
        self.assertEqual((t["tests_ok"], t["vueltas"]), (1, 2))  # el agente los arregló en la vuelta automática
        self.assertEqual(sum(1 for x in textos if x.startswith("(Weave)")), 1)  # una sola vez
        ramas.descartar(repo2, t["worktree"], t["rama"])

    def test_vuelta_que_muere_al_arrancar_queda_en_error(self):
        tid = self.ej.nueva(self.pid, "escribe uno", esperar=True)
        original = self.ej._vuelta_con
        self.ej._vuelta_con = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("database is locked"))
        try:
            self.ej.continuar(tid, "otra", esperar=True)
        finally:
            self.ej._vuelta_con = original
        t, ev = self.t(tid)
        self.assertEqual(t["estado"], "error")
        self.assertIn("database is locked", t["error"])
        self.assertFalse(self.ej.trabajando(tid))
        ramas.descartar(self.repo, t["worktree"], t["rama"])

    def test_texto_del_relevo(self):
        tid = self.ej.nueva(self.pid, "escribe informe", esperar=True)
        con = tareas.conectar(self.db)
        tareas.evento(con, tid, "usuario", "el mensaje nuevo")
        t = tareas.tarea(con, tid)
        r = ejecutor.texto_relevo(con, t, "el mensaje nuevo")
        con.close()
        self.assertIn("Encargo original del usuario, entero:\nescribe informe", r)
        self.assertIn("[respuesta del modelo anterior]\nListo: ñandú y tildes.", r)
        self.assertIn("informe.txt", r)  # archivos de la rama
        self.assertTrue(r.endswith("Mensaje nuevo del usuario:\nel mensaje nuevo"))
        self.assertEqual(r.count("el mensaje nuevo"), 1)  # no se repite en el historial
        ramas.descartar(self.repo, t["worktree"], t["rama"])

    def test_el_relevo_lleva_el_encargo_entero(self):
        # Caso real (tarea 8): la especificación del módulo llegó cortada a 2.000 caracteres.
        encargo = "escribe informe\n" + "\n".join(f"Sección {i}: " + "detalle " * 60 for i in range(1, 21))
        self.assertGreater(len(encargo), 9000)
        tid = self.ej.nueva(self.pid, encargo, esperar=True)
        con = tareas.conectar(self.db)
        for i in range(8):  # mucha conversación después: se recorta ella, no el encargo
            tareas.evento(con, tid, "usuario", f"mensaje {i} " + "x" * 3000)
        tareas.evento(con, tid, "usuario", "el último")
        t = tareas.tarea(con, tid)
        r = ejecutor.texto_relevo(con, t, "el último")
        con.close()
        self.assertTrue(encargo.strip() in r, "el encargo no va entero en el relevo")
        self.assertIn("Sección 20:", r)
        self.assertIn("recortado", r)  # lo más antiguo de la conversación
        self.assertLess(len(r), len(encargo) + ejecutor.MAX_RELEVO + 2000)
        ramas.descartar(self.repo, t["worktree"], t["rama"])

    def test_error_y_tarea_cerrada(self):
        tid = self.ej.nueva(self.pid, "esto falla", esperar=True)
        t, ev = self.t(tid)
        self.assertEqual(t["estado"], "error")
        self.assertIn("código 1", t["error"])
        con = tareas.conectar(self.db)
        tareas.actualizar(con, tid, estado="fusionada")
        con.close()
        with self.assertRaises(ValueError):
            self.ej.continuar(tid, "otra")
        ramas.descartar(self.repo, t["worktree"], t["rama"])

    def test_parar(self):
        tid = self.ej.nueva(self.pid, "duerme un rato")
        for _ in range(100):
            if self.ej.trabajando(tid):
                break
            time.sleep(.1)
        self.assertTrue(self.ej.parar(tid))
        for _ in range(100):
            if self.t(tid)[0]["estado"] not in tareas.ABIERTAS:
                break
            time.sleep(.1)
        t, _ = self.t(tid)
        self.assertEqual(t["estado"], "parada")
        self.assertEqual(t["error"], "Parada por el usuario.")
        ramas.descartar(self.repo, t["worktree"], t["rama"])

    def test_no_se_continua_mientras_trabaja(self):
        tid = self.ej.nueva(self.pid, "duerme")
        for _ in range(100):
            if self.ej.trabajando(tid):
                break
            time.sleep(.1)
        with self.assertRaises(ValueError):
            self.ej.continuar(tid, "otra cosa")
        self.ej.parar(tid)
        for _ in range(100):
            if not self.ej.trabajando(tid) and self.t(tid)[0]["estado"] not in tareas.ABIERTAS:
                break
            time.sleep(.1)
        t = self.t(tid)[0]
        ramas.descartar(self.repo, t["worktree"], t["rama"])

    def test_coste_de_la_sesion(self):
        con = tareas.conectar(self.db)
        from weave import registro
        base = {"ts_utc": "2026", "proyecto": "p", "clase_tarea": "x", "proveedor": "deepseek", "modelo": "m"}
        registro.insertar(con, dict(base, sesion_id="S", coste_usd=.5, api_request_id="1"))
        registro.insertar(con, dict(base, sesion_id="hija", sesion_madre="S", coste_usd=.25, api_request_id="2"))
        registro.insertar(con, dict(base, sesion_id="S", coste_usd=None, api_request_id="3"))
        c = tareas.coste(con, "S")
        con.close()
        self.assertEqual((c["coste_usd"], c["llamadas"], c["sin_precio"]), (.75, 3, 1))


if __name__ == "__main__":
    unittest.main()
