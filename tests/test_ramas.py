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

    def test_merge_rechazado_si_pisaria_cambios_locales_o_en_otra_rama(self):
        ruta, rama, base = ramas.crear(self.repo, 1)
        (ruta / "app.py").write_text("de la tarea\n", encoding="utf-8")
        ramas.guardar(ruta, "a")
        (self.repo / "app.py").write_text("sucio\n", encoding="utf-8")
        ok, msg = ramas.fusionar(self.repo, rama, base, "m")
        self.assertFalse(ok)
        self.assertIn("cambios sin guardar", msg)
        self.assertEqual((self.repo / "app.py").read_text(encoding="utf-8"), "sucio\n")  # no se pisó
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

    def test_todo_entra_en_la_rama_y_llega_a_main(self):
        ruta, rama, base = ramas.crear(self.repo, 8)
        (ruta / ".gitignore").write_text("dist/\n*.spec\n__pycache__/\n.env\n", encoding="utf-8")
        (ruta / "dist").mkdir()
        (ruta / "dist" / "app.exe").write_bytes(b"MZ" * 100)
        (ruta / "app.spec").write_text("spec", encoding="utf-8")
        (ruta / "__pycache__").mkdir()
        (ruta / "__pycache__" / "x.cpython-315.pyc").write_bytes(b"0")
        (ruta / ".env").write_text("CLAVE=secreta\n", encoding="utf-8")
        self.assertEqual(dict(ramas.ignorados(ruta)), {"dist/app.exe": 200, "app.spec": 4})  # sin cachés ni secretos
        self.assertTrue(ramas.guardar(ruta, "build"))
        self.assertEqual(ramas.ignorados(ruta), [])  # ya están en la rama
        seguidos = ramas.git("ls-files", cwd=ruta).stdout.split()
        self.assertIn("dist/app.exe", seguidos)
        self.assertNotIn(".env", seguidos)
        self.assertFalse(any("__pycache__" in s for s in seguidos))
        ok, _ = ramas.fusionar(self.repo, rama, base, "m")
        self.assertTrue(ok)
        self.assertTrue((self.repo / "dist" / "app.exe").exists())  # el merge lo lleva
        self.assertFalse((self.repo / ".env").exists())
        self.assertEqual(ramas.descartar(self.repo, ruta, rama), [])
        self.assertFalse((self.dir / ".weave-ramas" / "t8").exists())

    def test_sin_gitignore_no_entran_caches_ni_secretos(self):
        ruta, rama, base = ramas.crear(self.repo, 15)  # el repo de prueba no tiene .gitignore
        (ruta / "__pycache__").mkdir()
        (ruta / "__pycache__" / "app.cpython-315.pyc").write_bytes(b"0")
        (ruta / "sub" / "__pycache__").mkdir(parents=True)
        (ruta / "sub" / "__pycache__" / "m.pyc").write_bytes(b"0")
        (ruta / ".env").write_text("CLAVE=secreta", encoding="utf-8")
        (ruta / "config.key").write_text("k", encoding="utf-8")
        (ruta / "bueno.py").write_text("x = 1", encoding="utf-8")
        self.assertTrue(ramas.guardar(ruta, "vuelta"))
        seguidos = set(ramas.git("ls-files", cwd=ruta).stdout.split())
        self.assertEqual(seguidos, {"app.py", "bueno.py"})
        ramas.descartar(self.repo, ruta, rama)

    def test_merge_aunque_no_haya_cambios_y_conservando_la_rama(self):
        ruta, rama, base = ramas.crear(self.repo, 11)
        ok, _ = ramas.fusionar(self.repo, rama, base, "sin cambios")
        self.assertTrue(ok)
        ramas.descartar(self.repo, ruta, rama, borrar_rama=False)
        self.assertFalse(ruta.exists())
        self.assertIn("weave/t11", ramas.git("branch", cwd=self.repo).stdout)
        ramas.git("branch", "-D", rama, cwd=self.repo)

    def test_merge_con_main_sucio_en_otro_archivo(self):
        ruta, rama, base = ramas.crear(self.repo, 12)
        (ruta / "nuevo.txt").write_text("n", encoding="utf-8")
        ramas.guardar(ruta, "nuevo")
        (self.repo / "app.py").write_text("cambio local sin guardar\n", encoding="utf-8")
        ok, msg = ramas.fusionar(self.repo, rama, base, "m")
        self.assertTrue(ok, msg)  # no toca app.py: git deja fusionar
        self.assertEqual((self.repo / "app.py").read_text(encoding="utf-8"), "cambio local sin guardar\n")
        ramas.git("checkout", "--", "app.py", cwd=self.repo)
        ramas.descartar(self.repo, ruta, rama)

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

    def test_lineas_y_lectura_segura(self):
        ruta, rama, base = ramas.crear(self.repo, 13)
        (ruta / "app.py").write_text("print('adiós')\nprint('otra')\n", encoding="utf-8")
        (ruta / "bin.dat").write_bytes(b"\x00\x01\x02")
        ramas.guardar(ruta, "cambios")
        self.assertEqual(ramas.lineas_cambiadas(self.repo, rama, base), (2, 1))
        a = ramas.leer_archivo(ruta, "app.py")
        self.assertEqual((a["ruta"], a["binario"]), ("app.py", False))
        self.assertIn("adiós", a["texto"])
        self.assertEqual(ramas.leer_archivo(ruta, str(ruta / "app.py"))["ruta"], "app.py")  # ruta absoluta
        self.assertTrue(ramas.leer_archivo(ruta, "bin.dat")["binario"])
        for mala in ["../../../mi-app/app.py", str(self.repo / "app.py"), ".git/config", "no-existe.py", "../t99/x"]:
            with self.subTest(mala=mala):
                with self.assertRaises(ramas.ErrorGit):
                    ramas.leer_archivo(ruta, mala)
        ramas.descartar(self.repo, ruta, rama)

    def test_ultimo_cambiado(self):
        import os, time as _t
        ruta, rama, _ = ramas.crear(self.repo, 14)
        self.assertIsNone(ramas.ultimo_cambiado(ruta))  # recién creada: nada cambió
        (ruta / "a.py").write_text("a", encoding="utf-8")
        (ruta / "app.py").write_text("cambio", encoding="utf-8")
        (ruta / ".env").write_text("X=1", encoding="utf-8")
        ahora = _t.time()
        os.utime(ruta / "a.py", (ahora - 50, ahora - 50))
        os.utime(ruta / ".env", (ahora + 50, ahora + 50))  # el más nuevo, pero es secreto
        self.assertEqual(ramas.ultimo_cambiado(ruta), "app.py")
        (ruta / ".env").unlink()
        ramas.guardar(ruta, "guardado")
        self.assertIsNone(ramas.ultimo_cambiado(ruta))  # status limpio…
        self.assertEqual(ramas.ultimo_cambiado(ruta, "main"), "app.py")  # …pero la rama sí cambió
        ramas.descartar(self.repo, ruta, rama)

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
