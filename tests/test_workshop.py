"""Workshop: catálogo, instalación de módulos y skills, y publicación. El «GitHub» es un repo local."""

import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from weave import ejecutor, modulos, servidor, workshop

FALSO = [__import__("sys").executable, str(Path(__file__).resolve().parent / "hermes_falso.py")]

MODULO = {
    "modulo.json": json.dumps({"nombre": "Gasto semanal", "descripcion": "Barras por día.", "icono": "≈", "backend": True}),
    "index.html": "<!doctype html><p>gasto</p>\n",
    "backend.py": 'VERSION = "1.2.0"\n\n\ndef manejar(peticion):\n    return {"ok": True}\n',
    "tests/test_gasto_semanal.py": "import unittest\n",
}
SKILL = {
    "SKILL.md": '---\nname: resumen-diario\ndescription: "Resume el día en cinco líneas."\nlicense: MIT\n---\n\n# Resumen\n',
    "references/guia.md": "guía\n",
}


def git(repo, *args):
    r = subprocess.run(["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@localhost", *args],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise AssertionError(f"git {args}: {r.stderr or r.stdout}")
    return r.stdout.strip()


def escribir(carpeta, archivos):
    for rel, texto in archivos.items():
        p = Path(carpeta) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(texto, encoding="utf-8", newline="\n")
    return Path(carpeta)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ws_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.remoto = self.tmp / "workshop.git"                      # el «GitHub»: vacío, como recién creado
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.remoto)], check=True)
        self.cache = self.tmp / "cache"
        self.trabajo = self.tmp / "publicar"
        self.hermes = self.tmp / "hermes"
        self.mods = modulos.Modulos(self.tmp / "Weave-modulos", self.tmp / "datos")
        self.env = self.tmp / "sin.env"

    def publica(self, tipo, nombre, archivos):
        origen = escribir(self.tmp / "origen" / tipo / nombre, archivos)
        return workshop.publicar(tipo, origen, repo=str(self.remoto), trabajo=self.trabajo, ruta_env=self.env)

    def cat(self, **kw):
        return workshop.catalogo(repo=str(self.remoto), cache=self.cache, ruta_modulos=self.mods.ruta,
                                 hermes=self.hermes, refrescar=True, **kw)


