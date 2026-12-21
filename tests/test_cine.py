"""Sección CINE: tiquete de producción, películas de una carpeta, miniaturas, títulos y la API."""

import base64
import json
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from weave import cine, ejecutor, entrevista, modulos, servidor, tareas, visor

AQUI = Path(__file__).resolve().parent
FALSO = [__import__("sys").executable, str(AQUI / "hermes_falso.py")]
NODE = shutil.which("node")

PELICULA = ("<!doctype html><html><head><meta charset='utf-8'><title>La cerilla</title>"
            "<meta name=\"description\" content=\"Una cerilla que no quiere apagarse.\"></head><body>"
            "<canvas id=\"cv\"></canvas><script>const FILM={DUR:95,CHAPTERS:[[0,'Apertura'],[30,'La plaza']]};"
            "window.__seek=t=>t;" + "/* relleno */" * 400 + "</script></body></html>")
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 600
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 600


def git(repo, *args):
    r = subprocess.run(["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@localhost", *args],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise AssertionError(f"git {args}: {r.stderr or r.stdout}")
    return r.stdout.strip()


def url_de(datos, tipo="jpeg"):
    return f"data:image/{tipo};base64," + base64.b64encode(datos).decode()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cine_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)


class TestTiquete(Base):
    def test_el_bloque_tiene_el_formato_que_lee_la_skill(self):
        t = cine.texto_tiquete({
            "titulo": "Vive y deja arder", "modo": "auto", "estilo": "escenarios", "duracion": "8", "universo": "Almagre",
            "logline": "Una cerilla\nque tiene miedo de apagarse.", "tono": "melancólico",
            "sagrado": ["el final es triste", "sin violencia gráfica"], "noquiero": "narrador|música épica",
            "personajes": [{"nombre": "Ramiro", "silueta": "alto y flaco", "pelo": "negro", "magia": "agua", "quien": "el héroe"}, {}],
            "lugares": [{"nombre": "La plaza", "cuando": "noche", "reacciona": "los faroles se apagan"}],
            "bloques": [{"desde": "0:00", "hasta": "0:30", "prio": "1", "titulo": "Apertura", "ve": "la plaza vacía", "oye": "viento", "camara": "grúa"}],
            "formato": "9:16", "notas": "que respire"})
        self.assertEqual(t.splitlines()[:2], ["# TIQUETE · Vive y deja arder",
                                              "modo: auto · estilo: escenarios · duración: 8 min · universo: Almagre · estado: listo"])
        for linea in ("idea: Una cerilla que tiene miedo de apagarse.", "sensación: melancólico",
                      "SAGRADO: el final es triste | sin violencia gráfica", "NO: narrador | música épica",
                      "P1 Ramiro: alto y flaco; pelo negro; magia agua; el héroe", "L1 La plaza: noche; reacciona: los faroles se apagan",
                      "B1 [0:00–0:30] p1 Apertura", "  ve: la plaza vacía", "  oye: viento", "  cámara: grúa",
                      "técnica: textos subtitulos · idioma español · sonido completo · formato 9:16 (vertical)", "notas: que respire"):
            with self.subTest(linea=linea):
                self.assertIn(linea, t.splitlines())
        self.assertNotIn("P2", t)                                        # una ficha vacía no cuenta

    def test_valores_raros_no_rompen_y_caen_en_los_de_por_defecto(self):
        n = cine.normalizar({"modo": "assisted", "estilo": "<script>", "formato": "4:3", "personajes": "no es una lista",
                             "sagrado": None, "titulo": "x" * 500})
        self.assertEqual((n["modo"], n["estilo"], n["formato"], n["personajes"], n["sagrado"], len(n["titulo"])),
                         ("asistido", "escenarios", "16:9", [], [], 120))
        self.assertEqual(cine.normalizar(None)["modo"], "control")
        self.assertEqual(cine.normalizar("texto")["idioma"], "español")

    def test_el_encargo_dice_donde_dejar_la_pelicula_y_no_dispara_el_enrutado(self):
        t = cine.texto_tarea({"titulo": "La Cerilla Roja", "modo": "control", "logline": "arde"})
        self.assertTrue(t.startswith("Película «La Cerilla Roja», con la skill sumi-e-canvas-film en modo control."))   # así se titula la tarea
        self.assertTrue(cine.texto_tarea({"logline": "una cerilla que no quiere apagarse nunca"}).startswith("Película «una cerilla que no quiere apagarse nunca»"))
        self.assertIn("la-cerilla-roja/dist/la-cerilla-roja.html", t)
        self.assertIn("# TIQUETE · La Cerilla Roja", t)
        self.assertNotIn("/sumi-e-canvas-film", t)                       # la skill va con -s: cargarla dos veces se paga dos veces
        self.assertIn("no está instalada", cine.texto_tarea({"titulo": "x"}, con_skill=False))
        with self.assertRaises(cine.ErrorCine):
            cine.texto_tarea({"notas": "sin título ni idea"})


