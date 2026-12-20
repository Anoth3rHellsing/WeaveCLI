"""El guardián de arranque: modo seguro, copia de rescate y post mortem, con un Weave de mentira que se rompe a propósito."""

import importlib.util
import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.request
import zipfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("guardian_bajo_prueba", RAIZ / "guardian.py")
guardian = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guardian)

# Un cliente de mentira. Qué hace lo deciden archivos de su carpeta:
#   ROTO              no arranca nunca
#   ROTO_CON_MODULOS  no arranca salvo con los módulos congelados
#   OCUPADO           sale con 3, como cuando el puerto ya es de otro Weave
#   CAE               arranca y a los 0,4 s se cae (salvo con los módulos congelados)
#   data/weave.db     si no es una base SQLite sana, no arranca
FALSO = r'''
import json, os, sqlite3, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
R = Path(__file__).resolve().parent.parent
congelados = os.environ.get("WEAVE_MODULOS_CONGELADOS") == "todos"
puerto = int(sys.argv[sys.argv.index("--puerto") + 1])
if (R / "OCUPADO").exists():
    print("Weave ya está abierto"); sys.exit(3)
if (R / "ROTO").exists() or ((R / "ROTO_CON_MODULOS").exists() and not congelados):
    raise ImportError("no se puede importar weave.servidor: roto a proposito")
db = R / "data" / "weave.db"
if db.exists():
    con = sqlite3.connect(str(db)); assert con.execute("PRAGMA quick_check").fetchone()[0] == "ok"; con.close()
class M(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        nota = R / "data" / "nota.txt"
        d = {"raiz": str(R), "reparar": os.environ.get("WEAVE_REPARAR"), "congelados": congelados,
             "modulos": os.environ.get("WEAVE_MODULOS"), "nota": nota.read_text() if nota.exists() else None}
        b = json.dumps(d).encode(); self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
        if self.path.startswith("/salir"):
            threading.Thread(target=lambda: (time.sleep(0.2), os._exit(int(self.path.split("=")[1]))), daemon=True).start()
srv = ThreadingHTTPServer(("127.0.0.1", puerto), M)
if (R / "CAE").exists() and not congelados:
    threading.Thread(target=lambda: (time.sleep(0.4), os._exit(5)), daemon=True).start()
print("Weave de mentira en", puerto, flush=True)
srv.serve_forever()
'''


