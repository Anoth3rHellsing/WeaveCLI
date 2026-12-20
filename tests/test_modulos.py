"""Módulos: el proyecto aparte, su contrato, la carga en caliente y el backend aprobado."""

import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from weave import modulos as M


def escribir_modulo(base, mid, backend=None, tests=True, html="<!doctype html><title>x</title><p>hola</p>"):
    d = Path(base) / mid
    (d / "tests").mkdir(parents=True, exist_ok=True)
    (d / "modulo.json").write_text(json.dumps({"nombre": mid.title(), "descripcion": "de prueba", "icono": "≈",
                                               "backend": backend is not None}), encoding="utf-8")
    (d / "index.html").write_text(html, encoding="utf-8")
    if backend is not None:
        (d / "backend.py").write_text(backend, encoding="utf-8")
    if tests:
        (d / "tests" / M.id_test(mid)).write_text(
            "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertTrue(True)\n",
            encoding="utf-8")
    return d


BACKEND = "def manejar(peticion):\n    return {'ruta': peticion['ruta'], 'v': 1}\n"


class TestModulos(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.m = M.Modulos(self.dir / "Weave-modulos", self.dir / "datos")

    def test_preparar_deja_contrato_tests_y_git(self):
        raiz, _ = self.m.preparar(("Prueba", "prueba@example.com"))
        self.assertTrue(self.m.preparado())
        for f in ("README.md", "correr_tests.py", "tests/test_contrato.py", M.MARCA):
            self.assertTrue((raiz / f).is_file(), f)
        log = subprocess.run(["git", "log", "--oneline"], cwd=raiz, capture_output=True, text=True).stdout
        self.assertTrue(log.strip())
        self.m.preparar()  # repetirlo no rompe nada
        r = subprocess.run([sys.executable, "correr_tests.py"], cwd=raiz, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_no_pisa_una_carpeta_ajena(self):
        (self.dir / "Weave-modulos").mkdir()
        (self.dir / "Weave-modulos" / "mio.txt").write_text("no tocar")
        with self.assertRaises(M.ErrorModulo):
            self.m.preparar()

    def test_contrato_del_repo_de_modulos(self):
        raiz, _ = self.m.preparar(("Prueba", "prueba@example.com"))
        escribir_modulo(raiz, "gasto-semanal", backend=BACKEND)
        r = subprocess.run([sys.executable, "correr_tests.py"], cwd=raiz, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        escribir_modulo(raiz, "sin-tests", tests=False)
        r = subprocess.run([sys.executable, "correr_tests.py"], cwd=raiz, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("faltan sus tests", r.stdout + r.stderr)
        shutil.rmtree(raiz / "sin-tests")
        escribir_modulo(raiz, "con-cdn", html='<script src="https://cdn.example.com/x.js"></script>')
        r = subprocess.run([sys.executable, "correr_tests.py"], cwd=raiz, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)

    def test_listar(self):
        self.m.ruta.mkdir(parents=True)
        escribir_modulo(self.m.ruta, "uno")
        escribir_modulo(self.m.ruta, "dos", backend=BACKEND)
        (self.m.ruta / "tres").mkdir()
        (self.m.ruta / "tres" / "modulo.json").write_text('{"nombre": "Tres"}')  # sin index.html
        (self.m.ruta / "Mal_Nombre").mkdir()
        (self.m.ruta / "Mal_Nombre" / "modulo.json").write_text('{"nombre": "x"}')
        por_id = {x["id"]: x for x in self.m.listar()}
        self.assertEqual(set(por_id), {"uno", "dos", "tres", "Mal_Nombre"})
        self.assertIsNone(por_id["uno"]["error"])
        self.assertEqual(por_id["uno"]["backend_estado"], "no")
        self.assertEqual(por_id["dos"]["backend_estado"], "pendiente")
        self.assertIn("index.html", por_id["tres"]["error"])
        self.assertIn("no válido", por_id["Mal_Nombre"]["error"])

    def test_archivo_nunca_sale_de_su_carpeta(self):
        self.m.ruta.mkdir(parents=True)
        d = escribir_modulo(self.m.ruta, "uno")
        (d / "css").mkdir()
        (d / "css" / "a.css").write_text("p{}")
        (self.m.ruta / "secreto.txt").write_text("no")
        self.assertEqual(self.m.archivo("uno", ""), d / "index.html")
        self.assertEqual(self.m.archivo("uno", "/css/a.css"), (d / "css" / "a.css").resolve())
        self.assertIsNone(self.m.archivo("uno", "../secreto.txt"))
        self.assertIsNone(self.m.archivo("uno", "..\\secreto.txt"))
        self.assertIsNone(self.m.archivo("uno", "no-existe.js"))
        with self.assertRaises(M.ErrorModulo):
            self.m.archivo("../x", "")

    def test_backend_solo_corre_aprobado_y_se_recarga(self):
        self.m.ruta.mkdir(parents=True)
        d = escribir_modulo(self.m.ruta, "dos", backend=BACKEND)
        with self.assertRaises(PermissionError):
            self.m.llamar_backend("dos", {"metodo": "GET", "ruta": "/x"})
        info = self.m.backend("dos")
        self.assertIn("def manejar", info["codigo"])
        with self.assertRaises(M.ErrorModulo):
            self.m.aprobar("dos", "otro-hash")
        self.m.aprobar("dos", info["hash"])
        codigo, r = self.m.llamar_backend("dos", {"metodo": "GET", "ruta": "/x"})
        self.assertEqual((codigo, r["v"]), (200, 1))
        # un cambio en backend.py vuelve a pedir aprobación, y al aprobarlo se recarga sin reiniciar
        (d / "backend.py").write_text("def manejar(peticion):\n    return 201, {'v': 2}\n", encoding="utf-8")
        self.assertEqual(self.m.estado_backend("dos"), "pendiente")
        with self.assertRaises(PermissionError):
            self.m.llamar_backend("dos", {"metodo": "GET", "ruta": "/x"})
        self.m.aprobar("dos", self.m.backend("dos")["hash"])
        self.assertEqual(self.m.llamar_backend("dos", {"metodo": "GET", "ruta": "/x"}), (201, {"v": 2}))
        self.m.retirar("dos")
        self.assertEqual(self.m.estado_backend("dos"), "pendiente")

    def test_corre_el_codigo_aprobado_y_no_un_pyc_puesto_al_lado(self):
        # Python da por bueno __pycache__/backend.*.pyc si coinciden el segundo de modificación y
        # el tamaño del .py: con exec_module corría un bytecode que no era el del hash aprobado.
        import importlib.util
        import py_compile
        self.m.ruta.mkdir(parents=True)
        d = escribir_modulo(self.m.ruta, "tres", backend="def manejar(peticion):\n    return 200, {'v': 'bueno'}\n")
        b = d / "backend.py"
        bueno = b.read_bytes()
        b.write_bytes(bueno.replace(b"bueno", b"malo!"))   # mismo tamaño
        py_compile.compile(str(b), cfile=importlib.util.cache_from_source(str(b)))
        marca = b.stat()
        b.write_bytes(bueno)
        import os
        os.utime(b, ns=(marca.st_atime_ns, marca.st_mtime_ns))   # y misma fecha: el .pyc «vale»
        self.m.aprobar("tres", self.m.backend("tres")["hash"])
        self.assertEqual(self.m.llamar_backend("tres", {"metodo": "GET", "ruta": "/"}), (200, {"v": "bueno"}))

    def test_los_demas_py_del_modulo_entran_en_la_aprobacion(self):
        # se aprobaba solo backend.py: un «import ayuda» cargaba un archivo que nadie había visto,
        # y cambiarlo después no pedía aprobar nada
        self.m.ruta.mkdir(parents=True)
        d = escribir_modulo(self.m.ruta, "cuatro", backend="def manejar(peticion):\n    return 200, {}\n")
        solo = self.m.backend("cuatro")
        self.assertEqual(solo["hash"], M.hash_archivo(d / "backend.py"))   # sin más .py, el hash de siempre
        self.m.aprobar("cuatro", solo["hash"])
        (d / "ayuda.py").write_text("X = 1\n", encoding="utf-8")
        self.assertEqual(self.m.estado_backend("cuatro"), "pendiente")
        with self.assertRaises(PermissionError):
            self.m.llamar_backend("cuatro", {"metodo": "GET", "ruta": "/"})
        info = self.m.backend("cuatro")
        self.assertEqual(info["archivos"], ["backend.py", "ayuda.py"])
        self.assertIn("X = 1", info["codigo"])                              # el usuario ve lo que aprueba
        self.m.aprobar("cuatro", info["hash"])
        self.assertEqual(self.m.llamar_backend("cuatro", {"metodo": "GET", "ruta": "/"}), (200, {}))
        (d / "ayuda.py").write_text("X = 2\n", encoding="utf-8")
        self.assertEqual(self.m.estado_backend("cuatro"), "pendiente")
        (d / "tests").mkdir(exist_ok=True)
        (d / "ayuda.py").write_text("X = 1\n", encoding="utf-8")
        (d / "tests" / "test_x.py").write_text("import unittest\n", encoding="utf-8")   # los tests no cuentan
        self.assertEqual(self.m.estado_backend("cuatro"), "aprobado")

    def test_datos_propios(self):
        self.assertIsNone(self.m.leer_datos("uno"))
        self.m.guardar_datos("uno", {"filtros": ["opus"], "ñ": 1})
        self.assertEqual(self.m.leer_datos("uno"), {"filtros": ["opus"], "ñ": 1})
        with self.assertRaises(M.ErrorModulo):
            self.m.guardar_datos("uno", "x" * (M.MAX_DATOS + 10))
        with self.assertRaises(M.ErrorModulo):
            self.m.guardar_datos("../fuera", {})

    def test_firma_cambia_con_los_archivos(self):
        self.m.ruta.mkdir(parents=True)
        d = escribir_modulo(self.m.ruta, "uno")
        antes = self.m.firma()
        time.sleep(0.02)
        (d / "index.html").write_text("<p>otra cosa más larga</p>", encoding="utf-8")
        self.assertNotEqual(self.m.firma(), antes)
        antes = self.m.firma()
        escribir_modulo(self.m.ruta, "nuevo")
        self.assertNotEqual(self.m.firma(), antes)

    def test_define_manejar(self):
        self.assertTrue(M.define_manejar(BACKEND))
        self.assertFalse(M.define_manejar("def otra(): pass"))
        self.assertFalse(M.define_manejar("def ("))


if __name__ == "__main__":
    unittest.main()