class TestCarpetas(Base):
    def proyecto(self):
        raiz, pasos = cine.preparar(self.tmp / "Weave-peliculas")
        return raiz

    def test_preparar_crea_el_proyecto_una_sola_vez(self):
        raiz = self.proyecto()
        self.assertTrue(cine.es_cine(raiz))
        self.assertTrue((raiz / "README.md").is_file() and (raiz / ".git").exists())
        antes = git(raiz, "rev-parse", "HEAD")
        cine.preparar(raiz)
        self.assertEqual(git(raiz, "rev-parse", "HEAD"), antes)
        self.assertEqual(git(raiz, "status", "--porcelain"), "")
        self.assertFalse(cine.es_cine(self.tmp))
        ocupada = self.tmp / "otra"
        ocupada.mkdir()
        (ocupada / "cosas.txt").write_text("x", encoding="utf-8")
        with self.assertRaises(cine.ErrorCine):
            cine.preparar(ocupada)

    def test_un_repo_que_ya_existia_solo_recibe_la_marca(self):
        repo = self.tmp / "Claude-Hollywood"
        repo.mkdir()
        (repo / "biblia.md").write_text("# biblia\n", encoding="utf-8")
        git(repo, "init", "-q", "-b", "main")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "lo mío")
        cine.preparar(repo)
        self.assertTrue(cine.es_cine(repo))
        self.assertEqual((repo / "biblia.md").read_text(encoding="utf-8"), "# biblia\n")
        self.assertEqual(git(repo, "status", "--porcelain"), "")

    def test_encuentra_las_peliculas_y_los_guiones_y_salta_lo_que_no_lo_es(self):
        raiz = self.proyecto()
        for rel, texto in {"la-cerilla/dist/la-cerilla.html": PELICULA, "la-cerilla/dist/la-cerilla-artifact.html": PELICULA,
                           "la-cerilla/GUION.md": "# Guion\n\n| escena | inicio |\n", "la-cerilla/src/10_base.js": "x",
                           "plantilla/shell.html": PELICULA, "notas.html": "<html><body>solo texto</body></html>",
                           "peliculas/otra.html": PELICULA.replace("La cerilla", "Otra").replace('"cv"></canvas>', '"cv"></canvas><meta name="formato" content="9:16">')}.items():
            p = raiz / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(texto, encoding="utf-8")
        ps = {p["ruta"]: p for p in cine.peliculas(raiz)}
        self.assertEqual(sorted(ps), ["la-cerilla/dist/la-cerilla.html", "peliculas/otra.html"])
        p = ps["la-cerilla/dist/la-cerilla.html"]
        self.assertEqual((p["titulo"], p["descripcion"], p["formato"], p["prueba"], p["nombre"]),
                         ("La cerilla", "Una cerilla que no quiere apagarse.", "16:9", True, "la-cerilla"))
        self.assertEqual([g["ruta"] for g in cine.guiones(raiz)], ["la-cerilla/GUION.md"])
        self.assertIn("| escena |", cine.guiones(raiz)[0]["texto"])
        self.assertEqual(cine.peliculas(self.tmp / "no-existe"), [])

    def test_importar_trae_la_pelicula_con_su_commit(self):
        raiz = self.proyecto()
        fuera = self.tmp / "Descargas" / "Vive y Deja Arder.html"
        fuera.parent.mkdir()
        fuera.write_text(PELICULA, encoding="utf-8")
        r = cine.importar(str(fuera), raiz)
        self.assertEqual((r["ruta"], r["titulo"]), ("peliculas/vive-y-deja-arder.html", "La cerilla"))
        self.assertIn("Trae la película «La cerilla»", git(raiz, "log", "--format=%s", "-1"))
        self.assertEqual(git(raiz, "status", "--porcelain"), "")
        self.assertTrue(fuera.exists())                                  # se copia, no se mueve
        (self.tmp / "nota.html").write_text("<p>hola</p>" * 300, encoding="utf-8")
        for malo in (self.tmp / "nota.html", self.tmp / "no-existe.html", raiz / "README.md"):
            with self.assertRaises(cine.ErrorCine):
                cine.importar(str(malo), raiz)


