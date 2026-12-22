"""Ramas paralelas con git worktree, sobre un repo temporal."""

import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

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
        # Sin la configuración global de git del equipo: si trae identidad (user.name/email),
        # preparar_repo no tiene que poner la del repo y da un paso menos.
        vacio = self.dir / "gitconfig-vacio"
        vacio.write_text("", encoding="utf-8")
        entorno = mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(vacio), "GIT_CONFIG_NOSYSTEM": "1"})
        entorno.start()
        self.addCleanup(entorno.stop)
        self.repo = _repo(self.dir)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _pyinstaller(self, ruta):
        """Lo que deja PyInstaller (caso de la tarea 6), más un objeto de C y un modelo 3D."""
        archivos = {"build/App/Analysis-00.toc": "t", "build/App/PYZ-00.pyz": "z", "build/App/App.pkg": "p",
                    "build/App/base_library.zip": "b", "build/App/xref-App.html": "<html>",
                    "build/App/warn-App.txt": "w", "build/App/localpycs/m.pyc": "c", "src/main.o": "o",
                    "dist/App.exe": "MZ", "App.spec": "# spec", "modelos/coche.obj": "v 0 0 0"}
        for rel, texto in archivos.items():
            (ruta / rel).parent.mkdir(parents=True, exist_ok=True)
            (ruta / rel).write_text(texto, encoding="utf-8")

    def test_guardar_no_mete_intermedios_de_compilacion(self):
        for con_gitignore in (False, True):
            with self.subTest(con_gitignore=con_gitignore):
                ruta, rama, base = ramas.crear(self.repo, 20 + con_gitignore)
                if con_gitignore:  # ignorados: entran a la fuerza, salvo los intermedios
                    (ruta / ".gitignore").write_text("build/\ndist/\n*.o\n", encoding="utf-8")
                self._pyinstaller(ruta)
                self.assertTrue(ramas.guardar(ruta, "build"))
                en_rama = set(ramas.git("ls-tree", "-r", "--name-only", rama, cwd=self.repo).stdout.split())
                self.assertIn("dist/App.exe", en_rama)  # el entregable, sí
                self.assertIn("App.spec", en_rama)
                self.assertIn("modelos/coche.obj", en_rama)  # .obj puede ser un modelo 3D
                self.assertEqual({x for x in en_rama if x.startswith("build/") or x.endswith(".o")}, set())
                ramas.descartar(self.repo, ruta, rama)

    def _candado(self, ruta, hace=0):
        """Un index.lock huérfano en el worktree, como el que deja un git que muere a medias."""
        c = Path(ramas.git("rev-parse", "--absolute-git-dir", cwd=ruta).stdout.strip()) / "index.lock"
        c.write_bytes(b"")
        if hace:
            os.utime(c, (time.time() - hace, time.time() - hace))
        return c

    def test_guardar_quita_un_candado_viejo(self):
        # Caso real (tarea 8): un index.lock de hacía una hora tumbó tres vueltas seguidas.
        ruta, rama, base = ramas.crear(self.repo, 30)
        (ruta / "nuevo.py").write_text("x = 1\n", encoding="utf-8")
        c = self._candado(ruta, hace=3600)
        with self.assertRaises(ramas.ErrorGit):  # así fallaba antes
            ramas._guardar(ruta, "sin recuperar", None, True)
        avisos = []
        self.assertTrue(ramas.guardar(ruta, "con candado", avisos=avisos))
        self.assertFalse(c.exists())
        self.assertIn("candado de git viejo", avisos[0])
        self.assertIn("nuevo.py", ramas.git("ls-tree", "-r", "--name-only", rama, cwd=self.repo).stdout)
        ramas.descartar(self.repo, ruta, rama)

    def test_candado_reciente_se_espera_y_no_se_borra(self):
        ruta, rama, base = ramas.crear(self.repo, 31)
        (ruta / "nuevo.py").write_text("x = 1\n", encoding="utf-8")
        c = self._candado(ruta)  # recién creado: puede ser de un git que sigue trabajando
        with mock.patch.object(ramas, "ESPERA_CANDADO", 0.6), self.assertRaises(ramas.ErrorGit) as e:
            ramas.guardar(ruta, "ocupado")
        self.assertIn("Otro git", str(e.exception))
        self.assertTrue(c.exists())  # no se toca
        threading.Timer(0.7, c.unlink).start()  # su dueño termina
        avisos = []
        self.assertTrue(ramas.guardar(ruta, "tras esperar", avisos=avisos))
        self.assertEqual(avisos, [])
        ramas.descartar(self.repo, ruta, rama)

    def test_lecturas_sin_candado_y_error_corto(self):
        with mock.patch.object(ramas.subprocess, "run", wraps=ramas.subprocess.run) as run:
            ramas.git("status", "--porcelain", cwd=self.repo)
        self.assertEqual(run.call_args.kwargs["env"]["GIT_OPTIONAL_LOCKS"], "0")
        with self.assertRaises(ramas.ErrorGit) as e:
            ramas.git("add", "-A", "--", "no-existe", *ramas.EXCLUSIONES_ADD, cwd=self.repo)
        mensaje = str(e.exception)
        self.assertTrue(mensaje.startswith("git add -A -- no-existe …: "), mensaje)
        self.assertNotIn("exclude", mensaje.split(": ", 1)[0])

    def test_intermedio(self):
        for rel, es in (("build/App/PYZ-00.pyz", True), ("build/x/xref-x.html", True), ("a/CMakeFiles/b.c", True),
                        ("src/x.o", True), ("dist/App.exe", False), ("build/notas.txt", False),
                        ("pkg/instalador.pkg", False), ("modelos/coche.obj", False), ("datos/1abc.pdb", False)):
            with self.subTest(rel=rel):
                self.assertEqual(ramas.intermedio(rel), es)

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

    def test_unos_tests_colgados_se_cortan_con_todo_lo_que_lanzaron(self):
        # con shell=True moría la shell y el proceso de los tests seguía vivo, escribiendo en la carpeta
        (self.repo / "cuelga.py").write_text(
            "import subprocess, sys, time\n"
            "if len(sys.argv) > 1:\n    time.sleep(4); open('sigo-vivo.txt', 'w').close()\n"
            "else:\n    subprocess.run([sys.executable, 'cuelga.py', 'nieto'])\n", encoding="utf-8")
        desde = time.monotonic()
        ok, salida = ramas.correr_tests(self.repo, "python cuelga.py && echo fin", timeout=1.5)
        self.assertFalse(ok)
        self.assertIn("se cortaron", salida)
        self.assertLess(time.monotonic() - desde, 4)   # no espera a que el nieto suelte la salida
        time.sleep(4)
        self.assertFalse((self.repo / "sigo-vivo.txt").exists())

    def test_el_commit_inicial_cuenta_archivos_y_no_palabras(self):
        d = self.dir / "con espacios"
        d.mkdir()
        (d / "mi nota de hoy.txt").write_text("x", encoding="utf-8")
        _, pasos = ramas.preparar_repo(d, identidad=("Prueba", "prueba@example.com"))
        self.assertIn("Commit inicial con 2 archivo(s).", pasos)   # la nota y el .gitignore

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

    def test_codigo_con_nombre_parecido_a_un_secreto_no_se_pierde(self):
        # «secret*» y «credentials*» a secas dejaban fuera de la rama, sin avisar, código como
        # secretaria.py: se perdía al borrar la carpeta de la tarea.
        ruta, rama, base = ramas.crear(self.repo, 21)
        (ruta / "src").mkdir()
        codigo = ["secretaria.py", "src/secretos.py", "src/credentials_form.tsx", "secret_santa.js"]
        secretos = ["secret.json", "secrets.yaml", "src/credentials", "credentials.json", "secret_key.txt",
                    "credentials-prod.json", "id_rsa", "id_rsa.pub", "id_ed25519_viejo", "sub.pem"]
        for rel in codigo + secretos:
            (ruta / rel).write_text("x", encoding="utf-8")
        self.assertTrue(ramas.guardar(ruta, "vuelta"))
        seguidos = set(ramas.git("ls-files", cwd=ruta).stdout.split())
        for rel in codigo:
            self.assertIn(rel, seguidos)
        for rel in secretos:
            self.assertNotIn(rel, seguidos)
        ramas.descartar(self.repo, ruta, rama)

    def test_archivos_ignorados_con_tildes_y_espacios_llegan_a_la_rama(self):
        # sin core.quotepath=false git escribe «pel\303\255cula.html» y esa ruta no existe en disco
        ruta, rama, base = ramas.crear(self.repo, 22)
        (ruta / ".gitignore").write_text("dist/\n", encoding="utf-8")
        (ruta / "dist").mkdir()
        (ruta / "dist" / "película.html").write_text("<html>", encoding="utf-8")
        (ruta / "dist" / "año 2026.pdf").write_bytes(b"%PDF")
        self.assertEqual(sorted(r for r, _ in ramas.ignorados(ruta)), ["dist/año 2026.pdf", "dist/película.html"])
        self.assertTrue(ramas.guardar(ruta, "build"))
        self.assertIn(ramas.ultimo_cambiado(ruta, base), ("dist/película.html", "dist/año 2026.pdf", ".gitignore"))
        seguidos = ramas.git("ls-files", cwd=ruta).stdout.splitlines()
        self.assertIn("dist/película.html", seguidos)
        self.assertIn("dist/año 2026.pdf", seguidos)
        ramas.descartar(self.repo, ruta, rama)

    def test_ignorados_no_recorre_las_caches(self):
        ruta, rama, base = ramas.crear(self.repo, 23)
        (ruta / ".gitignore").write_text("node_modules/\nsalida/\n", encoding="utf-8")
        (ruta / "node_modules" / "paquete").mkdir(parents=True)
        (ruta / "node_modules" / "paquete" / "index.js").write_text("x", encoding="utf-8")
        (ruta / "salida").mkdir()
        (ruta / "salida" / "app.bin").write_bytes(b"12")
        with mock.patch.object(Path, "rglob", side_effect=lambda self_, patron: iter(sorted(self_.glob("**/" + patron))),
                               autospec=True) as recorrido:
            self.assertEqual(ramas.ignorados(ruta), [("salida/app.bin", 2)])
        self.assertFalse(any("node_modules" in str(c.args[0]) for c in recorrido.call_args_list))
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
        # un archivo enorme: se enseña el principio y se dice cuánto pesa, sin leerlo entero
        (ruta / "largo.log").write_bytes(b"linea\n" * 100_000)
        with mock.patch.object(Path, "read_bytes", side_effect=AssertionError("no se lee entero")):
            largo = ramas.leer_archivo(ruta, "largo.log")
        self.assertEqual((largo["recortado"], largo["bytes"], len(largo["texto"])), (True, 600_000, ramas.MAX_ARCHIVO))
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

    def test_preparar_carpeta_nueva_y_carpeta_con_archivos(self):
        nueva = self.dir / "proyecto nuevo"
        with self.assertRaises(ramas.ErrorGit):
            ramas.preparar_repo(nueva)  # no existe y no se pidió crearla
        raiz, pasos = ramas.preparar_repo(nueva, crear=True, identidad=("Prueba", "p@example.com"))
        self.assertEqual(raiz, nueva.resolve())
        self.assertEqual(ramas.rama_actual(raiz), "main")
        self.assertTrue(ramas.tiene_commits(raiz))
        self.assertTrue((raiz / ".gitignore").exists())
        self.assertEqual(len(pasos), 5, pasos)  # carpeta, init, identidad, .gitignore, commit
        self.assertEqual(ramas.raiz(raiz).resolve(), raiz)  # repo propio, aunque viva dentro de otro

        suelta = self.dir / "suelta"
        (suelta / "__pycache__").mkdir(parents=True)
        (suelta / "__pycache__" / "x.pyc").write_bytes(b"0")
        (suelta / "main.py").write_text("print(1)", encoding="utf-8")
        (suelta / ".env").write_text("CLAVE=1", encoding="utf-8")
        raiz, pasos = ramas.preparar_repo(suelta, identidad=("Prueba", "p@example.com"))
        self.assertEqual(set(ramas.git("ls-files", cwd=raiz).stdout.split()), {".gitignore", "main.py"})
        self.assertIn("Commit inicial con 2 archivo(s).", pasos)
        # ya listo: no hace nada
        self.assertEqual(ramas.preparar_repo(suelta)[1], [])
        # se puede crear una rama de tarea enseguida
        ruta, rama, _ = ramas.crear(raiz, 1)
        ramas.descartar(raiz, ruta, rama)

    def test_preparar_repo_sin_commits_y_subcarpeta(self):
        vacio = self.dir / "vacio"
        vacio.mkdir()
        ramas.git("init", "-q", "-b", "main", cwd=vacio)
        ramas.git("config", "user.name", "X", cwd=vacio)
        ramas.git("config", "user.email", "x@example.com", cwd=vacio)
        (vacio / ".gitignore").write_text("propio\n", encoding="utf-8")
        raiz, pasos = ramas.preparar_repo(vacio)
        self.assertEqual(pasos, ["Commit inicial con 1 archivo(s)."])  # respeta su .gitignore e identidad
        self.assertEqual((raiz / ".gitignore").read_text(encoding="utf-8"), "propio\n")
        # carpeta DENTRO de otro repo: repo propio, el de fuera intacto
        sub = self.repo / "sub"
        sub.mkdir()
        (sub / "dentro.py").write_text("x", encoding="utf-8")
        antes = (ramas.git("rev-parse", "HEAD", cwd=self.repo).stdout, ramas.git("status", "--porcelain", cwd=self.repo).stdout)
        raiz, pasos = ramas.preparar_repo(sub, identidad=("P", "p@example.com"))
        self.assertEqual(raiz, sub.resolve())
        self.assertIn("ese repo no se toca", pasos[0])
        self.assertEqual(ramas.git("ls-files", cwd=sub).stdout.split(), [".gitignore", "dentro.py"])
        self.assertEqual(ramas.git("rev-parse", "HEAD", cwd=self.repo).stdout, antes[0])  # sin commits nuevos fuera
        self.assertFalse(ramas.git("diff", "--cached", "--name-only", cwd=self.repo).stdout)  # nada en su índice

    def test_preparar_rechaza_carpeta_personal_raiz_y_carpetas_enormes(self):
        from pathlib import Path as P
        for mala in [P.home(), P(P.home().anchor)]:
            with self.subTest(mala=mala):
                with self.assertRaises(ramas.ErrorGit):
                    ramas.preparar_repo(mala)
        grande = self.dir / "grande"
        grande.mkdir()
        viejo = ramas.MAX_ARCHIVOS_INICIAL
        ramas.MAX_ARCHIVOS_INICIAL = 3
        try:
            for i in range(5):
                (grande / f"f{i}.txt").write_text("x", encoding="utf-8")
            with self.assertRaises(ramas.ErrorGit):
                ramas.preparar_repo(grande, identidad=("P", "p@example.com"))
            self.assertFalse(ramas.tiene_commits(grande))
        finally:
            ramas.MAX_ARCHIVOS_INICIAL = viejo

    def test_detectar_tests(self):
        d = self.dir / "det"
        d.mkdir()
        self.assertIsNone(ramas.detectar_tests(d))
        (d / "test_algo.py").write_text("", encoding="utf-8")
        self.assertEqual(ramas.detectar_tests(d), "python -m unittest")
        (d / "conftest.py").write_text("", encoding="utf-8")
        self.assertEqual(ramas.detectar_tests(d), "python -m pytest")
        (d / "package.json").write_text('{"scripts": {"test": "vitest"}}', encoding="utf-8")
        self.assertEqual(ramas.detectar_tests(d), "npm test")
        t = self.dir / "det2"
        (t / "tests").mkdir(parents=True)
        (t / "tests" / "test_x.py").write_text("", encoding="utf-8")
        self.assertEqual(ramas.detectar_tests(t), "python -m unittest discover -s tests -t .")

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
