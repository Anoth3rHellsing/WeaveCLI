"""Modo orquestador: el plan del director y su ejecución paso a paso (con un Hermes falso)."""

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from weave import ajustes, ejecutor, enrutado, orquestador, ramas, tareas
from tests.test_ejecutor import FALSO
from tests.test_ramas import _repo


class TestPlan(unittest.TestCase):
    def setUp(self):
        self.equipo = orquestador.equipo()

    def test_equipo_sale_de_la_tabla_de_enrutado(self):
        por = {m["clave"]: m for m in self.equipo}
        self.assertEqual(set(por), {"exploracion", "mecanica", "principal", "dificil"})   # sin «auxiliar»
        self.assertEqual((por["mecanica"]["proveedor"], por["mecanica"]["modelo"]), ("deepseek", "deepseek-v4-pro"))
        self.assertEqual(por["dificil"]["modelo"], "claude-opus-5-5")

    def test_en_un_proyecto_sensible_todo_el_equipo_es_de_anthropic(self):
        extra = [{"clave": "gratis", "proveedor": "openrouter", "modelo": "x/y:free", "esfuerzo": "low", "para": ""},
                 {"clave": "fino", "proveedor": "anthropic", "modelo": "claude-opus-5-5", "esfuerzo": "max", "para": "repasos"}]
        self.assertIn("gratis", [m["clave"] for m in orquestador.equipo(False, extra)])
        sensible = orquestador.equipo(True, extra)
        self.assertEqual({m["proveedor"] for m in sensible}, {"anthropic"})
        self.assertNotIn("gratis", [m["clave"] for m in sensible])
        self.assertIn("fino", [m["clave"] for m in sensible])
        # y el director fijado en ajustes tampoco se cuela
        fijo = {"proveedor": "openrouter", "modelo": "x/y", "esfuerzo": "high"}
        self.assertEqual(orquestador.director(False, fijo), fijo)
        self.assertEqual(orquestador.director(True, fijo)["proveedor"], "anthropic")
        self.assertEqual(orquestador.director()["modelo"], "claude-sonnet-5-5")

    def test_un_miembro_no_pisa_una_clase_de_la_tabla(self):
        extra = [{"clave": "dificil", "proveedor": "deepseek", "modelo": "deepseek-flash", "esfuerzo": "low", "para": ""}]
        por = {m["clave"]: m for m in orquestador.equipo(False, extra)}
        self.assertEqual(por["dificil"]["modelo"], "claude-opus-5-5")

    def test_los_textos_fijos_no_cambian_la_clase(self):
        # el plugin clasifica cada vuelta por su texto: la nota del director y el encabezado de un
        # paso no deben llevar palabras clave de enrutado.md
        e = enrutado.leer()
        extra = [{"clave": "x", "proveedor": "deepseek", "modelo": "deepseek-flash", "esfuerzo": "low",
                  "para": "depura y renombra cosas"}]   # una descripción con palabras clave se descarta
        nota = orquestador.nota_director(orquestador.equipo(False, extra), 6)
        self.assertEqual(enrutado.clasificar(e, nota)[0], "principal")   # la clase del director
        # y el encargo del usuario se sigue clasificando por lo que dice él, no por la nota
        self.assertEqual(enrutado.clasificar(e, nota + "Renombra la función x")[0], "mecanica")
        self.assertNotIn("depura", nota)
        self.assertEqual(enrutado.clasificar(e, ejecutor.nota_director_rama("weave/t1", "main", "app") + nota)[0], "principal")
        paso = {"n": 1, "titulo": "hacer la cosa", "instrucciones": "cambia a por b"}
        self.assertEqual(enrutado.clasificar(e, orquestador.texto_paso(paso, 3)), ("principal", "por defecto"))
        self.assertIn("weave-plan", nota)
        self.assertTrue(nota.endswith("Encargo del usuario:\n"))

    def test_leer_plan(self):
        texto = ('Primero cito el formato: ```weave-plan\n{"pasos": []}\n```\ny ahora el de verdad:\n```weave-plan\n'
                 '{"pasos": [{"para": "mecanica", "titulo": "Renombrar", "instrucciones": "cambia x por y"},'
                 ' {"para": "MODELO-INVENTADO", "instrucciones": "línea uno\\nlínea dos"},'
                 ' {"para": "dificil", "instrucciones": "   "}, "basura"]}\n```')
        pasos = orquestador.leer_plan(texto, self.equipo, 6)
        self.assertEqual([(p["n"], p["clave"], p["modelo"]) for p in pasos],
                         [(1, "mecanica", "deepseek-v4-pro"), (2, "principal", "claude-sonnet-5-5")])   # clave inventada → reserva
        self.assertEqual(pasos[1]["titulo"], "línea uno")
        self.assertEqual(orquestador.leer_plan('```weave-plan\n{"pasos": []}\n```', self.equipo, 6), [])
        # sin la valla también se entiende
        self.assertEqual(len(orquestador.leer_plan('Plan: {"pasos": [{"para": "dificil", "instrucciones": "a"}]}', self.equipo, 6)), 1)

    def test_un_plan_con_codigo_dentro_se_lee_entero(self):
        plan = {"pasos": [{"para": "mecanica", "instrucciones": "escribe esto:\n```python\nprint(1)\n```\ny ya"},
                          {"para": "dificil", "instrucciones": "corre los tests"}]}
        pasos = orquestador.leer_plan("```weave-plan\n" + json.dumps(plan) + "\n```", self.equipo, 6)
        self.assertEqual([p["instrucciones"] for p in pasos], [p["instrucciones"] for p in plan["pasos"]])
        # la valla pegada al JSON sigue valiendo
        self.assertEqual(len(orquestador.leer_plan('```weave-plan\n{"pasos": [{"para": "dificil", "instrucciones": "a"}]}```',
                                                   self.equipo, 6)), 1)

    def test_el_plan_se_corta_en_el_maximo_de_pasos(self):
        muchos = '```weave-plan\n{"pasos": [%s]}\n```' % ", ".join('{"para": "mecanica", "instrucciones": "p%d"}' % i for i in range(20))
        self.assertEqual(len(orquestador.leer_plan(muchos, self.equipo, 3)), 3)

    def test_un_plan_ilegible_es_un_error_claro(self):
        for malo in ("no hay plan", "```weave-plan\n{roto\n```", '```weave-plan\n{"pasos": "todos"}\n```',
                     '```weave-plan\n[1, 2]\n```', '```weave-plan\n{"pasos": [{"para": "mecanica"}]}\n```'):
            with self.assertRaises(orquestador.ErrorPlan, msg=malo):
                orquestador.leer_plan(malo, self.equipo, 6)
        with self.assertRaises(orquestador.ErrorPlan):
            orquestador.leer_plan('```weave-plan\n{"pasos": [{"para": "x", "instrucciones": "a"}]}\n```', [], 6)

    def test_el_modelo_del_paso_no_sale_del_texto_del_director(self):
        # el director elige una clave; proveedor y modelo los pone Weave. Nada de lo que escriba
        # llega a la línea de comandos de Hermes.
        texto = ('```weave-plan\n{"pasos": [{"para": "mecanica", "proveedor": "openrouter", "modelo": "--yolo", '
                 '"esfuerzo": "; rm", "instrucciones": "a"}]}\n```')
        p = orquestador.leer_plan(texto, self.equipo, 6)[0]
        self.assertEqual((p["proveedor"], p["modelo"], p["esfuerzo"]), ("deepseek", "deepseek-v4-pro", "medium"))