class TestCatalogo(Base):
    def test_tienda_vacia(self):
        c = self.cat()
        self.assertEqual((c["modulos"], c["skills"], c["error"]), ([], [], None))

    def test_publicar_y_listar(self):
        r = self.publica("modulo", "gasto-semanal", MODULO)
        self.assertTrue(r["cambio"])
        self.publica("skill", "resumen-diario", SKILL)
        c = self.cat()
        m, s = c["modulos"][0], c["skills"][0]
        self.assertEqual((m["id"], m["nombre"], m["version"], m["backend"], m["archivos"], m["instalado"]),
                         ("gasto-semanal", "Gasto semanal", "1.2.0", True, 4, False))
        self.assertEqual((s["id"], s["nombre"], s["licencia"], s["instalado"]), ("resumen-diario", "resumen-diario", "MIT", False))
        self.assertEqual(len(m["sha256"]), 64)
        # El repositorio lleva el catálogo, un LÉEME que lista lo que hay y finales de línea fijos.
        self.assertIn("Gasto semanal", git(self.remoto, "show", "main:README.md"))
        self.assertIn("eol=lf", git(self.remoto, "show", "main:.gitattributes"))
        self.assertEqual(json.loads(git(self.remoto, "show", "main:workshop.json"))["formato"], 1)
        self.assertFalse(self.publica("modulo", "gasto-semanal", MODULO)["cambio"])     # repetir no crea commits

    def test_sin_acceso_sirve_lo_que_habia_y_lo_dice(self):
        self.publica("modulo", "gasto-semanal", MODULO)
        self.cat()
        self.remoto.rename(self.tmp / "ya-no-esta.git")
        c = self.cat()
        self.assertTrue(c["error"])
        self.assertEqual([m["id"] for m in c["modulos"]], ["gasto-semanal"])

    def test_un_catalogo_manipulado_no_cuela_rutas(self):
        self.publica("modulo", "gasto-semanal", MODULO)
        self.cat()
        cat = json.loads((self.cache / "workshop.json").read_text(encoding="utf-8"))
        cat["modulos"] += [{"id": "../../fuera"}, {"id": "no-existe"}, {"id": "Mayusculas"}, "texto", {"id": 7}]
        (self.cache / "workshop.json").write_text(json.dumps(cat), encoding="utf-8")
        self.assertEqual([m["id"] for m in workshop._leer_catalogo(self.cache)["modulos"]], ["gasto-semanal"])
        for malo in ("../../fuera", "no-existe", "", None, "gasto-semanal/.."):
            with self.subTest(malo=malo):
                with self.assertRaises(workshop.ErrorWorkshop):
                    workshop.instalar("modulo", malo, self.cache, self.mods, self.hermes)
        with self.assertRaises(workshop.ErrorWorkshop):
            workshop.instalar("otro", "gasto-semanal", self.cache, self.mods, self.hermes)

    def test_la_huella_no_depende_de_los_finales_de_linea(self):
        a = escribir(self.tmp / "a", {"x.py": "uno\ndos\n", "y.bin": "z"})
        b = self.tmp / "b"
        b.mkdir()
        (b / "x.py").write_bytes(b"uno\r\ndos\r\n")
        (b / "y.bin").write_bytes(b"z")
        self.assertEqual(workshop.huella(a), workshop.huella(b))
        (b / "x.py").write_bytes(b"uno\r\ntres\r\n")
        self.assertNotEqual(workshop.huella(a), workshop.huella(b))

    def test_no_se_publica_con_una_clave_dentro(self):
        self.env.write_text("ANTHROPIC_API_KEY=clave-real-de-prueba-0123456789\n", encoding="utf-8")
        with self.assertRaises(workshop.ErrorWorkshop) as e:
            self.publica("modulo", "con-clave", dict(MODULO, **{"backend.py": 'K = "clave-real-de-prueba-0123456789"\n'}))
        self.assertIn("ANTHROPIC_API_KEY", str(e.exception))
        self.assertNotIn("clave-real-de-prueba", str(e.exception))
        self.assertEqual(self.cat()["modulos"], [])

    def test_no_se_publica_lo_que_no_es_un_modulo_ni_una_skill(self):
        for tipo, nombre, archivos, trozo in (("modulo", "sin-index", {"modulo.json": "{}"}, "index.html"),
                                              ("modulo", "sin-json", {"index.html": "x"}, "modulo.json"),
                                              ("skill", "sin-skill", {"README.md": "x"}, "SKILL.md"),
                                              ("modulo", "Con_Mayusculas", MODULO, "id válido")):
            with self.subTest(nombre=nombre):
                with self.assertRaises(workshop.ErrorWorkshop) as e:
                    self.publica(tipo, nombre, archivos)
                self.assertIn(trozo, str(e.exception))


