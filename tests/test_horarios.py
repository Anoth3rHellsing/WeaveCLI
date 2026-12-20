"""Fase 4: Instructions/horarios.yaml compilado a jobs de cron de Hermes."""

import json
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from weave import consulta, horarios

LUNES = datetime(2026, 12, 21, 0, 0, tzinfo=timezone.utc)


class TestCron(unittest.TestCase):
    def test_campos(self):
        c = horarios.campos("*/15 8-10 * * 1-5")
        self.assertEqual((c[0], c[1], c[4]), ({0, 15, 30, 45}, {8, 9, 10}, {1, 2, 3, 4, 5}))
        self.assertEqual(horarios.campos("0 9,21 1 */6 0")[3], {1, 7})
        self.assertIsNone(horarios.campos("every 2h"))
        for malo in ("0 9 * *", "61 9 * * *", "0 9 * * 8", "a b c d e", "0 */0 * * *", "every dos horas", "0 9 * * * *"):
            with self.subTest(cron=malo), self.assertRaises(horarios.ErrorHorarios):
                horarios.campos(malo)

    def test_hora_pico_en_utc_y_en_bogota(self):
        # pico de DeepSeek: lunes a viernes, 01:00-04:00 y 06:00-10:00 UTC
        self.assertEqual(horarios.veces_en_pico("0 2 * * *", "UTC", LUNES), (5, 7))     # los 5 laborables
        self.assertEqual(horarios.veces_en_pico("0 12 * * *", "UTC", LUNES), (0, 7))
        self.assertEqual(horarios.veces_en_pico("0 2 * * 6,0", "UTC", LUNES), (0, 2))   # fin de semana: valle
        self.assertIsNone(horarios.veces_en_pico("every 2h", "UTC", LUNES))
        self.assertIsNone(horarios.veces_en_pico("0 2 * * *", "Zona/Inventada", LUNES))
        try:
            import zoneinfo
            zoneinfo.ZoneInfo("America/Bogota")
        except Exception:
            self.skipTest("sin base de zonas horarias")
        # las 21:00 de Bogotá son las 02:00 UTC del día siguiente: pico de domingo a jueves
        self.assertEqual(horarios.veces_en_pico("0 21 * * *", "America/Bogota", LUNES), (5, 7))
        self.assertEqual(horarios.veces_en_pico("0 9 * * 1-5", "America/Bogota", LUNES), (0, 5))   # día laboral: valle