class TestRevision(unittest.TestCase):
    def setUp(self):
        self.equipo = orquestador.equipo()

    def leer(self, cuerpo):
        return orquestador.leer_revision("Mirado.\n```weave-revision\n" + cuerpo + "\n```", self.equipo)

    def test_cumple(self):
        self.assertEqual(self.leer('{"cumple": true, "motivo": "todo está\\nsegunda línea", "pasos": []}'),
                         (True, "todo está", []))
        # si dice que cumple no se corrige nada, traiga lo que traiga la lista
        self.assertEqual(self.leer('{"cumple": true, "pasos": [{"para": "mecanica", "instrucciones": "x"}]}')[2], [])

    def test_no_cumple_y_reparte(self):
        cumple, motivo, pasos = self.leer('{"cumple": false, "motivo": "falta el test", "pasos": ['
                                          '{"para": "mecanica", "titulo": "añadir el test", "instrucciones": "hazlo"},'
                                          '{"para": "inventada", "instrucciones": "otra cosa"}]}')
        self.assertEqual((cumple, motivo), (False, "falta el test"))
        self.assertEqual([(p["n"], p["clave"], p["modelo"]) for p in pasos],
                         [(1, "mecanica", "deepseek-v4-pro"), (2, "principal", "claude-sonnet-5-5")])

    def test_tope_de_correcciones(self):
        pasos = ",".join('{"para": "mecanica", "instrucciones": "c%d"}' % i for i in range(9))
        self.assertEqual(len(self.leer('{"cumple": false, "pasos": [%s]}' % pasos)[2]), orquestador.MAX_ARREGLOS)

    def test_no_cumple_sin_correcciones(self):
        self.assertEqual(self.leer('{"cumple": false, "motivo": "no sé qué falta"}'), (False, "no sé qué falta", []))
        self.assertEqual(self.leer('{"cumple": false, "pasos": [{"para": "mecanica"}]}')[2], [])   # sin instrucciones

    def test_sin_veredicto(self):
        for malo in ("Me parece bien.", "```weave-revision\n{no es json}\n```", '```weave-revision\n{"cumple": "sí"}\n```',
                     '```weave-revision\n[1, 2]\n```'):
            with self.assertRaises(orquestador.ErrorPlan, msg=malo):
                orquestador.leer_revision(malo, self.equipo)

    def test_sin_la_valla_tambien_se_lee(self):
        self.assertEqual(orquestador.leer_revision('Listo. {"cumple": true, "motivo": "ok", "pasos": []}', self.equipo),
                         (True, "ok", []))

    def test_los_textos_fijos_no_mueven_la_clase(self):
        tabla = enrutado.leer()
        pasos = [{"n": 1, "titulo": "un paso", "clave": "mecanica"}]
        for texto in (orquestador.texto_revision(pasos, self.equipo), orquestador.AVISO_REVISION,
                      orquestador.texto_paso({"n": 1, "titulo": "t", "instrucciones": "i"}, 2, arreglo=True)):
            self.assertEqual(enrutado.clasificar(tabla, texto)[0], enrutado.CLASE_POR_DEFECTO, texto)

    def test_el_pedido_dice_lo_que_tiene_que_decir(self):
        t = orquestador.texto_revision([{"n": 1, "titulo": "un paso", "clave": "mecanica"}], self.equipo)
        for trozo in ("eres el revisor", "No cambies ningún archivo", "1. un paso (mecanica)", "weave-revision",
                      f"{orquestador.MAX_ARREGLOS} como mucho"):
            self.assertIn(trozo, t)
        self.assertNotIn("eres el revisor", orquestador.AVISO_REVISION)   # lo que queda en el registro es otra cosa

    def test_veredicto_para_el_registro(self):
        self.assertIn("por cumplido", orquestador.texto_veredicto(True, "ok", []))
        self.assertIn("no repartió correcciones", orquestador.texto_veredicto(False, "", []))
        self.assertIn("pide 1 corrección(es)", orquestador.texto_veredicto(False, "falta", [
            {"n": 1, "titulo": "t", "modelo": "m", "esfuerzo": "low", "clave": "mecanica"}]))

    def test_ajuste_del_revisor(self):
        db = Path(tempfile.mkdtemp()) / "weave.db"
        self.addCleanup(shutil.rmtree, db.parent, ignore_errors=True)
        self.assertTrue(ajustes.leer(db)["orquestador"]["revisor"])           # de fábrica, encendido
        self.assertFalse(ajustes.guardar({"orquestador": {"revisor": False}}, db)["orquestador"]["revisor"])
        a = ajustes.guardar({"orquestador": {"activo": True}}, db)             # lo demás no lo vuelve a encender
        self.assertEqual((a["orquestador"]["revisor"], a["orquestador"]["activo"]), (False, True))


