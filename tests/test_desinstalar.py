"""Desinstalar módulos: los vitales no se tocan, Cine (integrado) se apaga y se vuelve a poner,
y uno del proyecto de módulos sale de main con un commit, sin perder nada."""

import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from weave import cine, ejecutor, modulos as M, servidor, tareas
from tests.test_modulos import BACKEND, escribir_modulo

AQUI = Path(__file__).resolve().parent
FALSO = [sys.executable, str(AQUI / "hermes_falso.py")]
HTML = AQUI.parent / "weave" / "vista" / "panel.html"
NODE = shutil.which("node")
IDENTIDAD = ("Prueba", "prueba@example.com")


def git(repo, *args):
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise AssertionError(f"git {args}: {r.stderr or r.stdout}")
    return r.stdout.strip()


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="desins_"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.m = M.Modulos(self.dir / "Weave-modulos", self.dir / "data" / "modulos")

    def con_modulo(self, mid="gasto", backend=BACKEND):
        self.m.preparar(IDENTIDAD)
        escribir_modulo(self.m.ruta, mid, backend=backend)
        git(self.m.ruta, "add", "-A")
        git(self.m.ruta, "commit", "-q", "-m", f"Módulo {mid}")
        return self.m.ruta / mid


class TestVitalesEIntegrados(Base):
    def test_los_cuatro_vitales_no_se_desinstalan(self):
        self.assertEqual(set(M.VITALES), {"chat", "code", "upgrades", "ajustes"})
        for mid in M.VITALES:
            with self.subTest(mid=mid), self.assertRaises(M.ErrorModulo) as e:
                self.m.desinstalar(mid)
            self.assertIn("vital", str(e.exception))
        self.assertEqual(self.m.desinstalados(), set())

    def test_cine_viene_instalado_y_se_quita_y_se_pone(self):
        self.assertTrue(self.m.integrado_instalado("cine"))
        self.assertEqual([(i["id"], i["instalado"]) for i in self.m.integrados()], [("cine", True)])
        r = self.m.desinstalar("cine")
        self.assertEqual((r["id"], r["integrado"]), ("cine", True))
        self.assertFalse(self.m.integrado_instalado("cine"))
        self.assertFalse(M.Modulos(self.m.ruta, self.m.datos).integrado_instalado("cine"))   # queda guardado
        self.m.desinstalar("cine")                                                           # dos veces no rompe
        self.m.instalar_integrado("cine")
        self.assertTrue(self.m.integrado_instalado("cine"))
        with self.assertRaises(M.ErrorModulo):
            self.m.instalar_integrado("gasto")      # solo los integrados se instalan así

    def test_un_guardado_corrupto_deja_todo_instalado(self):
        self.m.datos.mkdir(parents=True)
        for malo in ("{no json", '{"cine": 1}', '["chat", "otro", 7]'):
            (self.m.datos / M.DESINSTALADOS).write_text(malo, encoding="utf-8")
            self.assertTrue(self.m.integrado_instalado("cine"), malo)

    def test_ninguna_carpeta_de_modulos_puede_llamarse_como_una_seccion(self):
        self.m.preparar(IDENTIDAD)
        for mid in ("cine", "chat", "ajustes"):
            escribir_modulo(self.m.ruta, mid)
        self.assertEqual({x["id"]: bool(x.get("error")) for x in self.m.listar()}, {"ajustes": True, "chat": True, "cine": True})
        with self.assertRaises(M.ErrorModulo):
            self.m.carpeta("cine")


