"""Fase 3: escalada automática cuando los tests no pasan, regla de dos ejes y tasa de éxito."""

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from weave import ajustes, ejecutor, enrutado, exito, registro, tareas
from tests.test_ramas import _repo

FALSO = [sys.executable, str(Path(__file__).with_name("hermes_falso.py"))]


def _h(nombre, **entrada):
    return {"tipo": "herramienta", "texto": nombre, "datos": {"input": entrada}}


class TestDosEjes(unittest.TestCase):
    def test_sin_herramientas_o_sin_mirar_sube_el_esfuerzo(self):
        self.assertEqual(enrutado.eje_de_escalada([{"tipo": "texto", "texto": "hecho"}])[0], "esfuerzo")
        eje, motivo = enrutado.eje_de_escalada([_h("write_file", path="a.py")])
        self.assertEqual((eje, motivo), ("esfuerzo", "no miró ningún archivo antes de cambiar nada"))

    def test_sin_correr_los_tests_sube_el_esfuerzo(self):
        eje, motivo = enrutado.eje_de_escalada([_h("read_file", path="a.py"), _h("terminal", command="ls")])
        self.assertEqual((eje, motivo), ("esfuerzo", "no corrió los tests por su cuenta"))

    def test_miro_y_corrio_los_tests_cambia_de_modelo(self):
        ev = [_h("read_file", path="a.py"), _h("terminal", command="python -m unittest discover")]
        self.assertEqual(enrutado.eje_de_escalada(ev)[0], "modelo")
        # un comando de tests que no dice «test» también cuenta, si es el del proyecto
        ev = [_h("search_files", pattern="x"), _h("terminal", command="make comprobar -j4")]
        self.assertEqual(enrutado.eje_de_escalada(ev)[0], "esfuerzo")
        self.assertEqual(enrutado.eje_de_escalada(ev, "make comprobar")[0], "modelo")

    def test_destino_por_eje(self):
        e = enrutado.escalada_por_tests
        self.assertEqual(e("deepseek-v4-pro", "medium", "esfuerzo"), ("deepseek-v4-pro", "high", "esfuerzo"))
        self.assertEqual(e("deepseek-v4-pro", "medium", "modelo"), ("claude-sonnet-5-5", "medium", "modelo"))
        # con el esfuerzo ya arriba, el eje esfuerzo no da más: cambia de modelo
        self.assertEqual(e("deepseek-v4-pro", "high", "esfuerzo"), ("claude-sonnet-5-5", "high", "modelo"))
        # en el último peldaño queda subir el esfuerzo; con todo arriba, nada
        self.assertEqual(e("claude-opus-5-5", "medium", "modelo"), ("claude-opus-5-5", "high", "esfuerzo"))
        self.assertIsNone(e("claude-opus-5-5", "high", "modelo"))
        self.assertIsNone(e("claude-opus-5-5", "max", "esfuerzo"))
        # Fable nunca entra solo: no está en la escalera
        self.assertNotIn("claude-fable-5-2", enrutado.ESCALERA)

    def test_sensible_salta_lo_que_no_es_de_anthropic(self):
        e = enrutado.escalada_por_tests
        self.assertEqual(e("claude-haiku-5-5", "low", "modelo", sensible=True), ("claude-sonnet-5-5", "low", "modelo"))
        self.assertEqual(e("claude-haiku-5-5", "low", "modelo"), ("deepseek-v4-pro", "low", "modelo"))

    def test_un_modelo_de_fuera_de_la_escalera_solo_sube_de_esfuerzo(self):
        e = enrutado.escalada_por_tests
        self.assertEqual(e("casa/modelo:free", "low", "modelo"), ("casa/modelo:free", "medium", "esfuerzo"))
        self.assertIsNone(e("casa/modelo:free", "high", "modelo"))


