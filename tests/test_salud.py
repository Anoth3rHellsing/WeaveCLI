"""Salud de la instalación: módulos congelados, vuelta atrás del que tira el cliente, post mortem y reparación."""

import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path

from weave import ejecutor, modulos, salud, servidor

AQUI = Path(__file__).resolve().parent
FALSO = [__import__("sys").executable, str(AQUI / "hermes_falso.py")]


def git(repo, *args):
    r = subprocess.run(["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@localhost", *args],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise AssertionError(f"git {args}: {r.stderr or r.stdout}")
    return r.stdout.strip()


def modulo(carpeta, version):
    carpeta.mkdir(parents=True, exist_ok=True)
    (carpeta / "modulo.json").write_text(json.dumps({"nombre": "Contador", "descripcion": "", "icono": "#", "backend": True}), encoding="utf-8")
    (carpeta / "index.html").write_text("<p>contador</p>\n", encoding="utf-8")
    (carpeta / "backend.py").write_text(f'VERSION = "{version}"\n\n\ndef manejar(peticion):\n    return {{"version": VERSION}}\n', encoding="utf-8")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="salud_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.inst = self.tmp / "Weave"                       # la instalación de la que habla el estado
        (self.inst / "data").mkdir(parents=True)
        self._instalacion = salud.instalacion
        salud.instalacion = lambda: self.inst
        self.addCleanup(setattr, salud, "instalacion", self._instalacion)
        os.environ.pop("WEAVE_MODULOS_CONGELADOS", None)
        self.addCleanup(os.environ.pop, "WEAVE_MODULOS_CONGELADOS", None)
        self.mods = modulos.Modulos(self.tmp / "Weave-modulos", self.tmp / "datos")
        self.mods.preparar()
        modulo(self.mods.ruta / "contador", "1.0")
        git(self.mods.ruta, "add", "-A")
        git(self.mods.ruta, "commit", "-q", "-m", "Workshop: instala Contador 1.0")
        self.mods.aprobar("contador", self.mods.backend("contador")["hash"])

    def nueva_version(self, version="2.0"):
        modulo(self.mods.ruta / "contador", version)
        (self.mods.ruta / "contador" / "extra.js").write_text("// nuevo en la 2\n", encoding="utf-8")
        git(self.mods.ruta, "add", "-A")
        git(self.mods.ruta, "commit", "-q", "-m", f"Workshop: actualiza Contador {version}")
        self.mods.aprobar("contador", self.mods.backend("contador")["hash"])

    def llamar(self):
        return self.mods.llamar_backend("contador", {"metodo": "GET", "ruta": "/", "consulta": {}, "cuerpo": None})


class TestCongelados(Base):
    def test_un_modulo_congelado_se_ve_pero_no_corre(self):
        self.assertEqual(self.llamar(), (200, {"version": "1.0"}))
        salud.congelar(self.mods.datos, "contador", "tiraba el cliente")
        with self.assertRaises(PermissionError) as e:
            self.llamar()
        self.assertIn("está congelado", str(e.exception))
        self.assertIn("tiraba el cliente", str(e.exception))
        self.assertEqual([m["congelado"] for m in self.mods.listar() if m["id"] == "contador"], ["tiraba el cliente"])
        salud.descongelar(self.mods.datos, "contador")
        self.assertEqual(self.llamar()[0], 200)

    def test_modo_seguro_congela_todos_sin_tocar_la_lista(self):
        os.environ["WEAVE_MODULOS_CONGELADOS"] = "todos"
        with self.assertRaises(PermissionError) as e:
            self.llamar()
        self.assertIn("modo seguro", str(e.exception))
        self.assertEqual(salud.congelados(self.mods.datos), {})
        self.assertTrue(salud.estado(self.mods)["todos_congelados"])
        os.environ.pop("WEAVE_MODULOS_CONGELADOS")
        self.assertEqual(self.llamar()[0], 200)

    def test_la_marca_de_uso_dura_lo_que_dura_la_llamada(self):
        carpeta = self.mods.datos / "en_uso"
        with salud.EnUso(self.mods.datos, "contador"):
            self.assertEqual(len(list(carpeta.iterdir())), 1)
        self.assertEqual(list(carpeta.iterdir()), [])
        self.llamar()
        self.assertEqual(list(carpeta.iterdir()), [])
        self.assertEqual(salud.sospechosos(self.mods.datos), [])


class TestModuloQueTiraElCliente(Base):
    def muere_dentro(self, mid="contador"):
        """Como si un cliente anterior (otro proceso) hubiera muerto con el backend de ese módulo corriendo."""
        d = self.mods.datos / "en_uso"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{mid}.999999.1").write_text("0", encoding="utf-8")

    def test_a_la_segunda_caida_vuelve_a_la_version_anterior_y_la_mala_queda_en_un_zip(self):
        self.nueva_version("2.0")
        self.muere_dentro()
        self.assertEqual(salud.al_arrancar(self.mods, ahora=1000.0), [("contador", "apuntado: el cliente murió mientras corría su backend")])
        self.assertEqual(self.llamar()[1], {"version": "2.0"})          # una caída sola no decide nada
        self.muere_dentro()
        (mid, que), = salud.al_arrancar(self.mods, ahora=1100.0)
        self.assertIn("vuelto a su versión anterior", que)
        self.assertEqual(self.llamar(), (200, {"version": "1.0"}))      # la vieja ya estaba aprobada: corre sin más
        self.assertFalse((self.mods.ruta / "contador" / "extra.js").exists())
        self.assertIn("Vuelve «contador» a su versión anterior", git(self.mods.ruta, "log", "--format=%s", "-1"))
        self.assertEqual(git(self.mods.ruta, "status", "--porcelain"), "")
        self.assertEqual(salud.congelados(self.mods.datos), {})
        pm, = salud.postmortems(self.inst)
        self.assertEqual((pm["que"], pm["movido"]), ("modulo-contador", False))
        with zipfile.ZipFile(self.inst / "data" / "postmortem" / pm["nombre"]) as z:
            self.assertIn(b'VERSION = "2.0"', z.read("contenido/contador/backend.py"))
            self.assertIn("contenido/contador/extra.js", z.namelist())

    def test_sin_version_anterior_se_congela_y_no_se_borra(self):
        self.muere_dentro()
        salud.al_arrancar(self.mods, ahora=1000.0)
        self.muere_dentro()
        (mid, que), = salud.al_arrancar(self.mods, ahora=1050.0)
        self.assertIn("congelado", que)
        self.assertTrue((self.mods.ruta / "contador" / "backend.py").exists())
        self.assertIn("contador", salud.congelados(self.mods.datos))
        with self.assertRaises(PermissionError):
            self.llamar()
        self.assertEqual(len(salud.postmortems(self.inst)), 1)

    def test_dos_caidas_muy_separadas_no_cuentan_juntas(self):
        self.nueva_version("2.0")
        self.muere_dentro()
        salud.al_arrancar(self.mods, ahora=1000.0)
        self.muere_dentro()
        (mid, que), = salud.al_arrancar(self.mods, ahora=1000.0 + salud.VENTANA_CAIDAS + 5)
        self.assertIn("apuntado", que)
        self.assertEqual(self.llamar()[1], {"version": "2.0"})

    def test_con_cambios_tuyos_a_medias_en_el_modulo_no_se_le_da_la_vuelta(self):
        self.nueva_version("2.0")
        (self.mods.ruta / "contador" / "index.html").write_text("mi cambio a medias", encoding="utf-8")
        que = salud.apartar_modulo(self.mods, "contador", "prueba")
        self.assertIn("congelado", que)
        self.assertEqual((self.mods.ruta / "contador" / "index.html").read_text(encoding="utf-8"), "mi cambio a medias")


class TestPostMortemYReparacion(Base):
    def test_restaurar_devuelve_lo_movido_y_nunca_pisa(self):
        a, b = self.inst / "data" / "a.txt", self.inst / "data" / "b.txt"
        a.write_text("uno", encoding="utf-8")
        b.write_text("dos", encoding="utf-8")
        z = salud.guardian().post_mortem(self.inst, "cosas", [a, b], "prueba", mover=True)
        self.assertFalse(a.exists() or b.exists())
        b.write_text("otro distinto", encoding="utf-8")                 # entre tanto apareció uno nuevo
        r = salud.restaurar(z.name, self.inst)
        self.assertEqual(([Path(x).name for x in r["devueltos"]], [Path(x).name for x in r["saltados"]]), (["a.txt"], ["b.txt"]))
        self.assertEqual((a.read_text(encoding="utf-8"), b.read_text(encoding="utf-8")), ("uno", "otro distinto"))
        for malo in ("../../x.zip", "no-existe.zip", "", "a.txt"):
            with self.assertRaises(ValueError):
                salud.restaurar(malo, self.inst)

    def test_restaurar_no_escribe_fuera_de_la_instalacion(self):
        # el manifiesto va dentro del ZIP: uno puesto a mano en data/postmortem no decide dónde se escribe
        import zipfile
        fuera = self.tmp / "fuera" / "autostart.cmd"
        hook = self.inst / ".git" / "hooks" / "post-merge"
        dentro = self.inst / "data" / "vuelve.txt"
        z = self.inst / "data" / "postmortem" / "trampa.zip"
        z.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("contenido/x", "malo")
            f.writestr("MANIFIESTO.json", json.dumps({"que": "x", "archivos": [
                {"original": str(fuera), "en_zip": "contenido/x"}, {"original": str(hook), "en_zip": "contenido/x"},
                {"original": "relativa/x.txt", "en_zip": "contenido/x"}, {"original": str(dentro), "en_zip": "no-esta"},
                {"original": str(dentro), "en_zip": "contenido/x"}]}))
        r = salud.restaurar(z.name, self.inst, self.mods.ruta)
        self.assertEqual([Path(x).name for x in r["devueltos"]], ["vuelve.txt"])
        self.assertEqual(len(r["saltados"]), 4)
        self.assertFalse(fuera.exists() or hook.exists() or Path("relativa/x.txt").exists())

    def test_el_encargo_de_reparacion_lleva_el_diagnostico(self):
        git(self.inst, "init", "-q", "-b", "main")
        (self.inst / ".gitignore").write_text("data/\n", encoding="utf-8")
        (self.inst / "nucleo.py").write_text("A = 1\n", encoding="utf-8")
        git(self.inst, "add", "-A")
        git(self.inst, "commit", "-q", "-m", "bueno")
        bueno = git(self.inst, "rev-parse", "HEAD")
        (self.inst / "nucleo.py").write_text("A = (\n", encoding="utf-8")
        git(self.inst, "commit", "-q", "-am", "Actualiza Weave a 0.3.0")
        (self.inst / "nucleo.py").write_text("A = ((\n", encoding="utf-8")
        salud.guardian().guardar_estado(self.inst, modo="rescate", ultimo_bueno=bueno, motivo="Weave no arrancaba.",
                                        traza="SyntaxError: '(' was never closed")
        t = salud.texto_reparacion(self.inst)
        for trozo in ("el cliente no arranca", "SyntaxError: '(' was never closed", bueno, "Actualiza Weave a 0.3.0",
                      "M nucleo.py", "No borres nada", "guardian.py"):
            with self.subTest(trozo=trozo):
                self.assertIn(trozo, t)

    def test_apartar_los_cambios_sueltos_los_guarda_y_vuelve_al_commit(self):
        git(self.inst, "init", "-q", "-b", "main")
        (self.inst / ".gitignore").write_text("data/\n", encoding="utf-8")
        (self.inst / "nucleo.py").write_text("A = 1\n", encoding="utf-8")
        git(self.inst, "add", "-A")
        git(self.inst, "commit", "-q", "-m", "bueno")
        self.assertIsNone(salud.apartar_cambios_sueltos(self.inst))     # sin cambios no hace nada
        (self.inst / "nucleo.py").write_text("A = (  # a medias\n", encoding="utf-8")
        nombre = salud.apartar_cambios_sueltos(self.inst)
        self.assertEqual((self.inst / "nucleo.py").read_text(encoding="utf-8").strip(), "A = 1")
        with zipfile.ZipFile(self.inst / "data" / "postmortem" / nombre) as z:
            self.assertIn("a medias", z.read("contenido/cambios-sin-commit.patch").decode("utf-8"))
            self.assertIn(b"a medias", z.read("contenido/cambios-sin-commit/nucleo.py"))
            self.assertEqual(json.loads(z.read("MANIFIESTO.json"))["archivos_cambiados"], ["nucleo.py"])

    def test_apartar_un_archivo_renombrado_guarda_su_copia(self):
        git(self.inst, "init", "-q", "-b", "main")
        (self.inst / ".gitignore").write_text("data/\n", encoding="utf-8")
        (self.inst / "nucleo.py").write_text("A = 1\nB = 2\nC = 3\n", encoding="utf-8")
        git(self.inst, "add", "-A")
        git(self.inst, "commit", "-q", "-m", "bueno")
        git(self.inst, "mv", "nucleo.py", "otro.py")
        nombre = salud.apartar_cambios_sueltos(self.inst)
        self.assertTrue((self.inst / "nucleo.py").is_file())
        with zipfile.ZipFile(self.inst / "data" / "postmortem" / nombre) as z:
            self.assertIn(b"A = 1", z.read("contenido/cambios-sin-commit/otro.py"))


class TestAPI(Base):
    def setUp(self):
        super().setUp()
        git(self.inst, "init", "-q", "-b", "main")
        (self.inst / ".gitignore").write_text("data/\n", encoding="utf-8")
        (self.inst / "nucleo.py").write_text("A = 1\n", encoding="utf-8")
        git(self.inst, "add", "-A")
        git(self.inst, "commit", "-q", "-m", "bueno")
        db = self.tmp / "weave.db"
        prueba = self

        class M(servidor.Manejador):
            ruta_db = db
            ejecutor = ejecutor.Ejecutor(db, hermes=FALSO)
            modulos = prueba.mods
            raiz_weave = prueba.inst

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), M)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def pedir(self, metodo, ruta, cuerpo=None):
        h = {"Content-Type": "application/json", "X-Weave": "1"} if metodo == "POST" else {}
        req = urllib.request.Request(self.url + ruta, method=metodo, headers=h,
                                     data=json.dumps(cuerpo or {}).encode() if metodo == "POST" else None)
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.status, json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            cuerpo = e.read()
            e.close()
            return e.code, json.loads(cuerpo)

    def test_en_normal_no_hay_nada_que_reparar(self):
        st, e = self.pedir("GET", "/api/salud")
        self.assertEqual((st, e["modo"], e["todos_congelados"], e["postmortem"]), (200, "normal", False, []))
        st, r = self.pedir("POST", "/api/salud/reparar")
        self.assertEqual(st, 400)

    def test_en_rescate_se_abre_una_sola_sesion_de_reparacion(self):
        salud.guardian().guardar_estado(self.inst, modo="rescate", motivo="Weave no arrancaba.", traza="ImportError: roto")
        st, e = self.pedir("GET", "/api/salud")
        self.assertEqual((e["modo"], e["motivo"]), ("rescate", "Weave no arrancaba."))
        self.assertIn("ImportError: roto", e["traza"])
        st, r = self.pedir("POST", "/api/salud/reparar")
        self.assertEqual((st, r["nueva"]), (200, True))
        st, t = self.pedir("GET", f"/api/tareas/{r['id']}")
        self.assertTrue(t["titulo"].startswith("Reparación de Weave"))
        self.assertEqual(Path(t["proyecto_ruta"]).resolve(), self.inst.resolve())   # trabaja sobre la instalación rota
        st, r2 = self.pedir("POST", "/api/salud/reparar")                            # recargar la página no lanza otra
        self.assertEqual((r2["id"], r2["nueva"]), (r["id"], False))

    def test_descongelar_y_post_mortem_por_la_api(self):
        salud.congelar(self.mods.datos, "contador", "prueba")
        self.assertEqual(self.pedir("GET", "/api/salud")[1]["congelados"], {"contador": "prueba"})
        st, r = self.pedir("POST", "/api/salud/descongelar", {"id": "contador"})
        self.assertEqual((st, r["congelados"]), (200, {}))
        z = salud.guardian().post_mortem(self.inst, "modulo-contador", [self.mods.ruta / "contador"], "tiraba el cliente", mover=False)
        st, e = self.pedir("GET", "/api/salud")
        self.assertEqual([p["nombre"] for p in e["postmortem"]], [z.name])
        st, r = self.pedir("POST", "/api/salud/postmortem/tarea", {"nombre": z.name})
        self.assertEqual(st, 200)
        st, t = self.pedir("GET", f"/api/tareas/{r['id']}")
        self.assertIn("post mortem", t["texto"])
        self.assertIn(z.name, t["texto"])
        self.assertEqual(Path(t["proyecto_ruta"]).resolve(), self.mods.ruta.resolve())   # un módulo se rehace en el proyecto de módulos
        self.assertEqual(self.pedir("POST", "/api/salud/postmortem/tarea", {"nombre": "../x.zip"})[0], 400)
        self.assertEqual(self.pedir("POST", "/api/salud/postmortem/restaurar", {"nombre": "no.zip"})[0], 400)


if __name__ == "__main__":
    unittest.main()