class TestDesinstalarDelProyecto(Base):
    def test_sale_de_main_con_un_commit_y_se_recupera_del_historial(self):
        d = self.con_modulo()
        self.m.aprobar("gasto", self.m.backend("gasto")["hash"])
        self.m.guardar_datos("gasto", {"filtros": ["opus"]})
        (self.m.ruta / M.INSTALADOS_WORKSHOP).write_text("gasto\notro\n", encoding="utf-8")
        (d / "sin_guardar.txt").write_text("trabajo a medias", encoding="utf-8")    # nunca llegó a git
        (d / "__pycache__").mkdir()
        (d / "__pycache__" / "x.pyc").write_bytes(b"\0")                           # ignorado por git

        r = self.m.desinstalar("gasto")

        self.assertEqual((r["id"], r["nombre"], r["integrado"]), ("gasto", "Gasto", False))
        self.assertFalse(d.exists())
        self.assertEqual(self.m.listar(), [])
        self.assertEqual(git(self.m.ruta, "status", "--porcelain"), "")
        asuntos = git(self.m.ruta, "log", "--format=%s", "-2").splitlines()
        self.assertEqual(asuntos, ["Desinstala el módulo «Gasto»", "Guarda «Gasto» antes de desinstalarlo"])
        self.assertEqual(git(self.m.ruta, "show", "HEAD~1:gasto/sin_guardar.txt"), "trabajo a medias")   # nada se pierde
        self.assertIn("def manejar", git(self.m.ruta, "show", "HEAD~1:gasto/backend.py"))
        self.assertEqual((self.m.ruta / M.INSTALADOS_WORKSHOP).read_text(encoding="utf-8"), "otro\n")
        self.assertNotIn("gasto", self.m._aprobados())                   # si vuelve, su backend se revisa otra vez
        self.assertEqual(self.m.leer_datos("gasto"), {"filtros": ["opus"]})   # sus datos no se tocan

    def test_los_demas_modulos_siguen_igual(self):
        self.con_modulo("gasto")
        escribir_modulo(self.m.ruta, "notas")
        git(self.m.ruta, "add", "-A")
        git(self.m.ruta, "commit", "-q", "-m", "Módulo notas")
        self.m.desinstalar("gasto")
        self.assertEqual([x["id"] for x in self.m.listar()], ["notas"])
        self.assertTrue((self.m.ruta / "tests" / "test_contrato.py").is_file())

    def test_el_backend_desinstalado_ya_no_corre(self):
        self.con_modulo()
        self.m.aprobar("gasto", self.m.backend("gasto")["hash"])
        self.assertEqual(self.m.llamar_backend("gasto", {"metodo": "GET", "ruta": "/x"})[0], 200)
        self.m.desinstalar("gasto")
        with self.assertRaises(M.ErrorModulo):
            self.m.llamar_backend("gasto", {"metodo": "GET", "ruta": "/x"})

    def test_no_se_desinstala_lo_que_no_existe_ni_fuera_de_main(self):
        self.con_modulo()
        for malo in ("nada", "../fuera", "tests", ""):
            with self.subTest(malo=malo), self.assertRaises(M.ErrorModulo):
                self.m.desinstalar(malo)
        git(self.m.ruta, "checkout", "-q", "-b", "otra")
        with self.assertRaises(M.ErrorModulo):
            self.m.desinstalar("gasto")
        self.assertTrue((self.m.ruta / "gasto" / "modulo.json").is_file())


class TestSkillDeCine(Base):
    def test_con_cine_desinstalado_la_tarea_no_carga_la_skill(self):
        pelis = self.dir / "pelis"
        pelis.mkdir()
        (pelis / cine.MARCA).write_text("x", encoding="utf-8")
        for nombre, valor in (("DATOS_DEFECTO", self.m.datos),):
            original = getattr(M, nombre)
            self.addCleanup(setattr, M, nombre, original)
            setattr(M, nombre, valor)
        original = cine.skill_lista
        self.addCleanup(setattr, cine, "skill_lista", original)
        cine.skill_lista = lambda h=None: "instalada"
        t = {"proveedor": "anthropic", "modelo": "m", "esfuerzo": "low", "sesion_id": None, "tipo": None, "proyecto_ruta": str(pelis)}
        self.assertEqual(ejecutor.comando(t, "p.md", "hermes")[-2:], ["-s", cine.SKILL])
        self.m.desinstalar("cine")
        self.assertNotIn("-s", ejecutor.comando(t, "p.md", "hermes"))
        self.m.instalar_integrado("cine")
        self.assertEqual(ejecutor.comando(t, "p.md", "hermes")[-2:], ["-s", cine.SKILL])


