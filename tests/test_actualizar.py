"""Actualizaciones desde GitHub: detección por etiquetas y fusión en main. El «GitHub» es un repo local."""

import importlib.util
import os
import shutil
import subprocess
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

from weave import actualizar, github, ramas

RAIZ = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("publicar", RAIZ / "instalar" / "publicar.py")
publicar = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publicar)


def git(repo, *args):
    r = subprocess.run(["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@localhost", *args],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise AssertionError(f"git {args}: {r.stderr or r.stdout}")
    return r.stdout.strip()


def version_py(v):
    return f'"""La versión."""\n\nVERSION = "{v}"\nREPO = "x/y"\n'


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="act_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        # El «GitHub»: un repo desnudo. El que publica trabaja en `dev` y sube ahí.
        self.remoto = self.tmp / "remoto.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.remoto)], check=True)
        self.dev = self.tmp / "dev"
        (self.dev / "weave").mkdir(parents=True)
        (self.dev / "weave" / "version.py").write_text(version_py("0.1.0"), encoding="utf-8")
        (self.dev / "weave" / "nucleo.py").write_text("A = 1\n", encoding="utf-8")
        (self.dev / ".gitignore").write_text("data/\n", encoding="utf-8")
        git(self.dev, "init", "-q", "-b", "main")
        git(self.dev, "config", "user.name", "Test")
        git(self.dev, "config", "user.email", "test@localhost")
        self.publica("0.1.0", primera=True)

    def publica(self, version, archivo=None, texto=None, primera=False):
        (self.dev / "weave" / "version.py").write_text(version_py(version), encoding="utf-8")
        if archivo:
            (self.dev / archivo).write_text(texto, encoding="utf-8")
        git(self.dev, "add", "-A")
        git(self.dev, "commit", "-q", "-m", f"Versión {version}")
        git(self.dev, "tag", "-a", f"v{version}", "-m", f"Weave {version}")
        git(self.dev, "push", "-q", str(self.remoto), "main", f"v{version}")

    def clon(self, nombre="copia"):
        c = self.tmp / nombre
        subprocess.run(["git", "clone", "-q", str(self.remoto), str(c)], check=True)
        git(c, "config", "user.name", "Test")
        git(c, "config", "user.email", "test@localhost")
        return c


class TestDeteccion(Base):
    def test_al_dia_y_luego_hay_version_nueva(self):
        c = self.clon()
        e = actualizar.estado(c, repo=str(self.remoto), forzar=True)
        self.assertEqual((e["local"], e["ultima"], e["hay"], e["error"], e["con_git"]), ("0.1.0", "0.1.0", False, None, True))
        self.publica("0.2.0", "weave/nucleo.py", "A = 2\n")
        self.publica("0.10.0", "weave/nucleo.py", "A = 3\n")          # 0.10 es mayor que 0.2
        e = actualizar.estado(c, repo=str(self.remoto), forzar=True)
        self.assertEqual((e["ultima"], e["hay"]), ("0.10.0", True))

    def test_sin_forzar_no_espera_a_la_red_y_usa_lo_guardado(self):
        c = self.clon()
        e = actualizar.estado(c, repo=str(self.remoto), en_segundo_plano=False)
        self.assertEqual((e["ultima"], e["hay"], e["comprobado"]), (None, False, None))    # nunca se miró
        actualizar.comprobar(c, str(self.remoto), ahora=1000.0)
        self.publica("0.2.0")
        e = actualizar.estado(c, repo=str(self.remoto), ahora=1000.0 + 60, en_segundo_plano=False)
        self.assertEqual((e["ultima"], e["hay"]), ("0.1.0", False))                       # lo guardado, aún fresco

    def test_lo_viejo_se_refresca_en_segundo_plano(self):
        c = self.clon()
        actualizar.comprobar(c, str(self.remoto), ahora=1000.0)
        self.publica("0.2.0")
        e = actualizar.estado(c, repo=str(self.remoto), ahora=1000.0 + actualizar.CADA + 1)
        self.assertEqual(e["ultima"], "0.1.0")                                            # contesta ya, sin esperar
        for _ in range(100):
            if actualizar.estado(c, repo=str(self.remoto), ahora=2000.0, en_segundo_plano=False)["ultima"] == "0.2.0":
                break
            time.sleep(0.1)
        self.assertTrue(actualizar.estado(c, repo=str(self.remoto), en_segundo_plano=False)["hay"])

    def test_sin_acceso_no_rompe_y_lo_dice(self):
        c = self.clon()
        e = actualizar.estado(c, repo=str(self.tmp / "no-existe"), forzar=True)
        self.assertFalse(e["hay"])
        self.assertTrue(e["error"])
        self.assertEqual(e["local"], "0.1.0")

    def test_una_copia_sin_git_lo_dice(self):
        suelta = self.tmp / "suelta"
        shutil.copytree(self.dev, suelta, ignore=shutil.ignore_patterns(".git"))
        e = actualizar.estado(suelta, repo=str(self.remoto), forzar=True)
        self.assertEqual((e["local"], e["con_git"]), ("0.1.0", False))
        with self.assertRaises(ramas.ErrorGit) as c:
            actualizar.aplicar(suelta, repo=str(self.remoto))
        self.assertIn("no es un repositorio git", str(c.exception))


class TestAplicar(Base):
    def test_avance_directo(self):
        c = self.clon()
        self.publica("0.2.0", "weave/nucleo.py", "A = 2\n")
        r = actualizar.aplicar(c, repo=str(self.remoto))
        self.assertEqual(r, {"de": "0.1.0", "a": "0.2.0", "como": "avance directo"})
        self.assertEqual((c / "weave" / "nucleo.py").read_text(encoding="utf-8").strip(), "A = 2")
        self.assertEqual(actualizar.aplicar(c, repo=str(self.remoto))["como"], "al día")
        self.assertFalse(actualizar.estado(c, repo=str(self.remoto), en_segundo_plano=False)["hay"])

    def test_con_mejoras_propias_se_fusiona(self):
        c = self.clon()
        (c / "weave" / "mio.py").write_text("MIO = 1\n", encoding="utf-8")       # una mejora del núcleo hecha aquí
        git(c, "add", "-A")
        git(c, "commit", "-q", "-m", "mejora propia")
        self.publica("0.2.0", "weave/nucleo.py", "A = 2\n")
        r = actualizar.aplicar(c, repo=str(self.remoto))
        self.assertEqual((r["a"], r["como"]), ("0.2.0", "merge con tus cambios"))
        self.assertTrue((c / "weave" / "mio.py").exists())
        self.assertEqual((c / "weave" / "nucleo.py").read_text(encoding="utf-8").strip(), "A = 2")

    def test_si_choca_no_toca_nada(self):
        c = self.clon()
        (c / "weave" / "nucleo.py").write_text("A = 99  # cambio propio\n", encoding="utf-8")
        git(c, "add", "-A")
        git(c, "commit", "-q", "-m", "cambio propio en el mismo sitio")
        antes = git(c, "rev-parse", "HEAD")
        self.publica("0.2.0", "weave/nucleo.py", "A = 2\n")
        with self.assertRaises(ramas.ErrorGit) as e:
            actualizar.aplicar(c, repo=str(self.remoto))
        self.assertIn("choca con cambios propios", str(e.exception))
        self.assertEqual(git(c, "rev-parse", "HEAD"), antes)
        self.assertEqual(git(c, "status", "--porcelain"), "")
        self.assertEqual(actualizar.version_local(c), "0.1.0")

    def test_no_se_actualiza_con_cambios_sueltos_ni_fuera_de_main(self):
        c = self.clon()
        self.publica("0.2.0")
        (c / "weave" / "nucleo.py").write_text("A = 5\n", encoding="utf-8")
        with self.assertRaises(ramas.ErrorGit) as e:
            actualizar.aplicar(c, repo=str(self.remoto))
        self.assertIn("cambios sin guardar", str(e.exception))
        git(c, "checkout", "-q", "--", ".")
        git(c, "checkout", "-q", "-b", "otra")
        with self.assertRaises(ramas.ErrorGit) as e:
            actualizar.aplicar(c, repo=str(self.remoto))
        self.assertIn("no en 'main'", str(e.exception))

    def test_una_copia_de_paquete_no_comparte_historial(self):
        suelta = self.tmp / "paquete"
        shutil.copytree(self.dev, suelta, ignore=shutil.ignore_patterns(".git"))
        git(suelta, "init", "-q", "-b", "main")
        git(suelta, "add", "-A")
        git(suelta, "commit", "-q", "-m", "Inicio del proyecto (alta en Weave)")
        self.publica("0.2.0")
        with self.assertRaises(ramas.ErrorGit) as e:
            actualizar.aplicar(suelta, repo=str(self.remoto))
        self.assertIn("no comparte historial", str(e.exception))


class TestGitHub(unittest.TestCase):
    def test_solo_github_o_carpetas(self):
        self.assertEqual(github.url("Dueño1/Repo.x".replace("ñ", "n")), "https://github.com/Dueno1/Repo.x.git")
        self.assertEqual(github.url("https://github.com/a/b.git"), "https://github.com/a/b.git")
        self.assertEqual(github.url("https://github.com/a/b/"), "https://github.com/a/b.git")
        self.assertEqual(github.pagina("a/b"), "https://github.com/a/b")
        self.assertEqual(github.nombre("https://github.com/a/Mi-Repo"), "Mi-Repo")
        for malo in ("git@github.com:a/b.git", "https://gitlab.com/a/b", "http://github.com/a/b", "file:///c/x",
                     "--upload-pack=calc", "ext::sh -c x", "https://github.com/a", "a/b/c", "", None):
            with self.subTest(malo=malo):
                with self.assertRaises(github.ErrorGitHub):
                    github.url(malo)
        with self.assertRaises(github.ErrorGitHub):
            github.url(str(RAIZ), local=False)

    def test_versiones(self):
        self.assertEqual(github.version_tupla("v1.2.3"), (1, 2, 3))
        self.assertEqual(github.version_tupla("0.10.0"), (0, 10, 0))
        for malo in ("1.2", "v1.2.3-beta", "latest", "", None):
            self.assertIsNone(github.version_tupla(malo))

    def test_los_errores_dicen_que_hacer_y_git_no_pregunta(self):
        self.assertIn("gh auth login", github.explicar("fatal: could not read Username for 'https://github.com': terminal prompts disabled"))
        self.assertIn("gh auth login", github.explicar("remote: Repository not found."))
        self.assertIn("No hay conexión", github.explicar("fatal: unable to access 'https://github.com/a/b/': Could not resolve host"))
        r = github.git("config", "--get", "core.bare", check=False)     # cualquier orden: lo que importa es el entorno
        self.assertIsNotNone(r)


class TestPublicar(Base):
    def test_publica_version_etiqueta_y_paquete(self):
        # El repo que publica necesita parecerse a Weave lo justo para que el paquete se arme.
        for rel, texto in {"weave/__init__.py": "", "instalar/windows/instalar.ps1": "# x\n",
                           "instalar/windows/paquete/INSTALAR.cmd": "@echo off\n"}.items():
            (self.dev / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.dev / rel).write_text(texto, encoding="utf-8")
        git(self.dev, "add", "-A")
        git(self.dev, "commit", "-q", "-m", "Añade el instalador")
        dicho = []
        r = publicar.publicar("0.2.0", "Notas a mano", repo=self.dev, destino=str(self.remoto), sin_tests=True,
                              entorno={}, con_gh=False, decir=dicho.append)
        self.assertEqual((r["version"], r["tag"]), ("0.2.0", "v0.2.0"))
        self.assertEqual(github.etiquetas(str(self.remoto))[-1], ((0, 2, 0), "v0.2.0"))
        self.assertEqual(actualizar.version_local(self.dev), "0.2.0")
        self.assertIn("Notas a mano", git(self.dev, "tag", "-l", "-n9", "v0.2.0"))
        with zipfile.ZipFile(r["zip"]) as z:
            self.assertIn(b'VERSION = "0.2.0"', z.read("Weave-paquete/Weave/weave/version.py"))
        self.assertEqual(git(self.remoto, "rev-parse", "main"), git(self.dev, "rev-parse", "HEAD"))
        c = self.clon()
        self.assertEqual(actualizar.version_local(c), "0.2.0")

    def test_se_niega_si_la_version_no_sube_o_hay_cambios(self):
        for v, trozo in (("0.1.0", "ya existe"), ("0.0.9", "tiene que ser mayor"), ("uno", "X.Y.Z")):
            with self.subTest(v=v):
                with self.assertRaises(publicar.ErrorPublicar) as e:
                    publicar.publicar(v, repo=self.dev, destino=str(self.remoto), sin_tests=True, entorno={}, con_gh=False, decir=lambda _: None)
                self.assertIn(trozo, str(e.exception))
        (self.dev / "weave" / "nucleo.py").write_text("A = 7\n", encoding="utf-8")
        with self.assertRaises(publicar.ErrorPublicar) as e:
            publicar.publicar("0.3.0", repo=self.dev, destino=str(self.remoto), sin_tests=True, entorno={}, con_gh=False, decir=lambda _: None)
        self.assertIn("cambios sin commit", str(e.exception))

    def test_una_clave_en_un_commit_antiguo_bloquea_la_subida(self):
        secreto = "clave-vieja-de-prueba-0123456789"
        env = self.tmp / ".env"
        env.write_text(f"ANTHROPIC_API_KEY={secreto}\n", encoding="utf-8")
        (self.dev / "weave" / "desliz.py").write_text(f'K = "{secreto}"\n', encoding="utf-8")
        git(self.dev, "add", "-A")
        git(self.dev, "commit", "-q", "-m", "desliz")
        git(self.dev, "rm", "-q", "weave/desliz.py")            # borrarlo después no lo quita del historial
        git(self.dev, "commit", "-q", "-m", "lo quito")
        antes = git(self.remoto, "rev-parse", "main")
        with self.assertRaises(publicar.ErrorPublicar) as e:
            publicar.publicar("0.2.0", repo=self.dev, destino=str(self.remoto), sin_tests=True, ruta_env=env, entorno={},
                              con_gh=False, decir=lambda _: None)
        self.assertIn("weave/desliz.py", str(e.exception))
        self.assertIn("ANTHROPIC_API_KEY", str(e.exception))
        self.assertNotIn(secreto, str(e.exception))
        self.assertEqual(git(self.remoto, "rev-parse", "main"), antes)
        self.assertEqual(github.etiquetas(str(self.remoto))[-1][1], "v0.1.0")

    def test_simular_no_sube_nada(self):
        dicho = []
        r = publicar.publicar("0.2.0", repo=self.dev, destino=str(self.remoto), sin_tests=True, simular=True, entorno={},
                              con_gh=False, decir=dicho.append)
        self.assertTrue(r["simulado"])
        self.assertEqual(github.etiquetas(str(self.remoto))[-1][1], "v0.1.0")
        self.assertEqual(actualizar.version_local(self.dev), "0.1.0")
        self.assertTrue(any("[simular]" in d for d in dicho))


if __name__ == "__main__":
    unittest.main()