class TestMiniaturasYTitulos(Base):
    def test_guardar_listar_y_servir_sin_salirse_de_su_carpeta(self):
        a = cine.guardar_miniatura(self.tmp, "t7", "La Cerilla · capítulo 2!", url_de(JPG))
        b = cine.guardar_miniatura(self.tmp, "t7", "", url_de(PNG, "png"))
        self.assertRegex(a, r"^la-cerilla-capitulo-2-\d{6}\.jpg$")
        self.assertTrue(b.endswith(".png"))
        self.assertEqual(sorted(m["archivo"] for m in cine.miniaturas(self.tmp, "t7")), sorted([a, b]))
        self.assertEqual(cine.archivo_miniatura(self.tmp, "t7", a).read_bytes(), JPG)
        self.assertEqual(cine.miniaturas(self.tmp, "t8"), [])
        for malo in ("../t7/" + a, "..\\x.jpg", "x.exe", "", None):
            self.assertIsNone(cine.archivo_miniatura(self.tmp, "t7", malo))
        for clave in ("../t7", "x7", "t", ""):
            with self.assertRaises(cine.ErrorCine):
                cine.miniaturas(self.tmp, clave)

    def test_solo_entran_imagenes_de_verdad(self):
        for malo in ("data:text/html;base64," + base64.b64encode(b"<script>").decode(), url_de(b"no es un jpg" * 50),
                     url_de(b"\xff\xd8\xff" + b"0" * (cine.MAX_MINIATURA + 10)), "https://ejemplo.test/x.jpg", "", None):
            with self.assertRaises(cine.ErrorCine):
                cine.guardar_miniatura(self.tmp, "t1", "x", malo)
        self.assertFalse((self.tmp / "cine").exists())

    def test_titulos_del_modelo_limpios_y_sin_repetir(self):
        original = entrevista.consultar
        self.addCleanup(setattr, entrevista, "consultar", original)
        entrevista.consultar = lambda *a, **k: 'Claro:\n```json\n{"titulos": ["Vive y deja arder", "«La última cerilla»", "vive y deja arder", "", "X"]}\n```'
        self.assertEqual(cine.pedir_titulos("una cerilla que no quiere apagarse"), ["Vive y deja arder", "La última cerilla"])
        entrevista.consultar = lambda *a, **k: "1. Fuego lento\n2) La cerilla\n- Ceniza y nieve"            # sin JSON: una línea por título
        self.assertEqual(cine.pedir_titulos("una cerilla que no quiere apagarse"), ["Fuego lento", "La cerilla", "Ceniza y nieve"])
        entrevista.consultar = lambda *a, **k: ""
        with self.assertRaises(cine.ErrorCine):
            cine.pedir_titulos("una cerilla que no quiere apagarse")
        with self.assertRaises(cine.ErrorCine):
            cine.pedir_titulos("corta")
        # un proyecto de películas sensible: la idea va al modelo barato de Anthropic, no al de DeepSeek
        visto = []
        entrevista.consultar = lambda texto, sensible, *a, **k: visto.append(sensible) or '{"titulos": ["Uno solo"]}'
        cine.pedir_titulos("una cerilla que no quiere apagarse", sensible=True)
        cine.pedir_titulos("una cerilla que no quiere apagarse")
        self.assertEqual(visto, [True, False])
        self.assertEqual(entrevista.modelo_para(True)[0], "anthropic")