class TestAPI(Base):
    def setUp(self):
        super().setUp()
        db = self.dir / "weave.db"
        prueba = self

        class Man(servidor.Manejador):
            ruta_db = db
            ejecutor = ejecutor.Ejecutor(db, hermes=FALSO)
            modulos = prueba.m
            ruta_cine = prueba.dir / "Weave-peliculas"
            hermes_cine = prueba.dir / "hermes"

        self.db = db
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Man)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def pedir(self, metodo, ruta, cuerpo=None):
        h = {"Content-Type": "application/json", "X-Weave": "1"} if metodo == "POST" else {}
        req = urllib.request.Request(self.url + ruta, method=metodo, headers=h,
                                     data=json.dumps(cuerpo or {}).encode() if metodo == "POST" else None)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            b = e.read()
            e.close()
            return e.code, json.loads(b)

    def test_el_estado_dice_que_es_vital_y_que_es_integrado(self):
        st, e = self.pedir("GET", "/api/modulos")
        self.assertEqual(st, 200)
        self.assertEqual([v["id"] for v in e["vitales"]], ["chat", "code", "upgrades", "ajustes"])
        self.assertEqual([(i["id"], i["nombre"], i["instalado"]) for i in e["integrados"]], [("cine", "Cine", True)])

    def test_un_vital_se_rechaza(self):
        for mid in ("chat", "code", "upgrades", "ajustes"):
            st, r = self.pedir("POST", f"/api/modulos/{mid}/desinstalar")
            self.assertEqual(st, 400, mid)
            self.assertIn("vital", r["error"])
        st, r = self.pedir("POST", "/api/modulos/chat/instalar")
        self.assertEqual(st, 400)

    def test_cine_desinstalado_se_apaga_entero_y_vuelve(self):
        st, r = self.pedir("POST", "/api/cine/preparar")
        self.assertEqual(st, 200, r)
        con = tareas.conectar(self.db)
        self.addCleanup(con.close)
        pc = next(p["id"] for p in tareas.proyectos(con) if cine.es_cine(p["ruta"]))
        tid = tareas.crear(con, pc, "una película", {"proveedor": "anthropic", "modelo": "m", "esfuerzo": "low"})
        ids = lambda s: [t["id"] for t in self.pedir("GET", f"/api/tareas?seccion={s}")[1]]
        self.assertEqual((ids("cine"), ids("code")), ([tid], []))
        firma = self.pedir("GET", "/api/modulos")[1]["firma"]

        st, r = self.pedir("POST", "/api/modulos/cine/desinstalar")
        self.assertEqual((st, r["integrado"], r["estado"]["integrados"][0]["instalado"]), (200, True, False))
        self.assertNotEqual(r["estado"]["firma"], firma)                  # el panel se entera y quita la pestaña
        for metodo, ruta in (("GET", "/api/cine"), ("POST", "/api/cine/nueva"), ("POST", "/api/cine/preparar"),
                             ("POST", "/api/cine/titulos"), ("POST", "/api/cine/importar"), ("GET", f"/api/cine/p{pc}"),
                             ("POST", f"/api/cine/p{pc}/miniatura")):
            st, r = self.pedir(metodo, ruta)
            self.assertEqual(st, 404, ruta)
            self.assertIn("desinstalado", r["error"])
        self.assertEqual((ids("cine"), ids("code")), ([], [tid]))         # sus tareas, en CODE como las demás
        self.assertEqual(self.pedir("GET", f"/api/tareas/{tid}")[1]["seccion"], "code")
        self.assertTrue((self.dir / "Weave-peliculas" / cine.MARCA).is_file())   # no se borra nada

        st, r = self.pedir("POST", "/api/modulos/cine/instalar")
        self.assertEqual((st, r["estado"]["integrados"][0]["instalado"]), (200, True))
        self.assertEqual(self.pedir("GET", "/api/cine")[0], 200)
        self.assertEqual((ids("cine"), ids("code")), ([tid], []))

    def test_un_modulo_del_proyecto_se_desinstala_por_la_api(self):
        self.con_modulo()
        self.assertEqual([x["id"] for x in self.pedir("GET", "/api/modulos")[1]["modulos"]], ["gasto"])
        st, r = self.pedir("POST", "/api/modulos/gasto/desinstalar")
        self.assertEqual((st, r["nombre"], r["estado"]["modulos"]), (200, "Gasto", []))
        self.assertFalse((self.m.ruta / "gasto").exists())
        st, r = self.pedir("POST", "/api/modulos/gasto/desinstalar")     # ya no está
        self.assertEqual(st, 400)


