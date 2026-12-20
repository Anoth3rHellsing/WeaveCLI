"""Vuelta viva y parada de verdad (weave/vida.py), con un state.db de Hermes de mentira."""

import os
import shutil
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from weave import ejecutor, ramas, registro, tareas, vida
from tests.test_ejecutor import FALSO
from tests.test_ramas import _repo

EPOCA = 11


def state_db(ruta, admisiones=()):
    """Un state.db con las dos tablas de Hermes 0.23 que mira vida.vuelta_viva.
    admisiones: (sesion, status, owner_epoch)"""
    con = sqlite3.connect(ruta)
    con.executescript("""
        CREATE TABLE IF NOT EXISTS runtime_epoch (singleton INTEGER, epoch INTEGER, instance_id TEXT);
        CREATE TABLE IF NOT EXISTS session_admissions (seq INTEGER PRIMARY KEY, admission_id TEXT,
            target_session_id TEXT, status TEXT, outcome TEXT, owner_epoch INTEGER, generation INTEGER);
        DELETE FROM runtime_epoch; DELETE FROM session_admissions;""")
    con.execute("INSERT INTO runtime_epoch VALUES (1, ?, 'x')", (EPOCA,))
    con.executemany("INSERT INTO session_admissions (admission_id, target_session_id, status, owner_epoch, generation) "
                    "VALUES ('adm-' || ?1, ?1, ?2, ?3, 1)", admisiones)
    con.commit()
    con.close()
    return ruta