class TestRazonamientoExplicito(unittest.TestCase):
    """En DeepSeek (y en todos) el esfuerzo va siempre en la llamada: sin él, el proveedor razona
    con su valor por defecto, que en DeepSeek es `high`."""

    def test_el_comando_lleva_siempre_reasoning(self):
        for proveedor, modelo in (("deepseek", "deepseek-flash"), ("deepseek", "deepseek-v4-pro"),
                                  ("anthropic", "claude-haiku-5-5"), ("openrouter", "casa/modelo:free")):
            for esfuerzo in enrutado.ESFUERZOS:
                c = ejecutor.comando({"proveedor": proveedor, "modelo": modelo, "esfuerzo": esfuerzo,
                                      "sesion_id": None}, "p.md", "hermes")
                self.assertEqual(c[c.index("--reasoning") + 1], esfuerzo)

    def test_sin_esfuerzo_no_se_lanza_hermes(self):
        for malo in (None, "", "alto", "--yolo"):
            with self.assertRaises(ValueError):
                ejecutor.comando({"proveedor": "deepseek", "modelo": "deepseek-flash", "esfuerzo": malo,
                                  "sesion_id": None}, "p.md", "hermes")

    def test_toda_llamada_a_hermes_del_codigo_fija_el_razonamiento(self):
        # cualquier sitio de weave/ que monte un `hermes chat` tiene que pasar por enrutado.razonamiento
        raiz = Path(ejecutor.__file__).parent
        lanzan = [f for f in raiz.glob("*.py") if '"chat", "--query-file"' in f.read_text(encoding="utf-8")]
        # directo.py monta la misma orden para el motor sin Hermes: también valida el esfuerzo
        self.assertEqual(sorted(f.name for f in lanzan), ["banco.py", "directo.py", "ejecutor.py", "entrevista.py"])
        for f in lanzan:
            self.assertIn('"--reasoning", _enrutado.razonamiento(', f.read_text(encoding="utf-8"), f.name)

    def test_la_tabla_y_el_chat_traen_esfuerzo_valido(self):
        from weave import chat
        for regla in enrutado.leer()["reglas"].values():
            self.assertIn(regla["esfuerzo"], enrutado.ESFUERZOS)
        self.assertEqual(enrutado.razonamiento(chat.ESFUERZO), "none")   # el chat con DeepSeek: sin razonar
        self.assertEqual(enrutado.razonamiento(" High "), "high")


class TestFrontera(unittest.TestCase):
    """El enrutado decide al crear la tarea; dentro de la conversación el modelo no cambia solo."""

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
        con.close()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_cada_tarea_nueva_se_enruta_y_un_mensaje_posterior_no_cambia_el_modelo(self):
        a = self.ej.nueva(self.pid, "Renombra la función x", esperar=True)              # mecanica
        b = self.ej.nueva(self.pid, "Depura el bug intermitente del login", esperar=True)  # dificil
        # un mensaje de otra clase dentro de la tarea a: sigue su modelo y su sesión (la caché)
        self.ej.continuar(a, "Depura el bug intermitente: no sé por qué falla", esperar=True)
        lineas = self.llamadas.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lineas, ["deepseek deepseek-v4-pro medium", "anthropic claude-opus-5-5 high",
                                  "deepseek deepseek-v4-pro medium"])
        con = tareas.conectar(self.db)
        ta, tb = tareas.tarea(con, a), tareas.tarea(con, b)
        con.close()
        self.assertEqual((ta["clase"], ta["eleccion"], tb["clase"], tb["eleccion"]),
                         ("mecanica", "weave", "dificil", "weave"))
        self.assertEqual(len(tareas.sesiones(ta)), 1)   # una sola sesión de Hermes: se retomó