class TestPanel(unittest.TestCase):
    def setUp(self):
        self.t = HTML.read_text(encoding="utf-8")

    def test_cine_ya_no_esta_fijo_en_la_barra_principal(self):
        barra = self.t[self.t.index('<span class="seg"'):]
        barra = barra[:barra.index("</span>")]
        self.assertNotIn("cine", barra.lower())
        for s in ("chat", "code", "upgrades"):
            self.assertIn(f'<button data-s="{s}">', barra)
        self.assertIn('id="segaj"', barra)                       # ajustes sigue ahí

    def test_cine_es_una_pestana_de_modulo_mientras_este_instalado(self):
        for trozo in ("const integradosOn=()=>(MOD.est?.integrados||[]).filter(m=>m.instalado);",
                      "h+=intsV.map(m=>b('i:'+m.id,",
                      "else if(k.startsWith('i:'))nueva(k.slice(2));",
                      "if((est.integrados||[]).some(m=>!m.instalado&&S.sec===m.id))nueva('chat');",
                      "!(p.cine&&cineInstalado())"):
            with self.subTest(trozo=trozo):
                self.assertIn(trozo, self.t)

    def test_todo_modulo_tiene_su_boton_y_los_vitales_no(self):
        vista = self.t[self.t.index("async function vistaModulos(){"):self.t.index("/*desinstalar:ini*/")]
        self.assertEqual(vista.count('<button data-desins="${esc(m.id)}">desinstalar</button>'), 2)   # integrados y los del proyecto
        self.assertIn('<button data-ins="${esc(m.id)}">instalar</button>', vista)
        vitales = vista[vista.index("(e.vitales||[]).map"):vista.index("(e.integrados||[]).map")]
        self.assertNotIn("<button", vitales)
        self.assertIn("no se puede desinstalar", vitales)
        self.assertIn("api('POST',`/api/modulos/${encodeURIComponent(id)}/desinstalar`,{})", self.t)
        self.assertIn("if(!await confirmar('DESINSTALAR',avisoDesinstalar(m,!!integrado)))return;", self.t)   # siempre pregunta antes

    @unittest.skipUnless(NODE, "node no está instalado")
    def test_logica(self):
        sec = self.t[self.t.index("/*secciones:ini*/"):self.t.index("/*secciones:fin*/")]
        des = self.t[self.t.index("/*desinstalar:ini*/"):self.t.index("/*desinstalar:fin*/")]
        js = ("const S={sec:'chat',t:null};\n%s\n%s\nconsole.log(JSON.stringify({"
              "sin:['chat','code','upgrades','cine'].map(s=>siguienteSec(s)),"
              "con:['chat','code','upgrades','cine'].map(s=>siguienteSec(s,['cine'])),"
              "vitales:VITALES_ID,a:avisoDesinstalar({nombre:'Cine'},true),b:avisoDesinstalar({nombre:'Gasto'},false),c:avisoDesinstalar(null,false)}))\n") % (sec, des)
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "t.js"
            ruta.write_text(js, encoding="utf-8")
            r = subprocess.run([NODE, str(ruta)], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(r.stdout)
        self.assertEqual(d["sin"], ["code", "upgrades", "chat", "chat"])     # desinstalado, el ciclo no pasa por cine
        self.assertEqual(d["con"], ["code", "upgrades", "cine", "chat"])
        self.assertEqual(sorted(d["vitales"]), sorted(M.VITALES))             # el panel y el servidor, de acuerdo
        self.assertIn("no se borra nada", d["a"])
        self.assertIn("historial de git", d["b"])
        self.assertIn("el módulo", d["c"])


if __name__ == "__main__":
    unittest.main()
