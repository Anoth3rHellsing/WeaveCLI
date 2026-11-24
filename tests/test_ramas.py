"""Ramas paralelas con git worktree, sobre un repo temporal."""

import shutil
import tempfile
import unittest
from pathlib import Path

from weave import proyecto, ramas


def _repo(dir_):
    repo = dir_ / "mi-app"
    repo.mkdir()
    ramas.git("init", "-q", "-b", "main", cwd=repo)
    ramas.git("config", "user.name", "Prueba", cwd=repo)
    ramas.git("config", "user.email", "prueba@example.com", cwd=repo)
    (repo / "app.py").write_text("print('hola')\n", encoding="utf-8")
    ramas.git("add", "-A", cwd=repo)
    ramas.git("commit", "-q", "-m", "inicio", cwd=repo)
    return repo


class TestRamas(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.repo = _repo(self.dir)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_ciclo_completo_con_merge(self):
        ruta, rama, base = ramas.crear(self.repo, 7)
        self.assertEqual((rama, base), ("weave/t7", "main"))
        self.assertEqual(ruta, self.dir / ".weave-ramas" / "t7" / "mi-app")
        (ruta / "app.py").write_text("print('adiós')\n", encoding="utf-8")
        (ruta / "nuevo.py").write_text("x = 1\n", encoding="utf-8")
        h = ramas.guardar(ruta, "Weave t7: cambia el saludo")
        self.assertTrue(h)
        self.assertIsNone(ramas.guardar(ruta, "nada"))  # sin cambios
        stat, diff = ramas.resumen_diff(self.repo, rama, base)
        self.assertIn("nuevo.py", stat)
        self.assertIn("+print('adiós')", diff)
        self.assertEqual(len(ramas.commits(self.repo, rama, base)), 1)
        # main no se tocó
        self.assertEqual((self.repo / "app.py").read_text(encoding="utf-8"), "print('hola')\n")
        ok, _ = ramas.fusionar(self.repo, rama, base, "Merge t7")
        self.assertTrue(ok)
        self.assertTrue((self.repo / "nuevo.py").exists())
        ramas.descartar(self.repo, ruta, rama)
        self.assertFalse(ruta.exists())
        self.assertNotIn("weave/t7", ramas.git("branch", cwd=self.repo).stdout)

    def test_merge_rechazado_si_main_esta_sucio_o_en_otra_rama(self):
        ruta, rama, base = ramas.crear(self.repo, 1)
        (ruta / "a.txt").write_text("a", encoding="utf-8")
        ramas.guardar(ruta, "a")
        (self.repo / "app.py").write_text("sucio\n", encoding="utf-8")
        ok, msg = ramas.fusionar(self.repo, rama, base, "m")
        self.assertFalse(ok)
        self.assertIn("cambios sin guardar", msg)
        ramas.git("checkout", "-q", "--", "app.py", cwd=self.repo)
        ramas.git("checkout", "-q", "-b", "otra", cwd=self.repo)
        ok, msg = ramas.fusionar(self.repo, rama, base, "m")
        self.assertFalse(ok)
        self.assertIn("no en 'main'", msg)

    def test_conflicto_se_aborta(self):
        ruta, rama, base = ramas.crear(self.repo, 2)
        (ruta / "app.py").write_text("rama\n", encoding="utf-8")
        ramas.guardar(ruta, "rama")
        (self.repo / "app.py").write_text("main\n", encoding="utf-8")
        ramas.git("commit", "-q", "-am", "main cambia", cwd=self.repo)
        ok, msg = ramas.fusionar(self.repo, rama, base, "m")
        self.assertFalse(ok)
        self.assertIn("Conflicto", msg)
        self.assertTrue(ramas.limpio(self.repo))  # el merge se deshizo

    def test_repo_sin_commits(self):
        vacio = self.dir / "vacio"
        vacio.mkdir()
        ramas.git("init", "-q", cwd=vacio)
        with self.assertRaises(ramas.ErrorGit):
            ramas.crear(vacio, 3)
        self.assertFalse(ramas.es_repo(self.dir / "no-existe"))

    def test_tests_del_proyecto(self):
        ok, salida = ramas.correr_tests(self.repo, "python -c \"print('verde')\"")
        self.assertTrue(ok)
        self.assertIn("verde", salida)
        ok, _ = ramas.correr_tests(self.repo, "python -c \"import sys; sys.exit(3)\"")
        self.assertFalse(ok)

    def test_ignorados_se_detectan_y_se_copian(self):
        ruta, rama, base = ramas.crear(self.repo, 8)
        (ruta / ".gitignore").write_text("dist/\n*.spec\n__pycache__/\n", encoding="utf-8")
        (ruta / "dist").mkdir()
        (ruta / "dist" / "app.exe").write_bytes(b"MZ" * 100)
        (ruta / "app.spec").write_text("spec", encoding="utf-8")
        (ruta / "__pycache__").mkdir()
        (ruta / "__pycache__" / "x.cpython-315.pyc").write_bytes(b"0")
        ramas.guardar(ruta, "build")
        ign = dict(ramas.ignorados(ruta))
        self.assertEqual(set(ign), {"dist/app.exe", "app.spec"})  # sin cachés
        self.assertEqual(ign["dist/app.exe"], 200)
        ok, _ = ramas.fusionar(self.repo, rama, base, "m")
        self.assertTrue(ok)
        self.assertFalse((self.repo / "dist" / "app.exe").exists())  # el merge no lo lleva
        self.assertEqual(ramas.copiar(ruta, self.repo, list(ign) + ["../fuera.txt"]), 2)
        self.assertTrue((self.repo / "dist" / "app.exe").exists())
        self.assertEqual(ramas.descartar(self.repo, ruta, rama), [])
        self.assertFalse((self.dir / ".weave-ramas" / "t8").exists())

    def test_barrer_restos_de_tareas_cerradas(self):
        ruta, rama, _ = ramas.crear(self.repo, 9)
        viva = ruta
        resto = self.dir / ".weave-ramas" / "t5" / "mi-app"
        (resto / "dist").mkdir(parents=True)
        (resto / "dist" / "app.exe").write_bytes(b"x")
        borradas, fallidas = ramas.barrer(self.repo)
        self.assertEqual((borradas, fallidas), ([str(resto)], []))
        self.assertFalse((self.dir / ".weave-ramas" / "t5").exists())
        self.assertTrue(viva.exists())  # un worktree vivo no se toca
        ramas.descartar(self.repo, ruta, rama)
        self.assertEqual(ramas.barrer(self.repo), ([], []))

    def test_tests_sin_colores(self):
        self.assertEqual(ramas.sin_ansi("\x1b[32mOK\x1b[0m"), "OK")
        ok, salida = ramas.correr_tests(self.repo, "python -c \"print('\\x1b[32mverde\\x1b[0m')\"")
        self.assertEqual(salida, "verde")

    def test_worktree_cuenta_como_su_proyecto(self):
        ruta, rama, _ = ramas.crear(self.repo, 4)
        self.assertEqual(proyecto.carpeta_principal(ruta).resolve(), self.repo.resolve())
        self.assertEqual(proyecto.describir(str(ruta)), ("mi-app", False))
        (self.repo / ".weave-sensible").write_text("", encoding="utf-8")
        self.assertEqual(proyecto.describir(str(ruta)), ("mi-app", True))  # marca del repo principal
        self.assertEqual(proyecto.carpeta_principal(self.repo), self.repo)
        ramas.descartar(self.repo, ruta, rama)


if __name__ == "__main__":
    unittest.main()