class TestHorarios(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.ruta = self.dir / "horarios.yaml"

    def escribir(self, texto):
        self.ruta.write_text(texto, encoding="utf-8")
        return self.ruta

    def test_el_archivo_del_repo_vale_y_no_trae_jobs_activos(self):
        self.assertEqual(horarios.leer(), [])     # un job activo gasta dinero: el ejemplo va comentado

    def test_leer_y_compilar(self):
        jobs = horarios.leer(self.escribir(
            "zona: UTC\n\nresumen:\n  modelo: flash\n  esfuerzo: none\n  cron: 0 12 * * 1-5\n"
            "  prompt: Resume los commits de ayer: diez líneas.\n\n"
            "revision:\n  modelo: openrouter:casa/modelo:free\n  esfuerzo: low\n  cron: every 6h\n"
            "  prompt: Mira si hay tests rotos.\n  zona: Europe/Madrid\n"))
        self.assertEqual([(j["nombre"], j["proveedor"], j["modelo"], j["esfuerzo"], j["zona"]) for j in jobs],
                         [("resumen", "deepseek", "deepseek-flash", "none", "UTC"),
                          ("revision", "openrouter", "casa/modelo:free", "low", "Europe/Madrid")])
        self.assertEqual(jobs[0]["avisos"], [])
        cmds = horarios.comandos(jobs, ya={"weave-revision", "weave-viejo", "cosa-del-usuario"}, hermes="hermes")
        self.assertEqual(cmds[0], ["hermes", "cron", "create", "0 12 * * 1-5", "Resume los commits de ayer: diez líneas.",
                                   "--name", "weave-resumen", "--provider", "deepseek", "--model", "deepseek-flash",
                                   "--reasoning-effort", "none", "--timezone", "UTC"])
        self.assertEqual(cmds[1][:6], ["hermes", "cron", "edit", "weave-revision", "--schedule", "every 6h"])
        self.assertEqual(cmds[1][-2:], ["--workdir", ""])            # sin carpeta: se limpia la que tuviera
        self.assertEqual(cmds[2], ["hermes", "cron", "remove", "weave-viejo"])   # ya no está en el archivo
        self.assertEqual(len(cmds), 3)                               # lo que no es de Weave no se toca
        plan = horarios.texto_plan(jobs, cmds)
        self.assertIn("weave-resumen: 0 12 * * 1-5 (UTC) · deepseek deepseek-flash · none", plan)
        self.assertIn('"Resume los commits de ayer: diez líneas."', plan)

    def test_validacion(self):
        base = "j:\n  modelo: flash\n  esfuerzo: none\n  cron: 0 12 * * *\n  prompt: Hola.\n"
        malos = {
            "sin esfuerzo": base.replace("  esfuerzo: none\n", ""),
            "esfuerzo raro": base.replace("none", "muchísimo"),
            "modelo desconocido": base.replace("flash", "gpt-99"),
            "modelo que se cuela como opción": base.replace("flash", "openrouter:--yolo"),
            "cron malo": base.replace("0 12 * * *", "a las doce"),
            "prompt que parece una opción": base.replace("Hola.", "--yolo"),
            "clave que no existe": base + "  herramientas: todas\n",
            "nombre raro": base.replace("j:", "Mi Job:"),
            "zona rara": base + "  zona: ; rm\n",
            "ajuste suelto": "otra_cosa: 3\n" + base,
        }
        for que, texto in malos.items():
            with self.subTest(que=que), self.assertRaises(horarios.ErrorHorarios):
                horarios.leer(self.escribir(texto))
        self.assertEqual(len(horarios.leer(self.escribir(base))), 1)

    def test_avisa_de_la_hora_pico_y_respeta_lo_sensible(self):
        jobs = horarios.leer(self.escribir("j:\n  modelo: flash\n  esfuerzo: none\n  cron: 0 2 * * *\n  prompt: Hola.\n"))
        self.assertIn("hora pico de DeepSeek", jobs[0]["avisos"][0])
        sensible = self.dir / "secreto"
        sensible.mkdir()
        (sensible / ".weave-sensible").write_text("", encoding="utf-8")
        texto = f"j:\n  modelo: flash\n  esfuerzo: none\n  cron: 0 12 * * *\n  prompt: Hola.\n  carpeta: {sensible}\n"
        with self.assertRaises(horarios.ErrorHorarios):          # DeepSeek en un proyecto sensible: no
            horarios.leer(self.escribir(texto))
        jobs = horarios.leer(self.escribir(texto.replace("flash", "haiku").replace("none", "low")))
        self.assertEqual((jobs[0]["proveedor"], jobs[0]["carpeta"]), ("anthropic", str(sensible)))
        cmds = horarios.comandos(jobs)
        self.assertEqual(cmds[0][-2:], ["--workdir", str(sensible)])
        jobs = horarios.leer(self.escribir(texto.replace(str(sensible), "/no/existe/aqui")))
        self.assertIn("no existe en este equipo", jobs[0]["avisos"][0])

    def test_jobs_que_hermes_ya_tiene(self):
        self.assertEqual(horarios.existentes(self.dir), set())
        (self.dir / "cron").mkdir()
        (self.dir / "cron" / "jobs.json").write_text(json.dumps(
            {"jobs": [{"id": "a1", "name": "weave-resumen", "schedule": "0 9 * * *"}, {"id": "b2", "name": "pre-market"},
                      {"id": "c3"}]}), encoding="utf-8")
        self.assertEqual(horarios.existentes(self.dir), {"weave-resumen", "pre-market"})
        (self.dir / "cron" / "jobs.json").write_text("{roto", encoding="utf-8")
        self.assertEqual(horarios.existentes(self.dir), set())

    def test_el_comando_enseña_y_solo_aplica_si_se_pide(self):
        self.escribir("j:\n  modelo: flash\n  esfuerzo: none\n  cron: 0 12 * * *\n  prompt: Hola.\n")
        dicho, corridos = [], []

        def correr(cmd, **_):
            corridos.append(cmd)
            return SimpleNamespace(returncode=0 if "create" in cmd else 1, stdout="", stderr="no existe ese job")

        self.assertEqual(consulta.cmd_horarios(False, self.ruta, "hermes", self.dir, correr, dicho.append), 0)
        self.assertEqual(corridos, [])                                   # sin --aplicar no toca Hermes
        self.assertIn("No he cambiado nada", dicho[-1])
        self.assertEqual(consulta.cmd_horarios(True, self.ruta, "hermes", self.dir, correr, dicho.append), 0)
        self.assertEqual([c[1:3] for c in corridos], [["cron", "create"]])
        # con un job de Weave que sobra y falla al quitarlo: se dice y devuelve error
        (self.dir / "cron").mkdir()
        (self.dir / "cron" / "jobs.json").write_text(json.dumps({"jobs": [{"name": "weave-j"}, {"name": "weave-viejo"}]}),
                                                     encoding="utf-8")
        corridos.clear(); dicho.clear()
        self.assertEqual(consulta.cmd_horarios(True, self.ruta, "hermes", self.dir, correr, dicho.append), 1)
        self.assertEqual([c[2] for c in corridos], ["edit"])              # falló el primero: el remove no se intentó
        self.assertTrue(any("FALLÓ" in d for d in dicho))
        self.escribir("j:\n  modelo: gpt-99\n  esfuerzo: none\n  cron: 0 12 * * *\n  prompt: Hola.\n")
        self.assertEqual(consulta.cmd_horarios(False, self.ruta, "hermes", self.dir, correr, dicho.append), 2)


if __name__ == "__main__":
    unittest.main()