class TestOrquestar(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.repo = _repo(self.dir)
        self.db = self.dir / "weave.db"
        self.ej = ejecutor.Ejecutor(self.db, hermes=FALSO)
        con = tareas.conectar(self.db)
        self.pid = tareas.alta_proyecto(con, self.repo, "python -c \"print('ok')\"")["id"]
        con.close()
        self.llamadas = self.dir / "llamadas.txt"
        entorno = mock.patch.dict(os.environ, {"HERMES_FALSO_LLAMADAS": str(self.llamadas),
                                               "HERMES_FALSO_ESTADO": str(self.dir / "falso.json")})
        entorno.start()
        self.addCleanup(entorno.stop)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def t(self, tid):
        con = tareas.conectar(self.db)
        try:
            return tareas.tarea(con, tid), tareas.eventos(con, tid)
        finally:
            con.close()

    def modelos(self):
        return [l.split()[1] for l in self.llamadas.read_text(encoding="utf-8").splitlines()]

    def test_el_director_reparte_y_cada_paso_lo_hace_su_modelo(self):
        tid = self.ej.nueva(self.pid, "haz dos cosas. plan: mecanica=escribe uno | dificil=escribe dos",
                            esperar=True, orquestar=True)
        t, ev = self.t(tid)
        self.assertEqual((t["estado"], t["modo"], t["eleccion"]), ("lista", "orquestador", "orquestador"), ev)
        # director, los dos pasos y el revisor (el mismo modelo que dirigió)
        self.assertEqual(self.modelos(), ["claude-sonnet-5-5", "deepseek-v4-pro", "claude-opus-5-5", "claude-sonnet-5-5"])
        for nombre in ("uno.txt", "dos.txt"):
            self.assertTrue((Path(t["worktree"]) / nombre).exists(), nombre)
        textos = [e["texto"] or "" for e in ev]
        self.assertTrue(any(x.startswith("Orquestador: plan de 2 paso(s).") for x in textos))
        self.assertTrue(any(x.startswith("Orquestador: paso 1/2 → deepseek-v4-pro") for x in textos))
        self.assertTrue(any(x.startswith("Orquestador: paso 2/2 → claude-opus-5-5") for x in textos))
        self.assertTrue(any("los 2 paso(s) están hechos" in x for x in textos))
        self.assertTrue(any(x.startswith("Orquestador: revisa claude-sonnet-5-5") for x in textos))
        self.assertTrue(any(x.startswith("Orquestador: el revisor da el encargo por cumplido. está todo") for x in textos))
        self.assertEqual(len(tareas.sesiones(t)), 4)                 # el coste cuenta las cuatro sesiones
        self.assertEqual((t["modelo"], t["tests_ok"]), ("claude-sonnet-5-5", 1))   # los tests, una vez y al final
        self.assertEqual(sum(1 for x in textos if x.startswith("Tests")), 1, textos)
        self.assertLess(max(i for i, x in enumerate(textos) if "el revisor da" in x),
                        min(i for i, x in enumerate(textos) if x.startswith("Tests")))   # primero se revisa
        # los pasos y la revisión son mensajes automáticos, no del usuario
        auto = [e for e in ev if e["tipo"] == "usuario" and (e["datos"] or {}).get("automatico")]
        self.assertEqual([(e["datos"] or {}).get("orquestador") for e in auto], [1, 2, "revision"])
        # lo que escriba ahora el usuario no sigue en la sesión del revisor, que no podía cambiar archivos
        self.assertEqual((t["sesion_id"], t["relevo"]), (None, 1))
        ramas.descartar(self.repo, t["worktree"], t["rama"])

    def test_el_primer_paso_abre_sesion_aunque_le_toque_al_modelo_que_dirigio(self):
        tid = self.ej.nueva(self.pid, "plan: principal=escribe uno", esperar=True, orquestar=True)
        t, ev = self.t(tid)
        self.assertEqual(t["estado"], "lista", ev)
        self.assertEqual(self.modelos(), ["claude-sonnet-5-5"] * 3)
        self.assertEqual(len(tareas.sesiones(t)), 3)   # ni la del director ni la del revisor se reutilizan para programar
        ramas.descartar(self.repo, t["worktree"], t["rama"])

    def test_sin_pasos_contesta_el_director_y_no_hay_mas_vueltas(self):
        tid = self.ej.nueva(self.pid, "¿qué hace este proyecto?", esperar=True, orquestar=True)
        t, ev = self.t(tid)
        self.assertEqual(t["estado"], "lista", ev)
        self.assertEqual(self.modelos(), ["claude-sonnet-5-5"])
        self.assertTrue(any("no repartió pasos" in (e["texto"] or "") for e in ev))

    def test_sin_plan_queda_como_una_vuelta_normal(self):
        tid = self.ej.nueva(self.pid, "sin plan, por favor", esperar=True, orquestar=True)
        t, ev = self.t(tid)
        self.assertEqual(t["estado"], "lista", ev)
        self.assertEqual(len(self.modelos()), 1)
        self.assertTrue(any("no dejó un plan que seguir" in (e["texto"] or "") for e in ev))

    def test_un_paso_que_falla_detiene_el_resto(self):
        tid = self.ej.nueva(self.pid, "plan: mecanica=falla aquí | dificil=escribe dos", esperar=True, orquestar=True)
        t, ev = self.t(tid)
        self.assertEqual(t["estado"], "error", ev)
        self.assertEqual(self.modelos(), ["claude-sonnet-5-5", "deepseek-v4-pro"])   # el segundo paso no se lanzó
        self.assertFalse((Path(t["worktree"]) / "dos.txt").exists())
        self.assertTrue(any("el paso 1 no terminó bien; quedan 1 sin hacer" in (e["texto"] or "") for e in ev))

    def test_proyecto_sensible_nada_sale_de_anthropic(self):
        (self.repo / ".weave-sensible").write_text("", encoding="utf-8")
        ajustes.guardar({"orquestador": {"director": {"proveedor": "deepseek", "modelo": "deepseek-v4-pro"}, "equipo": [
            {"clave": "gratis", "proveedor": "openrouter", "modelo": "x/y:free"}]}}, self.db)
        tid = self.ej.nueva(self.pid, "plan: mecanica=escribe uno | gratis=escribe dos", esperar=True, orquestar=True)
        t, ev = self.t(tid)
        self.assertEqual(t["estado"], "lista", ev)
        proveedores = {l.split()[0] for l in self.llamadas.read_text(encoding="utf-8").splitlines()}
        self.assertEqual(proveedores, {"anthropic"})
        ramas.descartar(self.repo, t["worktree"], t["rama"])

    def test_los_ajustes_lo_activan_y_elegir_modelo_a_mano_lo_salta(self):
        ajustes.guardar({"orquestador": {"activo": True, "max_pasos": 1}}, self.db)
        tid = self.ej.nueva(self.pid, "plan: mecanica=escribe uno | dificil=escribe dos", esperar=True)
        t, ev = self.t(tid)
        self.assertEqual((t["estado"], t["modo"]), ("lista", "orquestador"), ev)
        self.assertEqual(len(self.modelos()), 3)   # director + 1 paso (el tope de pasos manda) + revisor
        ramas.descartar(self.repo, t["worktree"], t["rama"])
        self.llamadas.unlink()
        tid = self.ej.nueva(self.pid, "plan: mecanica=escribe tres", esperar=True, manual={"modelo": "claude-haiku-5-5"})
        t, ev = self.t(tid)
        self.assertEqual((t["estado"], t["modo"], t["modelo"]), ("lista", None, "claude-haiku-5-5"), ev)
        self.assertEqual(self.modelos(), ["claude-haiku-5-5"])
        ramas.descartar(self.repo, t["worktree"], t["rama"])

    def test_el_revisor_pide_correcciones_y_se_hacen_antes_de_los_tests(self):
        tid = self.ej.nueva(self.pid, "plan: mecanica=escribe uno ; revision: dificil=escribe tres",
                            esperar=True, orquestar=True)
        t, ev = self.t(tid)
        self.assertEqual(t["estado"], "lista", ev)
        self.assertEqual(self.modelos(), ["claude-sonnet-5-5", "deepseek-v4-pro", "claude-sonnet-5-5", "claude-opus-5-5"])
        for nombre in ("uno.txt", "tres.txt"):
            self.assertTrue((Path(t["worktree"]) / nombre).exists(), nombre)
        textos = [e["texto"] or "" for e in ev]
        self.assertTrue(any(x.startswith("Orquestador: el revisor pide 1 corrección(es). falta una parte") for x in textos))
        self.assertTrue(any(x.startswith("Orquestador: corrección 1/1 → claude-opus-5-5") for x in textos))
        self.assertTrue(any("las 1 corrección(es) están hechas" in x for x in textos))
        self.assertEqual(sum(1 for x in textos if x.startswith("Tests")), 1, textos)   # una vez, tras la corrección
        self.assertEqual(sum(1 for x in textos if x.startswith("Orquestador: revisa")), 1)   # una sola ronda
        self.assertEqual((t["modelo"], t["tests_ok"]), ("claude-opus-5-5", 1))
        # quien corrige recibe la conversación en su relevo: ahí no va el pedido del revisor («no cambies…»)
        self.assertFalse(any("eres el revisor" in (e["texto"] or "") for e in ev))
        datos = [(e["datos"] or {}).get("orquestador") for e in ev if e["tipo"] == "sistema"]
        rev = next(d["revision"] for d in datos if isinstance(d, dict) and "revision" in d)
        self.assertEqual((rev["cumple"], [a["clave"] for a in rev["arreglos"]]), (False, ["dificil"]))
        ramas.descartar(self.repo, t["worktree"], t["rama"])

    def test_el_revisor_se_apaga_en_ajustes(self):
        ajustes.guardar({"orquestador": {"revisor": False}}, self.db)
        tid = self.ej.nueva(self.pid, "plan: mecanica=escribe uno ; revision: dificil=escribe tres",
                            esperar=True, orquestar=True)
        t, ev = self.t(tid)
        self.assertEqual((t["estado"], t["tests_ok"]), ("lista", 1), ev)
        self.assertEqual(self.modelos(), ["claude-sonnet-5-5", "deepseek-v4-pro"])
        self.assertFalse((Path(t["worktree"]) / "tres.txt").exists())
        ramas.descartar(self.repo, t["worktree"], t["rama"])

    def test_sin_veredicto_se_dice_y_los_tests_se_corren_igual(self):
        tid = self.ej.nueva(self.pid, "plan: mecanica=escribe uno ; sin veredicto", esperar=True, orquestar=True)
        t, ev = self.t(tid)
        self.assertEqual((t["estado"], t["tests_ok"]), ("lista", 1), ev)
        self.assertTrue(any("no dejó un veredicto que seguir" in (e["texto"] or "") for e in ev))
        self.assertEqual((t["sesion_id"], t["relevo"]), (None, 1))
        ramas.descartar(self.repo, t["worktree"], t["rama"])

    def test_si_la_revision_falla_el_trabajo_queda_guardado(self):
        tid = self.ej.nueva(self.pid, "plan: mecanica=escribe uno ; revision rota", esperar=True, orquestar=True)
        t, ev = self.t(tid)
        self.assertEqual(t["estado"], "error", ev)
        self.assertTrue(any("la revisión no terminó bien" in (e["texto"] or "") for e in ev))
        self.assertIn("uno.txt", ramas.git("ls-tree", "-r", "--name-only", t["rama"], cwd=self.repo).stdout)
        self.assertIsNone(t["tests_ok"])   # no se corrieron: se dice cómo ([T])

    def test_un_proyecto_sensible_tambien_se_revisa_con_anthropic(self):
        (self.repo / ".weave-sensible").write_text("", encoding="utf-8")
        ajustes.guardar({"orquestador": {"director": {"proveedor": "deepseek", "modelo": "deepseek-v4-pro"}}}, self.db)
        tid = self.ej.nueva(self.pid, "plan: mecanica=escribe uno ; revision: mecanica=escribe dos",
                            esperar=True, orquestar=True)
        t, ev = self.t(tid)
        self.assertEqual(t["estado"], "lista", ev)
        lineas = self.llamadas.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lineas), 4)                                   # director, paso, revisor y corrección
        self.assertEqual({l.split()[0] for l in lineas}, {"anthropic"})
        ramas.descartar(self.repo, t["worktree"], t["rama"])

    def test_un_chat_no_se_orquesta(self):
        from weave import chat
        con = tareas.conectar(self.db)
        pid = tareas.alta_proyecto(con, str(chat.preparar(self.db)))["id"]
        con.close()
        tid = self.ej.nueva(pid, "hola", esperar=True, tipo=chat.TIPO, orquestar=True)
        t, _ = self.t(tid)
        self.assertIsNone(t["modo"])
        with self.assertRaises(ValueError):
            self.ej.continuar(tid, "otra", orquestar=True)