class TestVida(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.db = self.dir / "weave.db"

    def test_vuelta_viva(self):
        s = state_db(self.dir / "state.db", [("en-curso", "started", EPOCA), ("en-cola", "queued", None),
                                             ("acabada", "terminal", EPOCA), ("de-otro-gateway", "started", EPOCA - 1)])
        self.assertIs(vida.vuelta_viva("en-curso", s), True)
        self.assertIs(vida.vuelta_viva("en-cola", s), True)
        self.assertIs(vida.vuelta_viva("acabada", s), False)
        self.assertIs(vida.vuelta_viva("de-otro-gateway", s), False)  # ese gateway ya no existe
        self.assertIs(vida.vuelta_viva("desconocida", s), False)
        self.assertIs(vida.vuelta_viva("", s), False)
        self.assertIsNone(vida.vuelta_viva("en-curso", self.dir / "no-existe.db"))  # no se sabe: no bloquea
        otra = self.dir / "otro-esquema.db"
        sqlite3.connect(otra).close()
        self.assertIsNone(vida.vuelta_viva("en-curso", otra))

    def test_esperar_fin(self):
        s = state_db(self.dir / "state.db", [("s", "started", EPOCA)])
        t0 = time.monotonic()
        self.assertFalse(vida.esperar_fin("s", 0.6, s, paso=0.2))
        self.assertGreaterEqual(time.monotonic() - t0, 0.6)
        state_db(s, [("s", "terminal", EPOCA)])
        self.assertTrue(vida.esperar_fin("s", 5, s, paso=0.2))

    def test_marca_de_parada(self):
        self.assertFalse(vida.parada("s1", self.db))  # ni existe la base: no bloquea
        vida.marcar_parada("s1", self.db, "usuario")
        vida.marcar_parada("s1", self.db, "otra vez")  # repetir no rompe
        self.assertTrue(vida.parada("s1", self.db))
        self.assertFalse(vida.parada("s2", self.db))
        vida.quitar_parada("s1", self.db)
        self.assertFalse(vida.parada("s1", self.db))
        vida.marcar_parada("", self.db)  # sin sesión: nada
        vida.quitar_parada(None, self.db)

    def test_la_parada_se_lee_aunque_la_ruta_lleve_caracteres_de_url(self):
        # «#», «?» o «%» en la carpeta rompían la URI de solo lectura: la parada no se veía y el
        # plugin dejaba seguir a las herramientas de una tarea parada.
        for nombre in ("mis #proyectos", "100% mío", "qué?"):
            db = self.dir / nombre / "weave.db"
            db.parent.mkdir()
            vida.marcar_parada("s1", db, "usuario")
            self.assertTrue(vida.parada("s1", db), nombre)
            self.assertFalse(vida.parada("s2", db), nombre)

    def test_el_plugin_bloquea_todas_las_herramientas_de_una_sesion_parada(self):
        from weave import hermes_plugin
        vida.marcar_parada("parada", self.db)
        with mock.patch.object(registro, "RUTA_DB", self.db), \
                mock.patch.dict(hermes_plugin._carpetas, {"parada": None, "libre": None}):
            for herramienta in ("write_file", "terminal", "read_file", "browser_exec"):
                r = hermes_plugin._on_pre_tool_call(tool_name=herramienta, args={"x": 1}, session_id="parada")
                self.assertEqual(r, {"action": "block", "message": vida.MENSAJE_PARADA}, herramienta)
            self.assertIsNone(hermes_plugin._on_pre_tool_call(tool_name="write_file", args={}, session_id="libre"))


class TestDesconexion(unittest.TestCase):
    """Caso real (tarea 8): el cliente perdió al gateway, Weave dio la vuelta por muerta y
    una segunda sesión escribió en la misma carpeta mientras la primera seguía gastando."""

    SID = "local-falsa-huerfana"

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.repo = _repo(self.dir)
        self.db = self.dir / "weave.db"
        self.state = state_db(self.dir / "state.db", [(self.SID, "started", EPOCA)])  # sigue viva en el gateway
        self.ej = ejecutor.Ejecutor(self.db, hermes=FALSO, state_db=self.state)
        con = tareas.conectar(self.db)
        self.pid = tareas.alta_proyecto(con, self.repo, "python -c \"print('ok')\"")["id"]
        con.close()
        entorno = mock.patch.dict(os.environ, {"HERMES_FALSO_SID": self.SID,
                                               "HERMES_FALSO_ESTADO": str(self.dir / "falso.json")})
        entorno.start()
        self.addCleanup(entorno.stop)

    def t(self, tid):
        con = tareas.conectar(self.db)
        try:
            return tareas.tarea(con, tid), tareas.eventos(con, tid)
        finally:
            con.close()

    def test_la_desconexion_para_la_vuelta_y_no_deja_dos_agentes(self):
        with mock.patch.object(ejecutor, "ESPERA_FIN", 1.0):
            tid = self.ej.nueva(self.pid, "haz algo y desconecta", esperar=True)
        t, ev = self.t(tid)
        self.assertEqual(t["estado"], "parada")
        self.assertIn("Se perdió la conexión", t["error"])
        self.assertEqual(t["sesion_id"], self.SID)
        self.assertTrue(vida.parada(self.SID, self.db))  # el plugin ya le bloquea las herramientas
        textos = " ".join(e["texto"] or "" for e in ev)
        self.assertIn("Gateway disconnected", textos)
        self.assertIn("sigue viva dentro de Hermes", textos)
        # lo que llevaba hecho quedó guardado en la rama
        self.assertIn("a-medias.txt", ramas.git("ls-tree", "-r", "--name-only", t["rama"], cwd=self.repo).stdout)
        # mientras siga viva, ni continuar ni escalar: nunca dos agentes en la misma carpeta
        for orden in (lambda: self.ej.continuar(tid, "escribe dos", esperar=True),
                      lambda: self.ej.escalar(tid, "opus", texto="escribe dos", esperar=True)):
            with mock.patch.object(ejecutor, "ESPERA_CORTE", 0.6), self.assertRaises(ValueError) as e:
                orden()
            self.assertIn("seguía viva dentro de Hermes", str(e.exception))
        t, ev2 = self.t(tid)
        self.assertEqual((t["estado"], t["modelo"], len(ev2)), ("parada", "claude-sonnet-5-5", len(ev)))

        # cuando el gateway acepta el corte, la vuelta termina y la orden nueva pasa sin esperar más
        def corte(sesion, hermes, state):
            state_db(self.state, [(self.SID, "terminal", EPOCA)])
            return True, "1 vuelta(s) interrumpida(s)"

        with mock.patch.object(ejecutor._cortar, "cortar", side_effect=corte) as pedido:
            self.ej.continuar(tid, "ahora escribe dos", esperar=True)
        pedido.assert_called_once_with(self.SID, self.ej.hermes, self.state)
        t, _ = self.t(tid)
        self.assertEqual(t["estado"], "lista", t["error"])
        self.assertFalse(vida.parada(self.SID, self.db))
        ramas.descartar(self.repo, t["worktree"], t["rama"])

    def test_parar_marca_la_sesion_y_tambien_una_huerfana(self):
        state_db(self.state, [])  # nada vivo todavía
        tid = self.ej.nueva(self.pid, "duerme un rato")
        for _ in range(150):
            if self.t(tid)[0]["sesion_id"]:
                break
            time.sleep(.1)
        self.assertTrue(self.ej.parar(tid))
        for _ in range(150):
            if self.t(tid)[0]["estado"] not in tareas.ABIERTAS:
                break
            time.sleep(.1)
        t, _ = self.t(tid)
        self.assertEqual((t["estado"], t["error"]), ("parada", "Parada por el usuario."))
        self.assertTrue(vida.parada(self.SID, self.db))  # matar el cliente no basta: se corta en Hermes
        # sin vuelta de Weave pero con la sesión viva en el gateway: parar también la corta
        vida.quitar_parada(self.SID, self.db)
        self.assertFalse(self.ej.parar(tid))  # nada que parar
        state_db(self.state, [(self.SID, "started", EPOCA)])
        self.assertTrue(self.ej.parar(tid))
        self.assertTrue(vida.parada(self.SID, self.db))
        state_db(self.state, [])
        self.ej.continuar(tid, "escribe tres", esperar=True)  # la orden de parar no quedó pendiente
        self.assertEqual(self.t(tid)[0]["estado"], "lista")
        ramas.descartar(self.repo, t["worktree"], t["rama"])


if __name__ == "__main__":
    unittest.main()