def git(repo, *args):
    r = subprocess.run(["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@localhost", *args],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise AssertionError(f"git {args}: {r.stderr or r.stdout}")
    return r.stdout.strip()


def puerto_libre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="guard_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = self.tmp / "Weave"
        (self.repo / "weave").mkdir(parents=True)
        (self.repo / "weave" / "__init__.py").write_text("", encoding="utf-8")
        (self.repo / "weave" / "__main__.py").write_text(FALSO, encoding="utf-8")
        (self.repo / "weave" / "version.py").write_text('VERSION = "0.2.0"\nREPO = os.environ.get("WEAVE_REPO") or "nadie/nada"\n', encoding="utf-8")
        shutil.copyfile(RAIZ / "guardian.py", self.repo / "guardian.py")
        (self.repo / ".gitignore").write_text("data/\n__pycache__/\n", encoding="utf-8")  # como el real: python deja su caché al arrancar
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "bueno")
        self.bueno = git(self.repo, "rev-parse", "HEAD")
        self.casa = self.tmp / "casa"
        self.puerto = puerto_libre()
        self.codigo = None
        self._espera = guardian.ESPERA_SANO
        guardian.ESPERA_SANO = 20
        self.addCleanup(setattr, guardian, "ESPERA_SANO", self._espera)
        self._ventana, self._max = guardian.CAIDAS_VENTANA, guardian.CAIDAS_MAX
        self.addCleanup(setattr, guardian, "CAIDAS_MAX", self._max)

    def vigilar(self):
        def tarea():
            self.codigo = guardian.vigilar(self.repo, self.puerto, 0, casa=self.casa)
        self.hilo = threading.Thread(target=tarea, daemon=True)
        self.hilo.start()
        self.addCleanup(self.apagar)

    def pedir(self, ruta="/api/modelos", plazo=60):
        fin = time.time() + plazo
        while time.time() < fin:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.puerto}{ruta}", timeout=3) as r:
                    return json.loads(r.read())
            except OSError:
                if not self.hilo.is_alive():
                    return None
                time.sleep(0.3)
        return None

    def esperar_modo(self, modo, plazo=60):
        fin = time.time() + plazo
        while time.time() < fin:
            if guardian.leer_estado(self.repo).get("modo") == modo:
                return guardian.leer_estado(self.repo)
            time.sleep(0.2)
        self.fail(f"no llegó al modo {modo}: {guardian.leer_estado(self.repo)}")

    def apagar(self):
        if self.hilo.is_alive():
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{self.puerto}/salir=0", timeout=3).read()
            except OSError:
                pass
            self.hilo.join(20)

    def rompe(self, archivo="ROTO"):
        (self.repo / archivo).write_text("x", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", f"una actualización que rompe ({archivo})")


class TestArranque(Base):
    def test_si_arranca_apunta_el_commit_bueno_y_sale_cuando_el_cliente_sale(self):
        self.vigilar()
        d = self.pedir()
        self.assertEqual((d["congelados"], d["reparar"]), (False, None))
        e = self.esperar_modo("normal")
        self.assertEqual((e["ultimo_bueno"], e["ultimo_bueno_limpio"]), (self.bueno, True))
        self.pedir("/salir=0")
        self.hilo.join(20)
        self.assertEqual(self.codigo, 0)

    def test_si_el_puerto_es_de_otro_weave_no_hace_nada_mas(self):
        (self.repo / "OCUPADO").write_text("x", encoding="utf-8")
        self.assertEqual(guardian.vigilar(self.repo, self.puerto, 0, casa=self.casa), 3)
        self.assertEqual(guardian.leer_estado(self.repo), {})
        self.assertFalse((self.casa / "rescate").exists())

    def test_si_no_arranca_con_modulos_los_congela(self):
        (self.repo / "ROTO_CON_MODULOS").write_text("x", encoding="utf-8")
        self.vigilar()
        d = self.pedir()
        self.assertTrue(d["congelados"])
        self.assertEqual(d["raiz"], str(self.repo))            # es la instalación de verdad, no una copia
        e = self.esperar_modo("modulos_congelados")
        self.assertIn("los congelé", e["motivo"])
        self.assertIn("roto a proposito", e["traza"])           # lo que dijo el arranque que falló
        self.assertNotIn("ultimo_bueno", e)                     # un arranque a medias no cuenta como bueno

    def test_si_se_cae_varias_veces_seguidas_congela_los_modulos(self):
        guardian.CAIDAS_MAX = 2
        (self.repo / "CAE").write_text("x", encoding="utf-8")
        self.vigilar()
        e = self.esperar_modo("modulos_congelados")
        self.assertIn("se cayó 2 veces", e["motivo"])
        self.assertTrue(self.pedir()["congelados"])
        self.assertEqual(e["ultimo_bueno"], self.bueno)


class TestRescate(Base):
    def test_copia_del_ultimo_commit_que_funciono_con_los_datos_de_siempre(self):
        guardian.guardar_estado(self.repo, ultimo_bueno=self.bueno)
        (self.repo / "data" / "nota.txt").write_text("mis datos", encoding="utf-8")
        self.rompe()
        self.vigilar()
        d = self.pedir()
        copia = self.casa / "rescate" / self.bueno[:12]
        self.assertEqual(Path(d["raiz"]).resolve(), copia.resolve())    # corre la copia de rescate…
        self.assertEqual(Path(d["reparar"]).resolve(), self.repo.resolve())   # …que sabe qué instalación reparar,
        self.assertEqual(d["nota"], "mis datos")                        # con los datos de siempre
        self.assertTrue(d["congelados"])
        self.assertEqual(Path(d["modulos"]), self.repo.parent / "Weave-modulos")
        e = self.esperar_modo("rescate")
        self.assertIn("roto a proposito", e["traza"])
        self.assertIn(self.bueno[:7], e["origen"])
        self.assertTrue((self.repo / "ROTO").exists())                  # la instalación rota no se tocó
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")

    def test_si_contesta_el_cliente_viejo_no_apunta_como_bueno_un_commit_que_no_arranco(self):
        # Al reiniciar tras una actualización rota, el cliente viejo seguía un momento en el puerto:
        # su 200 se tomaba por el del nuevo, el commit roto quedaba como «último bueno» y ya no
        # había copia de rescate que hacer.
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        guardian.guardar_estado(self.repo, ultimo_bueno=self.bueno)
        self.rompe()
        contestadas = []

        class Viejo(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")
                contestadas.append(self.path)
                if len(contestadas) == 2:   # contesta a dos arranques y se va
                    threading.Thread(target=lambda: (viejo.shutdown(), viejo.server_close()), daemon=True).start()

        viejo = ThreadingHTTPServer(("127.0.0.1", self.puerto), Viejo)
        threading.Thread(target=viejo.serve_forever, daemon=True).start()
        self.assertTrue(guardian.puerto_ocupado(self.puerto))
        self.vigilar()
        e = self.esperar_modo("rescate")
        self.assertEqual(e["ultimo_bueno"], self.bueno)            # el commit roto nunca se apuntó
        self.assertEqual(len(contestadas), 2)
        self.assertEqual(Path(self.pedir()["raiz"]).resolve(), (self.casa / "rescate" / self.bueno[:12]).resolve())

    def test_puerto_ocupado(self):
        self.assertFalse(guardian.puerto_ocupado(self.puerto))
        with socket.socket() as s:
            s.bind(("127.0.0.1", self.puerto))
            s.listen(1)
            self.assertTrue(guardian.puerto_ocupado(self.puerto))
            threading.Timer(0.5, s.close).start()
            t = time.time()
            self.assertFalse(guardian.puerto_ocupado(self.puerto, esperar=10))   # espera a que lo suelten
            self.assertLess(time.time() - t, 5)

    def test_sin_commit_bueno_baja_la_ultima_version_publicada(self):
        remoto = self.tmp / "github.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remoto)], check=True)
        git(self.repo, "tag", "v0.2.0")
        git(self.repo, "push", "-q", str(remoto), "main", "v0.2.0")
        git(self.repo, "remote", "add", "origin", str(remoto))
        self.rompe()
        self.vigilar()
        d = self.pedir()
        self.assertEqual(Path(d["raiz"]).resolve(), (self.casa / "rescate" / "v0.2.0").resolve())
        self.assertIn("0.2.0 publicada en GitHub", self.esperar_modo("rescate")["origen"])

    def test_si_el_codigo_es_el_que_funcionaba_no_se_copia_a_si_mismo(self):
        guardian.guardar_estado(self.repo, ultimo_bueno=self.bueno)
        copia, por_que = guardian.preparar_rescate(self.repo, casa=self.casa)
        self.assertIsNone(copia)
        self.assertIn("el fallo no está en el código", por_que)

    def test_sin_nada_de_donde_tirar_lo_dice_y_no_borra_nada(self):
        (self.repo / "ROTO").write_text("x", encoding="utf-8")           # roto y sin commit bueno ni remoto
        self.assertEqual(guardian.vigilar(self.repo, self.puerto, 0, casa=self.casa), 1)
        e = guardian.leer_estado(self.repo)
        self.assertEqual(e["modo"], "roto")
        self.assertIn("no pude preparar una copia de rescate", e["motivo"])
        self.assertTrue((self.repo / "weave" / "__main__.py").exists())

    def test_base_de_datos_danada_va_a_un_post_mortem_y_arranca(self):
        (self.repo / "data").mkdir()
        (self.repo / "data" / "weave.db").write_bytes(b"SQLite format 3\x00" + b"basura" * 400)
        self.vigilar()
        self.assertTrue(self.pedir()["congelados"])
        e = self.esperar_modo("modulos_congelados")
        self.assertIn("base de datos estaba dañada", e["motivo"])
        self.assertFalse((self.repo / "data" / "weave.db").exists())
        zips = list((self.repo / "data" / "postmortem").glob("*base-de-datos.zip"))
        self.assertEqual(len(zips), 1)
        with zipfile.ZipFile(zips[0]) as z:
            m = json.loads(z.read("MANIFIESTO.json"))
            self.assertTrue(z.read("contenido/weave.db").startswith(b"SQLite format 3"))
        self.assertTrue(m["movido"])
        self.assertIn("como_restaurar", m)


class TestPostMortem(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pm_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_copiar_y_mover(self):
        carpeta = self.tmp / "cosa"
        (carpeta / "sub").mkdir(parents=True)
        (carpeta / "a.txt").write_text("a", encoding="utf-8")
        (carpeta / "sub" / "b.txt").write_text("b", encoding="utf-8")
        z = guardian.post_mortem(self.tmp, "Mi Cosa rara!", [carpeta], "porque sí", "traza", mover=False, extra={"modulo": "x"})
        self.assertRegex(z.name, r"^\d{8}-\d{6}-mi-cosa-rara\.zip$")
        self.assertTrue((carpeta / "a.txt").exists())                    # copia: el original sigue
        with zipfile.ZipFile(z) as f:
            self.assertEqual(sorted(n for n in f.namelist() if n != "MANIFIESTO.json"), ["contenido/cosa/a.txt", "contenido/cosa/sub/b.txt"])
            m = json.loads(f.read("MANIFIESTO.json"))
        self.assertEqual((m["motivo"], m["movido"], m["modulo"], m["traza"]), ("porque sí", False, "x", "traza"))
        z2 = guardian.post_mortem(self.tmp, "Mi Cosa rara!", [carpeta], "otra vez", mover=True)
        self.assertNotEqual(z2, z)
        self.assertFalse(carpeta.exists())                               # mover: solo existe en el ZIP
        self.assertIsNone(guardian.post_mortem(self.tmp, "nada", [self.tmp / "no-existe"], "x"))


if __name__ == "__main__":
    unittest.main()