class TestSeleccionFija(unittest.TestCase):
    def test_con_la_seleccion_automatica_apagada_manda_el_modelo_fijo(self):
        fijo = {"proveedor": "openrouter", "modelo": "x/y:free", "esfuerzo": "low"}
        aj = dict(ajustes.normalizar({}), seleccion_automatica=False, modelo_code=fijo)
        e = ejecutor.elegir_modelo("Renombra la función x", False, ajustes=aj)
        self.assertEqual((e["proveedor"], e["modelo"], e["esfuerzo"], e["origen"]), ("openrouter", "x/y:free", "low", "ajustes"))
        # a mano sigue pudiéndose elegir otro
        e = ejecutor.elegir_modelo("x", False, manual={"modelo": "claude-haiku-5-5"}, ajustes=aj)
        self.assertEqual((e["modelo"], e["origen"]), ("claude-haiku-5-5", "manual"))
        # y en un proyecto sensible el fijo no vale: se vuelve a la tabla, con aviso
        e = ejecutor.elegir_modelo("Renombra la función x", True, ajustes=aj)
        self.assertEqual((e["proveedor"], e["origen"]), ("anthropic", "weave"))
        self.assertIn("sensible", e["aviso"])
        # encendida, el fijo no se usa
        e = ejecutor.elegir_modelo("Renombra la función x", False, ajustes=dict(aj, seleccion_automatica=True))
        self.assertEqual((e["modelo"], e["origen"]), ("deepseek-v4-pro", "weave"))

    def test_modelo_manual_de_cualquier_proveedor_de_hermes(self):
        self.assertEqual(ejecutor.modelo_manual({"proveedor": "openrouter", "modelo": "meta/llama:free", "esfuerzo": "low"}, False),
                         ("openrouter", "meta/llama:free", "low"))
        self.assertEqual(ejecutor.modelo_manual({"modelo": "deepseek-flash"}, False)[0], "deepseek")   # el de precios.yaml
        for malo in ({"proveedor": "openrouter", "modelo": "--yolo"}, {"proveedor": "nadie", "modelo": "x"},
                     {"modelo": "modelo-sin-proveedor"}, {"proveedor": "gemini", "modelo": "g", "esfuerzo": "turbo"}):
            with self.assertRaises(ValueError, msg=malo):
                ejecutor.modelo_manual(malo, False)
        with self.assertRaises(ValueError):   # sensible: ni OpenRouter ni ningún otro
            ejecutor.modelo_manual({"proveedor": "openrouter", "modelo": "anthropic/claude-sonnet-5-5"}, True)


if __name__ == "__main__":
    unittest.main()