class TestSeccionYSkill(Base):
    def test_las_peliculas_tienen_su_pestana(self):
        con = tareas.conectar(self.tmp / "weave.db")
        self.addCleanup(con.close)
        pc = tareas.alta_proyecto(con, str(self.tmp / "pelis"), "")["id"]
        pn = tareas.alta_proyecto(con, str(self.tmp / "app"), "")["id"]
        el = {"proveedor": "anthropic", "modelo": "claude-sonnet-5-5", "esfuerzo": "medium"}
        t1, t2 = tareas.crear(con, pc, "una película", el), tareas.crear(con, pn, "una tarea", el)
        t3 = tareas.crear(con, pc, "un chat", el, tipo="chat")
        ids = lambda s: sorted(t["id"] for t in tareas.lista(con, seccion=s, ids_cine=[pc]))
        self.assertEqual((ids("cine"), ids("code"), ids("chat"), ids("upgrades")), ([t1], [t2], [t3], []))
        self.assertEqual(sorted(t["id"] for t in tareas.lista(con, seccion="cine")), [])       # sin proyecto de películas, nada
        self.assertEqual([tareas.seccion_de(tareas.tarea(con, x), (), [pc]) for x in (t1, t2, t3)], ["cine", "code", "chat"])

    def test_la_sesion_de_una_pelicula_arranca_con_la_skill_una_sola_vez(self):
        pelis, hermes = self.tmp / "pelis", self.tmp / "hermes"
        (pelis).mkdir()
        (pelis / cine.MARCA).write_text("x", encoding="utf-8")
        (hermes / "skills" / "creative" / cine.SKILL).mkdir(parents=True)
        (hermes / "skills" / "creative" / cine.SKILL / "SKILL.md").write_text("---\nname: x\n---\n", encoding="utf-8")
        self.addCleanup(setattr, modulos, "DATOS_DEFECTO", modulos.DATOS_DEFECTO)   # que no dependa de si esta máquina tiene Cine instalado
        modulos.DATOS_DEFECTO = self.tmp / "data" / "modulos"
        original = cine.skill_lista
        self.addCleanup(setattr, cine, "skill_lista", original)
        cine.skill_lista = lambda h=None: original(hermes)
        base = {"proveedor": "anthropic", "modelo": "m", "esfuerzo": "low", "sesion_id": None, "tipo": None}
        nueva = ejecutor.comando(dict(base, proyecto_ruta=str(pelis)), "p.md", "hermes")
        self.assertEqual(nueva[-2:], ["-s", cine.SKILL])
        self.assertNotIn("-s", ejecutor.comando(dict(base, proyecto_ruta=str(pelis), sesion_id="abc"), "p.md", "hermes"))   # al retomar ya la tiene
        self.assertNotIn("-s", ejecutor.comando(dict(base, proyecto_ruta=str(self.tmp)), "p.md", "hermes"))                 # otro proyecto
        cine.skill_lista = lambda h=None: None
        self.assertNotIn("-s", ejecutor.comando(dict(base, proyecto_ruta=str(pelis)), "p.md", "hermes"))                    # skill sin instalar

    @unittest.skipUnless(NODE, "node no está instalado")
    def test_el_puente_contesta_la_ficha_y_el_fotograma_de_una_pelicula(self):
        js = """
const enviados=[];const P={postMessage:m=>enviados.push(m)};
const oyentes={};const window={parent:P};
const addEventListener=(t,f)=>{(oyentes[t]=oyentes[t]||[]).push(f)};
const location={pathname:'/v/t1/x.html'},console={log(){},info(){},warn(){},error(){},debug(){}};
const requestAnimationFrame=f=>f();let saltos=[];
const document={title:'La cerilla',getElementById:()=>({width:1920,height:1080,toDataURL:()=>'data:image/jpeg;base64,AAAA'}),querySelector:()=>null};
const FILM={DUR:95,CHAPTERS:[[0,'Apertura'],[30,'La plaza']]};const __seek=t=>{saltos.push(t)};
globalThis.window=window;window.window=window;
%s
(async()=>{
 for(const m of [{weave:2,id:1,orden:'ficha'},{weave:2,id:2,orden:'fotograma',t:12.5},{weave:2,id:3,orden:'saltar',t:40},{weave:1,id:4,orden:'ficha'},{weave:2,id:5,orden:'otra'}])
  for(const f of oyentes.message)await f({source:P,data:m});
 for(const f of oyentes.message)await f({source:{},data:{weave:2,id:9,orden:'ficha'}});      // de otra ventana: ni caso
 console.log=(...a)=>process.stdout.write(a.join(' '));
 console.log(JSON.stringify({r:enviados.filter(m=>m.weave===2),saltos}));
})();
""" % visor.PUENTE.replace("if(window.weave)return;", "").replace("if(!P||P===window)return;", "").replace("const P=window.parent;", "")
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "p.js"
            ruta.write_text(js, encoding="utf-8")
            r = subprocess.run([NODE, str(ruta)], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(r.stdout)
        ficha, foto, salto = d["r"]
        self.assertEqual((ficha["id"], ficha["titulo"], ficha["dur"], ficha["capitulos"], ficha["prueba"]),
                         (1, "La cerilla", 95, [[0, "Apertura"], [30, "La plaza"]], True))
        self.assertEqual((foto["id"], foto["t"], foto["imagen"], foto["ancho"]), (2, 12.5, "data:image/jpeg;base64,AAAA", 1920))
        self.assertEqual((salto["id"], salto["ok"]), (3, True))
        self.assertEqual(d["saltos"], [12.5, 40])
        self.assertIn("setTimeout(fin,300)", visor.PUENTE)     # con la ventana en segundo plano no hay cuadros: contesta igual

    @unittest.skipUnless(NODE, "node no está instalado")
    def test_el_puente_contesta_aunque_el_navegador_no_de_cuadros(self):
        js = """
const enviados=[];const P={postMessage:m=>enviados.push(m)};const oyentes={};const window={parent:P};
const addEventListener=(t,f)=>{(oyentes[t]=oyentes[t]||[]).push(f)};
const location={pathname:'/x'},console={log(){},info(){},warn(){},error(){},debug(){}};
const requestAnimationFrame=f=>{};                                  // ventana en segundo plano: nunca llama
const document={title:'x',getElementById:()=>({width:8,height:8,toDataURL:()=>'data:image/jpeg;base64,AAAA'}),querySelector:()=>null};
const FILM={DUR:9,CHAPTERS:[]};const __seek=t=>{};
%s
(async()=>{for(const f of oyentes.message)await f({source:P,data:{weave:2,id:1,orden:'fotograma',t:3}});
 process.stdout.write(JSON.stringify(enviados.filter(m=>m.weave===2)))})();
""" % visor.PUENTE.replace("if(window.weave)return;", "").replace("if(!P||P===window)return;", "").replace("const P=window.parent;", "")
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "p.js"
            ruta.write_text(js, encoding="utf-8")
            r = subprocess.run([NODE, str(ruta)], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        (foto,) = json.loads(r.stdout)
        self.assertEqual((foto["ok"], foto["imagen"]), (True, "data:image/jpeg;base64,AAAA"))


class TestAPI(Base):
    def setUp(self):
        super().setUp()
        db = self.tmp / "weave.db"
        prueba = self

        class M(servidor.Manejador):
            ruta_db = db
            ejecutor = ejecutor.Ejecutor(db, hermes=FALSO)
            modulos = modulos.Modulos(prueba.tmp / "Weave-modulos", prueba.tmp / "data" / "modulos")
            ruta_cine = prueba.tmp / "Weave-peliculas"
            hermes_cine = prueba.tmp / "hermes"

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), M)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def pedir(self, metodo, ruta, cuerpo=None, crudo=False):
        h = {"Content-Type": "application/json", "X-Weave": "1"} if metodo == "POST" else {}
        req = urllib.request.Request(self.url + ruta, method=metodo, headers=h,
                                     data=json.dumps(cuerpo or {}).encode() if metodo == "POST" else None)
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                b = r.read()
                return (r.status, b, r.headers.get("Content-Type")) if crudo else (r.status, json.loads(b or b"null"))
        except urllib.error.HTTPError as e:
            b = e.read()
            e.close()
            return (e.code, b, None) if crudo else (e.code, json.loads(b))

    def esperar(self, tid):
        for _ in range(300):
            st, t = self.pedir("GET", f"/api/tareas/{tid}")
            if t["estado"] in ("lista", "error", "parada") and not t["trabajando"]:
                return t
            threading.Event().wait(0.2)
        self.fail("la tarea no terminó")

    def test_de_la_seccion_vacia_a_una_pelicula_con_su_rama(self):
        st, c = self.pedir("GET", "/api/cine")
        self.assertEqual((st, c["proyecto"], c["skill"], c["peliculas"]), (200, None, False, []))
        st, r = self.pedir("POST", "/api/cine/nueva", {"tiquete": {"notas": "nada"}})
        self.assertEqual(st, 400)
        st, r = self.pedir("POST", "/api/cine/nueva", {"tiquete": {"titulo": "La cerilla", "logline": "escribe guion", "modo": "auto"}})
        self.assertEqual(st, 200, r)
        t = self.esperar(r["id"])
        self.assertEqual((t["seccion"], Path(t["proyecto_ruta"]).name), ("cine", "Weave-peliculas"))
        self.assertIn("# TIQUETE · La cerilla", t["texto"])
        self.assertTrue(t["rama"].startswith("weave/t"))
        self.assertEqual([x["id"] for x in self.pedir("GET", "/api/tareas?seccion=cine")[1]], [r["id"]])
        self.assertEqual(self.pedir("GET", "/api/tareas?seccion=code")[1], [])
        # lo que hay en su rama, y una miniatura
        (Path(t["worktree"]) / "la-cerilla" / "dist").mkdir(parents=True)
        (Path(t["worktree"]) / "la-cerilla" / "dist" / "la-cerilla.html").write_text(PELICULA, encoding="utf-8")
        (Path(t["worktree"]) / "la-cerilla" / "GUION.md").write_text("# Guion\n", encoding="utf-8")
        clave = f"t{r['id']}"
        st, o = self.pedir("GET", f"/api/cine/{clave}")
        self.assertEqual(([p["ruta"] for p in o["peliculas"]], [g["ruta"] for g in o["guiones"]], o["miniaturas"]),
                         (["la-cerilla/dist/la-cerilla.html"], ["la-cerilla/GUION.md"], []))
        st, m = self.pedir("POST", f"/api/cine/{clave}/miniatura", {"nombre": "La cerilla", "imagen": url_de(JPG)})
        self.assertEqual((st, len(m["miniaturas"])), (200, 1))
        st, cuerpo, tipo = self.pedir("GET", f"/api/cine/{clave}/miniatura/{m['archivo']}", crudo=True)
        self.assertEqual((st, cuerpo, tipo), (200, JPG, "image/jpeg"))
        self.assertEqual(self.pedir("GET", f"/api/cine/{clave}/miniatura/no.jpg", crudo=True)[0], 404)
        self.assertEqual(self.pedir("POST", f"/api/cine/{clave}/miniatura", {"imagen": "data:text/html;base64,AAAA"})[0], 400)

    def test_un_origen_que_no_es_de_peliculas_se_rechaza(self):
        otro = self.tmp / "app"
        st, p = self.pedir("POST", "/api/proyectos", {"ruta": str(otro), "crear": True})
        self.assertEqual(self.pedir("GET", f"/api/cine/p{p['id']}")[0], 400)
        self.assertEqual(self.pedir("POST", f"/api/cine/p{p['id']}/miniatura", {"imagen": url_de(JPG)})[0], 400)
        self.assertFalse((self.tmp / "data" / "cine").exists())

    def test_importar_a_la_filmoteca(self):
        fuera = self.tmp / "vive.html"
        fuera.write_text(PELICULA, encoding="utf-8")
        st, r = self.pedir("POST", "/api/cine/importar", {"ruta": str(fuera)})
        self.assertEqual((st, r["ruta"]), (200, "peliculas/vive.html"))
        st, c = self.pedir("GET", "/api/cine")
        self.assertEqual(([p["titulo"] for p in c["peliculas"]], Path(c["proyecto"]["ruta"]).name), (["La cerilla"], "Weave-peliculas"))
        self.assertEqual([p["cine"] for p in self.pedir("GET", "/api/proyectos")[1]], [True])     # el panel lo saca de los selectores de CODE y CHAT
        self.assertEqual(self.pedir("POST", "/api/cine/importar", {"ruta": str(self.tmp / "no.html")})[0], 400)


if __name__ == "__main__":
    unittest.main()
