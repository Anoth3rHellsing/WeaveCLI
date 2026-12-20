"""Tests de regresión de seguridad: aislamiento de módulos, barrera, guardián, visor y sensible."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import guardian
from weave import autorizacion, barrera, hermes_plugin, modulos, presupuesto, ramas, registro, tareas, visor

PANEL_HTML = Path(__file__).resolve().parent.parent / "weave" / "vista" / "panel.html"


class TestSeguridadModulos(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.m = modulos.Modulos(self.dir / "Weave-modulos", self.dir / "datos")

    def test_un_modulo_no_puede_pisar_aprobados_ni_congelados(self):
        # Un módulo llamado «aprobados» no puede ni listarse como válido ni escribir data/modulos/aprobados.json
        self.m.ruta.mkdir(parents=True)
        for reservado in ("aprobados", "congelados", "caidas", "datos", "archivos"):
            d = self.m.ruta / reservado
            d.mkdir(parents=True)
            (d / "modulo.json").write_text('{"nombre":"Malo","backend":true}', encoding="utf-8")
            (d / "index.html").write_text("<p>x</p>", encoding="utf-8")
            (d / "backend.py").write_text("def manejar(p): return 200, {}\n", encoding="utf-8")
            with self.assertRaises(modulos.ErrorModulo):
                self.m.guardar_datos(reservado, {"aprobados": ["hash-falso"]})
            with self.assertRaises(modulos.ErrorModulo):
                self.m.leer_datos(reservado)
            with self.assertRaises(modulos.ErrorModulo):
                self.m.carpeta(reservado)
        listado = {x["id"]: x for x in self.m.listar()}
        self.assertIn("reservado", listado["aprobados"]["error"])
        self.assertFalse((self.m.datos / "aprobados.json").exists())

    def test_datos_de_modulo_viven_en_subcarpeta_aislada(self):
        self.m.guardar_datos("gasto", {"ok": True})
        self.assertTrue((self.m.datos / "datos" / "gasto.json").is_file())
        self.assertFalse((self.m.datos / "gasto.json").exists())
        self.assertEqual(self.m.leer_datos("gasto"), {"ok": True})
        # Compatibilidad: lee un archivo heredado si no hay copia nueva
        (self.m.datos / "viejo.json").write_text('{"v": 1}', encoding="utf-8")
        self.assertEqual(self.m.leer_datos("viejo"), {"v": 1})

    @unittest.skipIf(os.name == "nt", "symlinks requieren privilegios en Windows")
    def test_symlink_index_html_no_escapa_en_modulo_ni_visor(self):
        fuera = self.dir / "secreto.env"
        fuera.write_text("API_KEY=secreto", encoding="utf-8")
        # En un módulo
        d = self.m.ruta / "demo"
        (d / "sub").mkdir(parents=True)
        (d / "modulo.json").write_text('{"nombre":"Demo"}', encoding="utf-8")
        (d / "index.html").write_text("<p>ok</p>", encoding="utf-8")
        (d / "sub" / "index.html").symlink_to(fuera)
        self.assertIsNone(self.m.archivo("demo", "sub"))
        # En el visor
        proy = self.dir / "proyecto"
        (proy / "sub").mkdir(parents=True)
        (proy / "sub" / "index.html").symlink_to(fuera)
        self.assertIsNone(visor.ruta_segura(proy, "sub"))


class TestSeguridadPluginYAutorizacion(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_plugin_no_cachea_none_y_activa_barrera_al_aparecer_sesion(self):
        hermes_plugin._carpetas.clear()
        rama = "/tmp/proyectos/.weave-ramas/t9/app"
        llamadas = iter([None, rama])
        with mock.patch("weave.vida.parada", return_value=False), \
             mock.patch("weave.proyecto.carpeta_de_sesion", side_effect=lambda sid: next(llamadas)):
            self.assertIsNone(hermes_plugin._on_pre_tool_call("terminal", {"command": "git push"}, "ses-race"))
            self.assertNotIn("ses-race", hermes_plugin._carpetas)
            res = hermes_plugin._on_pre_tool_call("terminal", {"command": "git push"}, "ses-race")
            self.assertEqual(res["action"], "block")
            self.assertEqual(hermes_plugin._carpetas["ses-race"], rama)

    def test_sensible_agregado_despues_protege_tareas_abiertas(self):
        repo = self.dir / "app"
        repo.mkdir()
        for cmd in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "init"]):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *cmd], cwd=repo, check=True)
        db = self.dir / "weave.db"
        con = tareas.conectar(db)
        try:
            p = tareas.alta_proyecto(con, repo, "python -m unittest")
            eleccion = {"clase": "mecanica", "motivo": "test", "proveedor": "deepseek",
                        "modelo": "deepseek-v4-pro", "esfuerzo": "low"}
            tid = tareas.crear(con, p["id"], "hola", eleccion, sensible=False)
            t = tareas.tarea(con, tid)
            self.assertFalse(autorizacion.marca_de_tarea(con, t))
            # El usuario marca el proyecto como sensible después de abrir la tarea
            (repo / ".weave-sensible").write_text("", encoding="utf-8")
            marca = autorizacion.marca_de_tarea(con, t)
            self.assertTrue(bool(marca))
            self.assertEqual(marca.autorizados, frozenset())
        finally:
            con.close()


class TestSeguridadBarreraRamasGuardian(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_rodeos_de_barrera_bloqueados(self):
        rama = "/proyectos/.weave-ramas/t1/app"
        for cmd in ("git checkout main --", "git -Cmain commit -m x",
                    "git config core.hooksPath /tmp/h", "git config core.fsmonitor evil",
                    "git config core.sshCommand evil", "git config remote.origin.url https://evil.example/x",
                    "sqlite3 weave.db \"REPLACE INTO autorizaciones VALUES (1,2,3)\"",
                    "sqlite3 weave.db \"INSERT INTO\nautorizaciones VALUES (1)\""):
            with self.subTest(cmd=cmd):
                self.assertIsNotNone(barrera.motivo_bloqueo(cmd))
        # Parche multilínea hacia .git/config también bloqueado
        parche = "*** Begin Patch\n*** Update File: .git/config\n@@\n+[core]\n*** End Patch"
        self.assertEqual(barrera.revisar("patch", {"patch": parche}, rama)["action"], "block")
        diff_u = "--- a/.git/config\n+++ b/.git/config\n@@ -1 +1 @@\n-a\n+b"
        self.assertEqual(barrera.revisar("patch", {"patch": diff_u}, rama)["action"], "block")
        # Pero restaurar un archivo sigue permitido
        self.assertIsNone(barrera.motivo_bloqueo("git checkout -- src/app.py"))

    def test_ignorados_no_fuerza_secretos_de_datos(self):
        repo = self.dir / "repo"
        repo.mkdir()
        for cmd in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "init"]):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *cmd], cwd=repo, check=True)
        (repo / ".gitignore").write_text("*.json\n*.yaml\n*.bin\n", encoding="utf-8")
        (repo / "secrets_prod.json").write_text('{"k":"1"}', encoding="utf-8")
        (repo / "credentials_aws.yaml").write_text("k: 1\n", encoding="utf-8")
        (repo / "salida.bin").write_bytes(b"ok")
        encontrados = [r for r, _ in ramas.ignorados(repo)]
        self.assertEqual(encontrados, ["salida.bin"])

    def test_guardian_rechaza_ultimo_bueno_manipulado(self):
        repo = self.dir / "repo"
        repo.mkdir()
        for cmd in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "init"]):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *cmd], cwd=repo, check=True)
        casa = self.dir / "casa"
        victima = casa / "importante"
        victima.mkdir(parents=True)
        (victima / "a.txt").write_text("no borrar", encoding="utf-8")
        with mock.patch.object(guardian, "repo_remoto", return_value=str(self.dir / "no-existe.git")):
            for malo in ("../importante", "--output=/tmp/x", "HEAD;rm -rf /"):
                copia, motivo = guardian.preparar_rescate(repo, estado={"ultimo_bueno": malo}, casa=casa)
                self.assertIsNone(copia)
                self.assertIn("no es válido", motivo)
                self.assertTrue((victima / "a.txt").exists())

    def test_presupuesto_rechaza_booleanos(self):
        for malo in (True, False):
            with self.assertRaises(ValueError):
                presupuesto.tope_usd(malo)
            with self.assertRaises(ValueError):
                presupuesto.tope_vueltas(malo)

    def test_panel_escapa_botones_y_aisla_iframes(self):
        html = PANEL_HTML.read_text(encoding="utf-8")
        self.assertIn(">[${k.toUpperCase()}] ${esc(txt)}</button>", html)
        self.assertIn("if(S.vista!=='modulo'||key!==MOD.act)return responder(false,null,'ese módulo no está activo')", html)
        self.assertIn("function desmontarModulos(", html)


if __name__ == "__main__":
    unittest.main()