class TestTasa(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.con = tareas.conectar(self.dir / "weave.db")
        pid = tareas.alta_proyecto(self.con, self.dir)["id"]
        self.e = {"clase": "mecanica", "motivo": "x", "proveedor": "deepseek", "modelo": "deepseek-v4-pro",
                  "esfuerzo": "medium"}
        self.tid = tareas.crear(self.con, pid, "renombra", self.e)

    def tearDown(self):
        self.con.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_conteo_suavizado(self):
        self.assertEqual(exito.tasa(0, 0), 0.5)
        self.assertEqual(exito.tasa(1, 1), 2 / 3)
        self.assertEqual(exito.tasa(0, 2), 0.25)
        self.assertAlmostEqual(exito.tasa(9, 10), 10 / 12)

    def test_un_intento_vale_su_ultimo_resultado(self):
        t = tareas.tarea(self.con, self.tid)
        a = exito.anotar(self.con, t, False)
        self.assertEqual(exito.anotar(self.con, t, True), a)   # el mismo modelo lo arregló: mismo intento
        self.assertEqual([(i["tests_ok"], i["escalada_de"]) for i in exito.de_tarea(self.con, self.tid)], [(1, None)])
        self.assertEqual(exito.de(self.con, "mecanica", "deepseek-v4-pro", "medium"),
                         {"intentos": 1, "exitos": 1, "tasa": 2 / 3})
        self.assertEqual(exito.de(self.con, "mecanica", "claude-opus-5-5", "high")["tasa"], 0.5)

    def test_otro_modelo_es_otro_intento_y_la_escalada_apunta_al_que_fallo(self):
        t = tareas.tarea(self.con, self.tid)
        primero = exito.anotar(self.con, t, False)
        tareas.actualizar(self.con, self.tid, modelo="claude-sonnet-5-5", proveedor="anthropic")
        t = tareas.tarea(self.con, self.tid)
        segundo = exito.abrir(self.con, t, escalada_de=primero, eje="modelo")
        self.assertEqual(exito.anotar(self.con, t, True), segundo)
        filas = {(f["modelo"]): f for f in exito.tasas(self.con)}
        self.assertEqual((filas["deepseek-v4-pro"]["intentos"], filas["deepseek-v4-pro"]["exitos"],
                          filas["deepseek-v4-pro"]["escaladas"]), (1, 0, 1))
        self.assertEqual(filas["deepseek-v4-pro"]["tasa"], 1 / 3)
        self.assertEqual((filas["claude-sonnet-5-5"]["exitos"], filas["claude-sonnet-5-5"]["escaladas"]), (1, 0))
        texto = exito.tabla(exito.tasas(self.con))
        self.assertIn("(éxitos + 1) / (intentos + 2)", texto)
        self.assertIn("33%", texto)
        self.assertIn("menos de 5 intentos", texto)

    def test_sin_tests_corridos_no_cuenta(self):
        exito.abrir(self.con, tareas.tarea(self.con, self.tid))
        self.assertEqual(exito.tasas(self.con), [])
        self.assertIn("Todavía no hay intentos", exito.tabla([]))

    def test_registro_tests_y_escalada_de(self):
        def fila(sesion, n):
            registro.insertar(self.con, {"ts_utc": f"2026-12-20T10:00:0{n}Z", "proyecto": "p", "clase_tarea": "mecanica",
                                         "proveedor": "deepseek", "modelo": "m", "sesion_id": sesion,
                                         "api_request_id": f"r{n}"})
        fila("vieja", 1); fila("vieja", 2); fila("nueva", 3)
        self.assertEqual(registro.anotar_tests(self.con, "vieja", False), 2)
        self.assertEqual(registro.anotar_tests(self.con, "vieja", True), 0)   # ya tenían resultado
        self.assertEqual(registro.anotar_escalada(self.con, "nueva", "vieja"), 1)
        self.assertEqual(registro.anotar_escalada(self.con, "nueva", "no-existe"), 0)
        f = self.con.execute("SELECT r.escalada_de, v.api_request_id FROM runs r JOIN runs v ON v.id = r.escalada_de "
                             "WHERE r.sesion_id = 'nueva'").fetchone()
        self.assertEqual(f[1], "r2")   # apunta a la última llamada del intento que falló
        self.assertEqual([r[0] for r in self.con.execute("SELECT tests_ok FROM runs ORDER BY id")], [0, 0, None])


class TestEscaladaAutomatica(unittest.TestCase):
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
        self.repo2 = _repo(Path(tempfile.mkdtemp(dir=self.dir)))
        self.pid = tareas.alta_proyecto(con, self.repo2)["id"]   # sin comando: se detecta el de la rama
        con.close()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def t(self, tid):
        con = tareas.conectar(self.db)
        try:
            return tareas.tarea(con, tid), tareas.eventos(con, tid), exito.de_tarea(con, tid)
        finally:
            con.close()

    def hechas(self):
        return self.llamadas.read_text(encoding="utf-8").splitlines()

    def test_sube_el_esfuerzo_y_luego_cambia_de_modelo(self):
        # sin herramientas: primero más esfuerzo con el mismo modelo; después, el modelo siguiente
        tid = self.ej.nueva(self.pid, "Renombra la función x. tests tercos hasta claude-sonnet-5-5", esperar=True)
        t, ev, intentos = self.t(tid)
        self.assertEqual(self.hechas(), ["deepseek deepseek-v4-pro medium", "deepseek deepseek-v4-pro medium",
                                         "deepseek deepseek-v4-pro high", "anthropic claude-sonnet-5-5 high"])
        self.assertEqual((t["estado"], t["tests_ok"], t["modelo"], t["esfuerzo"], t["eleccion"]),
                         ("lista", 1, "claude-sonnet-5-5", "high", "tests"))
        escaladas = [e["datos"]["escalada"] for e in ev if (e["datos"] or {}).get("escalada")]
        self.assertEqual([(x["eje"], x["automatica"]) for x in escaladas], [("esfuerzo", True), ("modelo", True)])
        self.assertEqual(escaladas[0]["a"], "deepseek-v4-pro · high")
        # el intento nuevo recibe el registro del fallo, y el encargo va en el relevo
        pedido = [e for e in ev if (e["texto"] or "").startswith("(Weave) Los tests de esta tarea siguen en rojo")]
        self.assertEqual(len(pedido), 2)
        self.assertIn("Registro del fallo", pedido[0]["texto"])
        self.assertIn("test_mal", pedido[0]["texto"])
        self.assertTrue(any("[recibí el relevo]" in (e["texto"] or "") for e in ev))
        # tres intentos encadenados: los dos primeros fallaron, el último acertó
        self.assertEqual([(i["modelo"], i["esfuerzo"], i["tests_ok"], i["eje"]) for i in intentos],
                         [("deepseek-v4-pro", "medium", 0, None), ("deepseek-v4-pro", "high", 0, "esfuerzo"),
                          ("claude-sonnet-5-5", "high", 1, "modelo")])
        self.assertEqual([i["escalada_de"] for i in intentos], [None, intentos[0]["id"], intentos[1]["id"]])
        self.assertEqual(len(tareas.sesiones(t)), 3)   # el coste de la tarea suma los tres intentos

    def test_si_se_esforzo_cambia_de_modelo_directamente(self):
        tid = self.ej.nueva(self.pid, "Renombra la función x, esmerado. tests tercos hasta claude-sonnet-5-5",
                            esperar=True)
        t, ev, intentos = self.t(tid)
        self.assertEqual(self.hechas()[2:], ["anthropic claude-sonnet-5-5 medium"])
        self.assertEqual((t["tests_ok"], [i["eje"] for i in intentos]), (1, [None, "modelo"]))

    def test_tope_por_mensaje(self):
        ajustes.guardar({"escalada": {"max": 1}}, self.db)
        tid = self.ej.nueva(self.pid, "Renombra la función x. tests tercos hasta claude-opus-5-5", esperar=True)
        t, ev, intentos = self.t(tid)
        self.assertEqual(len(self.hechas()), 3)   # la vuelta, el arreglo y una sola escalada
        self.assertEqual((t["estado"], t["tests_ok"]), ("lista", 0))
        self.assertTrue(any("ya van 1 con este mensaje" in (e["texto"] or "") for e in ev))
        # un mensaje nuevo del usuario vuelve a dar margen
        self.ej.continuar(tid, "sigue", esperar=True)
        self.assertEqual(len(self.hechas()), 6)   # su vuelta, el arreglo y otra escalada

    def test_apagada_en_ajustes_no_escala(self):
        ajustes.guardar({"escalada": {"activa": False}}, self.db)
        tid = self.ej.nueva(self.pid, "Renombra la función x. tests tercos hasta claude-opus-5-5", esperar=True)
        t, ev, intentos = self.t(tid)
        self.assertEqual(len(self.hechas()), 2)
        self.assertEqual((t["modelo"], t["tests_ok"], len(intentos)), ("deepseek-v4-pro", 0, 1))

    def test_modelo_elegido_a_mano_no_se_cambia_solo(self):
        tid = self.ej.nueva(self.pid, "Renombra x. tests tercos hasta claude-opus-5-5",
                            manual={"modelo": "deepseek-flash", "esfuerzo": "low"}, esperar=True)
        t, ev, intentos = self.t(tid)
        self.assertEqual(self.hechas(), ["deepseek deepseek-flash low"] * 2)
        self.assertEqual((t["modelo"], t["eleccion"], t["tests_ok"]), ("deepseek-flash", "manual", 0))

    def test_sensible_solo_escala_dentro_de_anthropic(self):
        (self.repo2 / ".weave-sensible").write_text("", encoding="utf-8")
        tid = self.ej.nueva(self.pid, "Busca el fallo, esmerado. tests tercos hasta claude-opus-5-5", esperar=True)
        t, ev, intentos = self.t(tid)
        self.assertTrue(all(x.startswith("anthropic ") for x in self.hechas()), self.hechas())
        self.assertEqual([i["modelo"] for i in intentos], ["claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"])
        self.assertEqual(t["tests_ok"], 1)

    def test_tests_en_verde_a_la_primera_es_un_intento_con_exito(self):
        tid = self.ej.nueva(self.pid, "rompe tests por favor", esperar=True)
        t, ev, intentos = self.t(tid)
        self.assertEqual([(i["modelo"], i["tests_ok"]) for i in intentos], [(t["modelo"], 1)])
        con = tareas.conectar(self.db)
        self.assertEqual(exito.de(con, t["clase"], t["modelo"], t["esfuerzo"])["exitos"], 1)
        con.close()


if __name__ == "__main__":
    unittest.main()
