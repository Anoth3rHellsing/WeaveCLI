"""Registro SQLite, proyecto por sesión y captura de eventos de Hermes."""

import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from weave import captura, precios, proyecto, registro

D = precios.leer()

# Evento real de post_api_request (24-11-2026), recortado.
EVENTO_DEEPSEEK = {
    "session_id": "local-21a1",
    "api_request_id": "local-21a1:t:api:1",
    "model": "deepseek-flash",
    "response_model": "deepseek-flash",
    "provider": "deepseek",
    "api_duration": 2.1059699058532715,
    "started_at": 1795542910.5177143,
    "ended_at": 1795542912.6236842,
    "finish_reason": "stop",
    "usage": {"input_tokens": 11602, "output_tokens": 2, "cache_read_tokens": 0,
              "cache_write_tokens": 0, "reasoning_tokens": 0, "request_count": 1,
              "cache_write_by_ttl": [], "prompt_tokens": 11602, "total_tokens": 11604},
}


class TestRegistro(unittest.TestCase):
    def setUp(self):
        self.con = registro.conectar(":memory:")

    def test_insertar_y_no_duplicar(self):
        f = captura.fila(EVENTO_DEEPSEEK, D, "weave")
        self.assertTrue(registro.insertar(self.con, f))
        self.assertFalse(registro.insertar(self.con, f))
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 1)

    def test_columna_desconocida(self):
        with self.assertRaises(KeyError):
            registro.insertar(self.con, {"ts_utc": "x", "inventada": 1})

    def test_gasto_por_proyecto_y_modelo(self):
        base = {"clase_tarea": "x", "proveedor": "deepseek", "modelo": "deepseek-flash"}
        filas = [
            dict(base, ts_utc="2026-11-24T10:00:00", proyecto="a", coste_usd=0.10,
                 tokens_entrada=100, tokens_salida=10, api_request_id="1"),
            dict(base, ts_utc="2026-11-24T11:00:00", proyecto="a", coste_usd=0.20,
                 tokens_entrada=200, tokens_cache_lect=50, tokens_salida=20, api_request_id="2"),
            dict(base, ts_utc="2026-11-24T12:00:00", proyecto="b", coste_usd=None,
                 tokens_entrada=1, api_request_id="3"),
            dict(base, ts_utc="2026-11-23T23:59:59", proyecto="a", coste_usd=9.0,
                 api_request_id="4"),  # ayer: fuera del rango
        ]
        for f in filas:
            registro.insertar(self.con, f)
        res = {r["proyecto"]: r for r in registro.gasto(self.con, "2026-11-24", "2026-11-25")}
        self.assertEqual(set(res), {"a", "b"})
        self.assertAlmostEqual(res["a"]["coste_usd"], 0.30)
        self.assertEqual(res["a"]["llamadas"], 2)
        self.assertEqual(res["a"]["tokens_entrada"], 350)
        self.assertEqual(res["b"]["sin_precio"], 1)
        dias = registro.gasto_por_dia(self.con, "2026-11-24", "2026-11-25")
        todo = registro.gasto(self.con, "2026-11-24", "2026-11-25")
        self.assertTrue(all(r["dia"] for r in dias))
        self.assertAlmostEqual(sum(r["coste_usd"] or 0 for r in dias), sum(r["coste_usd"] or 0 for r in todo))
        self.assertEqual(sum(r["llamadas"] for r in dias), sum(r["llamadas"] for r in todo))
        total, n = registro.gasto_proveedor(self.con, "deepseek", "2026-11-24", "2026-11-25")
        self.assertAlmostEqual(total, 0.30)
        self.assertEqual(n, 3)

    def test_saldos(self):
        registro.guardar_saldo(self.con, "2026-11-24T10:00:00", "deepseek", "USD", 10.0)
        registro.guardar_saldo(self.con, "2026-11-24T12:00:00", "deepseek", "USD", 9.5)
        self.assertEqual(tuple(registro.ultimo_saldo(self.con, "deepseek", "USD")),
                         ("2026-11-24T12:00:00", 9.5))
        self.assertIsNone(registro.ultimo_saldo(self.con, "deepseek", "CNY"))

    def test_base_del_cuadre_es_la_primera_tras_la_recarga(self):
        for ts, total in [("18:15", 0.87), ("19:25", 5.87), ("19:31", 5.82), ("19:33", 5.78)]:
            registro.guardar_saldo(self.con, f"2026-11-24T{ts}", "deepseek", "USD", total)
        base = registro.base_cuadre(self.con, "deepseek", "USD")
        self.assertEqual(tuple(base), ("2026-11-24T19:25", 5.87))
        self.assertIsNone(registro.base_cuadre(self.con, "deepseek", "CNY"))