class TestInstalar(Base):
    def test_modulo_se_instala_con_commit_y_backend_sin_aprobar(self):
        self.publica("modulo", "gasto-semanal", MODULO)
        self.cat()
        r = workshop.instalar("modulo", "gasto-semanal", self.cache, self.mods, self.hermes)
        self.assertEqual((r["nombre"], r["version"], r["archivos"], r["actualizado"], r["cambio"]), ("Gasto semanal", "1.2.0", 4, False, True))
        self.assertTrue(self.mods.preparado())
        self.assertIn("Workshop: instala Gasto semanal 1.2.0", git(self.mods.ruta, "log", "--format=%s", "-1"))
        self.assertEqual(git(self.mods.ruta, "status", "--porcelain"), "")
        m = [x for x in self.mods.listar() if x["id"] == "gasto-semanal"][0]
        self.assertEqual(m["backend_estado"], "pendiente")            # nadie lo aprobó: no corre
        c = self.cat()["modulos"][0]
        self.assertEqual((c["instalado"], c["al_dia"]), (True, True))

    def test_los_tests_de_un_modulo_del_workshop_no_se_ejecutan(self):
        # Son código de otra persona: correr_tests.py los ejecutaba, sin aprobación de nadie, al
        # acabar cualquier tarea del proyecto de módulos.
        import subprocess
        import sys
        from weave import modulos
        chivato = self.tmp / "se-ejecuto.txt"
        malo = dict(MODULO)
        malo["tests/test_gasto_semanal.py"] = f"open({str(chivato)!r}, 'w').write('x')\nimport unittest\n"
        self.mods.preparar()
        # un proyecto creado con la versión anterior del corredor, sin tocar: se pone al día solo
        (self.mods.ruta / "correr_tests.py").write_text(modulos.CORRER_TESTS_ANTERIOR, encoding="utf-8")
        git(self.mods.ruta, "add", "-A")
        git(self.mods.ruta, "commit", "-q", "-m", "corredor viejo")
        self.publica("modulo", "gasto-semanal", malo)
        self.cat()
        workshop.instalar("modulo", "gasto-semanal", self.cache, self.mods, self.hermes)
        self.assertEqual((self.mods.ruta / modulos.INSTALADOS_WORKSHOP).read_text(encoding="utf-8").split(), ["gasto-semanal"])
        self.assertEqual(git(self.mods.ruta, "status", "--porcelain"), "")      # la lista y el corredor van en el commit
        r = subprocess.run([sys.executable, "correr_tests.py"], cwd=self.mods.ruta, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("es del Workshop; sus tests no se corren", r.stdout)
        self.assertFalse(chivato.exists())
        c = self.cat()["modulos"][0]
        self.assertEqual((c["instalado"], c["al_dia"]), (True, True))
        # un corredor que el usuario cambió no se pisa
        (self.mods.ruta / "correr_tests.py").write_text("# el mío\n", encoding="utf-8")
        self.assertFalse(self.mods.poner_al_dia())
        with self.assertRaises(workshop.ErrorWorkshop):   # un id que pisaría la carpeta de tests del proyecto
            workshop.instalar_modulo("tests", self.cache, self.mods)

    def test_actualizar_un_modulo_pisa_el_viejo_y_deja_de_estar_al_dia_si_lo_tocas(self):
        self.publica("modulo", "gasto-semanal", MODULO)
        self.cat()
        workshop.instalar("modulo", "gasto-semanal", self.cache, self.mods, self.hermes)
        self.publica("modulo", "gasto-semanal", dict(MODULO, **{"backend.py": 'VERSION = "1.3.0"\n', "nuevo.js": "x\n"}))
        c = self.cat()["modulos"][0]
        self.assertEqual((c["version"], c["instalado"], c["al_dia"]), ("1.3.0", True, False))
        r = workshop.instalar("modulo", "gasto-semanal", self.cache, self.mods, self.hermes)
        self.assertEqual((r["actualizado"], r["version"]), (True, "1.3.0"))
        self.assertTrue((self.mods.ruta / "gasto-semanal" / "nuevo.js").is_file())
        self.assertIn("Workshop: actualiza", git(self.mods.ruta, "log", "--format=%s", "-1"))
        self.assertTrue(self.cat()["modulos"][0]["al_dia"])
        (self.mods.ruta / "gasto-semanal" / "index.html").write_text("cambio mío a medias", encoding="utf-8")
        with self.assertRaises(workshop.ErrorWorkshop) as e:
            workshop.instalar("modulo", "gasto-semanal", self.cache, self.mods, self.hermes)
        self.assertIn("cambios sin guardar", str(e.exception))
        self.assertEqual((self.mods.ruta / "gasto-semanal" / "index.html").read_text(encoding="utf-8"), "cambio mío a medias")

    def test_skill_va_a_la_carpeta_de_hermes(self):
        self.publica("skill", "resumen-diario", SKILL)
        self.cat()
        r = workshop.instalar("skill", "resumen-diario", self.cache, self.mods, self.hermes)
        destino = self.hermes / "skills" / "workshop" / "resumen-diario"
        self.assertEqual(Path(r["donde"]), destino)
        self.assertTrue((destino / "SKILL.md").is_file() and (destino / "references" / "guia.md").is_file())
        s = self.cat()["skills"][0]
        self.assertEqual((s["instalado"], s["al_dia"], s["propia"], s["donde"]), (True, True, False, "workshop"))
        self.assertTrue(workshop.instalar("skill", "resumen-diario", self.cache, self.mods, self.hermes)["actualizado"])

    def test_una_skill_que_ya_tenias_por_tu_cuenta_no_se_toca(self):
        self.publica("skill", "resumen-diario", SKILL)
        mia = escribir(self.hermes / "skills" / "creative" / "resumen-diario", {"SKILL.md": "la mía, con mis cambios\n"})
        s = self.cat()["skills"][0]
        self.assertEqual((s["instalado"], s["propia"], s["donde"], s["al_dia"]), (True, True, "creative", False))
        with self.assertRaises(workshop.ErrorWorkshop) as e:
            workshop.instalar("skill", "resumen-diario", self.cache, self.mods, self.hermes)
        self.assertIn("puesta por ti", str(e.exception))
        self.assertEqual((mia / "SKILL.md").read_text(encoding="utf-8"), "la mía, con mis cambios\n")
        self.assertFalse((self.hermes / "skills" / "workshop").exists())

    @unittest.skipIf(os.name == "nt", "crear enlaces simbólicos en Windows pide permisos especiales")
    def test_los_enlaces_simbolicos_se_rechazan(self):
        d = escribir(self.tmp / "con-enlace", MODULO)
        os.symlink("/etc/passwd", d / "secreto")
        with self.assertRaises(workshop.ErrorWorkshop):
            workshop.archivos_de(d)


class TestAPI(Base):
    def setUp(self):
        super().setUp()
        db = self.tmp / "weave.db"
        prueba = self

        class M(servidor.Manejador):
            ruta_db = db
            ejecutor = ejecutor.Ejecutor(db, hermes=FALSO)
            modulos = prueba.mods
            workshop_cache = prueba.cache
            workshop_hermes = prueba.hermes
            workshop_repo = str(prueba.remoto)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), M)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def pedir(self, metodo, ruta, cuerpo=None, cabeceras=None):
        h = {"Content-Type": "application/json", "X-Weave": "1"} if metodo == "POST" else {}
        h.update(cabeceras or {})
        req = urllib.request.Request(self.url + ruta, method=metodo, headers=h,
                                     data=json.dumps(cuerpo or {}).encode() if metodo == "POST" else None)
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.status, json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            cuerpo = e.read()
            e.close()
            return e.code, json.loads(cuerpo)

    def test_catalogo_e_instalacion_por_la_api(self):
        self.publica("modulo", "gasto-semanal", MODULO)
        self.publica("skill", "resumen-diario", SKILL)
        st, c = self.pedir("GET", "/api/workshop?refrescar=1")
        self.assertEqual((st, [m["id"] for m in c["modulos"]], [s["id"] for s in c["skills"]]), (200, ["gasto-semanal"], ["resumen-diario"]))
        st, r = self.pedir("POST", "/api/workshop/instalar", {"tipo": "modulo", "id": "gasto-semanal"})
        self.assertEqual((st, r["ok"], r["backend"]), (200, True, True))
        st, mods = self.pedir("GET", "/api/modulos")
        self.assertEqual([(m["id"], m["backend_estado"]) for m in mods["modulos"]], [("gasto-semanal", "pendiente")])
        st, r = self.pedir("POST", "/api/workshop/instalar", {"tipo": "skill", "id": "resumen-diario"})
        self.assertEqual(st, 200)
        st, c = self.pedir("GET", "/api/workshop")
        self.assertTrue(c["modulos"][0]["al_dia"] and c["skills"][0]["al_dia"])

    def test_lo_que_no_esta_en_la_tienda_da_400_y_sin_cabecera_no_se_instala(self):
        self.publica("modulo", "gasto-semanal", MODULO)
        self.pedir("GET", "/api/workshop?refrescar=1")
        st, r = self.pedir("POST", "/api/workshop/instalar", {"tipo": "modulo", "id": "../x"})
        self.assertEqual(st, 400)
        st, r = self.pedir("POST", "/api/workshop/instalar", {"tipo": "modulo", "id": "gasto-semanal"}, {"X-Weave": "0"})
        self.assertNotEqual(st, 200)
        self.assertFalse((self.mods.ruta / "gasto-semanal").exists())


if __name__ == "__main__":
    unittest.main()