class TestCapturaYProyecto(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.state = self.dir / "state.db"
        con = sqlite3.connect(self.state)
        con.execute("CREATE TABLE sessions (id TEXT, cwd TEXT, git_repo_root TEXT)")
        self.repo = self.dir / "mi-repo"
        (self.repo / "sub").mkdir(parents=True)
        con.executemany("INSERT INTO sessions VALUES (?, ?, ?)", [
            ("local-21a1", str(self.repo / "sub"), str(self.repo)),
            ("sin-git", str(self.dir / "suelto"), None),
        ])
        con.commit()
        con.close()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_fila_desde_evento_real(self):
        f = captura.fila(EVENTO_DEEPSEEK, D, "weave", version_hermes="0.23.4")
        self.assertEqual(f["proveedor"], "deepseek")
        self.assertEqual(f["tokens_entrada"], 11602)
        self.assertAlmostEqual(f["coste_usd"], 0.0017415)  # igual que Hermes
        self.assertEqual(f["hora_pico"], 0)
        self.assertEqual(f["ts_utc"][:19], "2026-11-24T17:55:12")
        self.assertEqual(f["clase_tarea"], "sin_clasificar")
        self.assertEqual(f["version_precios"], "2026-11-24")

    def test_proyecto_por_git_o_cwd(self):
        self.assertEqual(proyecto.carpeta_de_sesion("local-21a1", self.state), str(self.repo))
        self.assertEqual(proyecto.describir(proyecto.carpeta_de_sesion("sin-git", self.state)),
                         ("suelto", False))
        self.assertIsNone(proyecto.carpeta_de_sesion("no-existe", self.state))
        self.assertEqual(proyecto.describir(None), ("desconocido", False))

    def test_marca_sensible(self):
        self.assertEqual(proyecto.describir(str(self.repo)), ("mi-repo", False))
        (self.repo / ".weave-sensible").write_text("", encoding="utf-8")
        self.assertEqual(proyecto.describir(str(self.repo)), ("mi-repo", True))

    def test_migra_una_base_de_la_fase_1(self):
        db = self.dir / "vieja.db"
        con = sqlite3.connect(db)
        con.executescript(registro.ESQUEMA)  # el esquema de la fase 1, sin NUEVAS
        con.execute("INSERT INTO runs (ts_utc, proyecto, clase_tarea, proveedor, modelo) "
                    "VALUES ('2026-11-24', 'p', 'x', 'deepseek', 'deepseek-flash')")
        con.commit()
        con.close()
        con = registro.conectar(db)
        cols = {r[1] for r in con.execute("PRAGMA table_info(runs)")}
        self.assertLessEqual(set(registro.NUEVAS), cols)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 1)
        con.close()

    def test_clase_del_turno_y_sombra(self):
        db = self.dir / "weave.db"
        cap = captura.Capturador(ruta_db=db, state_db=self.state)
        evento = dict(EVENTO_DEEPSEEK, turn_id="t1")
        self.assertIsNone(cap.turno({"turn_id": "t1", "session_id": "local-21a1",
                                     "user_message": "Renombra la función calcular"}))
        cap.registrar(evento)
        con = registro.conectar(db)
        f = con.execute("SELECT clase_tarea, motivo_clase, eleccion_sombra, coste_sombra, "
                        "coste_usd, turno_id FROM runs").fetchone()
        con.close()
        self.assertEqual((f["clase_tarea"], f["motivo_clase"]), ("mecanica", "renombr*"))
        self.assertEqual(f["eleccion_sombra"], "deepseek-v4-pro/medium")
        # 11602 * 0.66 + 2 * 1.98 por millón, en valle
        self.assertAlmostEqual(f["coste_sombra"], (11602 * 0.66 + 2 * 1.98) / 1e6)
        self.assertEqual(f["turno_id"], "t1")

    def test_subagente_no_cuenta_como_tarea_aparte(self):
        db = self.dir / "weave.db"
        cap = captura.Capturador(ruta_db=db, state_db=self.state)
        cap.turno({"turn_id": "t-madre", "session_id": "local-21a1",
                   "user_message": "Usa un subagente para contar los tests"})
        cap.turno({"turn_id": "t-hija", "session_id": "hija", "parent_session_id": "local-21a1",
                   "user_message": "Cuenta los tests"})
        cap.registrar(dict(EVENTO_DEEPSEEK, turn_id="t-madre", api_request_id="m1"))
        cap.registrar(dict(EVENTO_DEEPSEEK, turn_id="t-hija", session_id="hija", api_request_id="h1"))
        con = registro.conectar(db)
        madres = [r[0] for r in con.execute("SELECT sesion_madre FROM runs ORDER BY id")]
        res = registro.sombra_por_clase(con, "2026")
        con.close()
        self.assertEqual(madres, [None, "local-21a1"])
        self.assertEqual(sum(r["tareas"] for r in res), 1)
        self.assertEqual(sum(r["llamadas"] for r in res), 2)

    def test_turno_sin_clasificar_no_tiene_sombra(self):
        f = captura.fila(EVENTO_DEEPSEEK, D, enrutado=__import__("weave.enrutado").enrutado.leer())
        self.assertEqual(f["clase_tarea"], "sin_clasificar")
        self.assertIsNone(f["eleccion_sombra"])

    def test_skill_invocada_clasifica_solo_la_instruccion(self):
        cuerpo = "Busca si ya existe un decorado. " * 50  # el texto de la skill, con 'busca'
        mensaje = (f'{captura._SKILL_PREFIJO}"sumi-e-canvas-film" skill, indicating they want you to '
                   f"follow its instructions. {captura._SKILL_MARCA}\n\n{cuerpo}\n\n"
                   f"{captura._SKILL_INSTRUCCION}auto. Haz una pelea de Ramiro."
                   f"{captura._SKILL_NOTA} algo]")
        self.assertEqual(captura.texto_usuario(mensaje), "auto. Haz una pelea de Ramiro.")
        self.assertEqual(captura.instruccion_de_skill("depura esto"), "depura esto")
        self.assertEqual(captura.instruccion_de_skill(captura._SKILL_PREFIJO + "x " + captura._SKILL_MARCA), "")
        # el extractor de Hermes, si está, manda
        self.assertEqual(captura.texto_usuario(mensaje, lambda t: "de hermes"), "de hermes")
        self.assertEqual(captura.texto_usuario("x", lambda t: None), "")
        # extremo a extremo: ya no sale 'exploracion' por el 'busca' de la skill
        cap = captura.Capturador(ruta_db=self.dir / "w.db", state_db=self.state)
        cap.turno({"turn_id": "t", "session_id": "local-21a1", "user_message": mensaje})
        self.assertEqual(cap._turnos["t"][0], "principal")

    def test_reclasificar_recalcula_la_sombra(self):
        from weave import enrutado
        db = self.dir / "weave.db"
        cap = captura.Capturador(ruta_db=db, state_db=self.state)
        cap.turno({"turn_id": "t1", "session_id": "local-21a1", "user_message": "busca el bug"})
        cap.registrar(dict(EVENTO_DEEPSEEK, turn_id="t1"))
        con = registro.conectar(db)
        e = enrutado.leer()
        n = registro.reclasificar(con, "mi-repo", "mecanica",
                                  lambda c, u, ts, s: enrutado.sombra(e, D, c, u, ts, s))
        f = con.execute("SELECT clase_tarea, motivo_clase, eleccion_sombra, coste_sombra FROM runs").fetchone()
        con.close()
        self.assertEqual(n, 1)
        self.assertEqual(tuple(f)[:3], ("mecanica", "manual", "deepseek-v4-pro/medium"))
        self.assertAlmostEqual(f["coste_sombra"], (11602 * 0.66 + 2 * 1.98) / 1e6)

    def test_mensaje_multimodal(self):
        self.assertEqual(captura.texto_usuario(
            [{"type": "text", "text": "busca"}, {"type": "image_url"}, "esto"]), "busca esto")
        self.assertEqual(captura.texto_usuario(None), "")

    def test_auxiliares(self):
        db = self.dir / "weave.db"
        cap = captura.Capturador(ruta_db=db, state_db=self.state)
        aux = dict(EVENTO_DEEPSEEK, aux_task="title_generation", api_request_id="")
        self.assertFalse(cap.registrar(dict(aux, usage=None), auxiliar=True))  # streaming
        self.assertTrue(cap.registrar(aux, auxiliar=True))
        self.assertTrue(cap.registrar(aux, auxiliar=True))  # sin id: no se deduplica
        con = registro.conectar(db)
        filas = con.execute("SELECT clase_tarea, tarea_aux, api_request_id FROM runs").fetchall()
        con.close()
        self.assertEqual([tuple(f) for f in filas],
                         [("auxiliar", "title_generation", None)] * 2)

    def test_capturador_extremo_a_extremo(self):
        (self.repo / ".weave-sensible").write_text("", encoding="utf-8")
        db = self.dir / "weave.db"
        cap = captura.Capturador(ruta_db=db, state_db=self.state, version_hermes="0.23.4")
        self.assertTrue(cap.registrar(EVENTO_DEEPSEEK))
        self.assertFalse(cap.registrar(EVENTO_DEEPSEEK))  # reintento del mismo evento
        con = registro.conectar(db)
        fila = con.execute("SELECT proyecto, sensible, version_hermes FROM runs").fetchone()
        con.close()
        self.assertEqual(tuple(fila), ("mi-repo", 1, "0.23.4"))


if __name__ == "__main__":
    unittest.main()
