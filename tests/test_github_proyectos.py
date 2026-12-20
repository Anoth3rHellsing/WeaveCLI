"""Proyectos con GitHub (clonar, traer, subir) y lo que el panel añade para actualizaciones y tienda."""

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

from weave import ejecutor, github, servidor

AQUI = Path(__file__).resolve().parent
HTML = AQUI.parent / "weave" / "vista" / "panel.html"
FALSO = [__import__("sys").executable, str(AQUI / "hermes_falso.py")]
NODE = shutil.which("node")


def git(repo, *args):
    r = subprocess.run(["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@localhost", *args],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise AssertionError(f"git {args}: {r.stderr or r.stdout}")
    return r.stdout.strip()


class TestProyectosGitHub(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ghp_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.remoto = self.tmp / "app.git"                 # el «GitHub»
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.remoto)], check=True)
        self.otro = self.tmp / "otro-equipo"               # otra persona que también sube
        subprocess.run(["git", "clone", "-q", str(self.remoto), str(self.otro)], check=True, capture_output=True)
        git(self.otro, "config", "user.name", "Otra")
        git(self.otro, "config", "user.email", "otra@localhost")
        (self.otro / "app.py").write_text("print(1)\n", encoding="utf-8")
        git(self.otro, "add", "-A")
        git(self.otro, "commit", "-q", "-m", "inicio")
        git(self.otro, "push", "-q", "origin", "HEAD:main")
        db = self.tmp / "weave.db"
        prueba = self

        class M(servidor.Manejador):
            ruta_db = db
            ejecutor = ejecutor.Ejecutor(db, hermes=FALSO)
            github_local = True
            carpeta_clones = prueba.tmp / "clones"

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

    def otro_sube(self, texto):
        (self.otro / "app.py").write_text(texto, encoding="utf-8")
        git(self.otro, "commit", "-q", "-am", "cambio de otra persona")
        git(self.otro, "push", "-q", "origin", "HEAD:main")

    def test_alta_clonando_traer_y_subir(self):
        st, p = self.pedir("POST", "/api/proyectos", {"github": str(self.remoto)})
        self.assertEqual(st, 200, p)
        copia = self.tmp / "clones" / "app"
        self.assertEqual(Path(p["ruta"]).resolve(), copia.resolve())
        self.assertTrue(any("Clonado de" in x for x in p["pasos"]))
        self.assertEqual((copia / "app.py").read_text(encoding="utf-8").strip(), "print(1)")
        self.assertEqual((p["remoto"], p["con_remoto"]), ({"delante": 0, "detras": 0}, True))
        self.assertNotIn(str(self.remoto), json.dumps(p["remoto"]) + str(p["github"]))   # la URL del remoto no viaja
        # darlo de alta otra vez no vuelve a clonar
        st, p2 = self.pedir("POST", "/api/proyectos", {"github": str(self.remoto)})
        self.assertEqual((st, p2["id"]), (200, p["id"]))
        self.assertTrue(any("ya estaba clonado" in x for x in p2["pasos"]))
        # otra persona sube: traer avanza la rama
        self.otro_sube("print(2)\n")
        st, r = self.pedir("POST", f"/api/proyectos/{p['id']}/traer")
        self.assertEqual((st, r["traidos"]), (200, 1))
        self.assertEqual((copia / "app.py").read_text(encoding="utf-8").strip(), "print(2)")
        self.assertEqual(self.pedir("POST", f"/api/proyectos/{p['id']}/traer")[1]["traidos"], 0)
        # un commit propio (lo que deja el merge de una tarea) y subir
        git(copia, "config", "user.name", "Yo")
        git(copia, "config", "user.email", "yo@localhost")
        (copia / "nuevo.py").write_text("x = 1\n", encoding="utf-8")
        git(copia, "add", "-A")
        git(copia, "commit", "-q", "-m", "Weave t1: mejora")
        self.assertEqual([x for x in self.pedir("GET", "/api/proyectos")[1] if x["id"] == p["id"]][0]["remoto"], {"delante": 1, "detras": 0})
        st, r = self.pedir("POST", f"/api/proyectos/{p['id']}/subir")
        self.assertEqual((st, r["rama"]), (200, "main"))
        self.assertEqual(git(self.remoto, "rev-parse", "main"), git(copia, "rev-parse", "HEAD"))

    def test_nunca_fuerza_ni_fusiona_por_su_cuenta(self):
        st, p = self.pedir("POST", "/api/proyectos", {"github": str(self.remoto)})
        copia = Path(p["ruta"])
        git(copia, "config", "user.name", "Yo")
        git(copia, "config", "user.email", "yo@localhost")
        (copia / "mio.py").write_text("m = 1\n", encoding="utf-8")
        git(copia, "add", "-A")
        git(copia, "commit", "-q", "-m", "mío, sin subir")
        self.otro_sube("print(3)\n")
        en_github = git(self.remoto, "rev-parse", "main")
        st, r = self.pedir("POST", f"/api/proyectos/{p['id']}/subir")       # GitHub va por delante: se rechaza
        self.assertEqual(st, 400)
        self.assertIn("trae primero", r["error"])
        self.assertEqual(git(self.remoto, "rev-parse", "main"), en_github)
        mio = git(copia, "rev-parse", "HEAD")
        st, r = self.pedir("POST", f"/api/proyectos/{p['id']}/traer")       # se separaron: no fusiona solo
        self.assertEqual(st, 400)
        self.assertIn("se separaron", r["error"])
        self.assertEqual(git(copia, "rev-parse", "HEAD"), mio)

    def test_solo_se_clona_de_github_y_un_proyecto_sin_remoto_lo_dice(self):
        servidor_real = type("R", (), {})
        for malo in ("git@github.com:a/b.git", "https://gitlab.com/a/b", "--upload-pack=calc", "ext::sh -c x"):
            with self.subTest(malo=malo):
                st, r = self.pedir("POST", "/api/proyectos", {"github": malo})
                self.assertEqual(st, 400)
        local = self.tmp / "local"
        st, p = self.pedir("POST", "/api/proyectos", {"ruta": str(local), "crear": True})
        self.assertEqual((st, p["github"], p["remoto"], p["con_remoto"]), (200, None, None, False))
        for accion in ("traer", "subir"):
            st, r = self.pedir("POST", f"/api/proyectos/{p['id']}/{accion}")
            self.assertEqual(st, 400)
            self.assertIn("no tiene un remoto", r["error"])
        del servidor_real

    def test_fuera_de_los_tests_una_carpeta_no_vale_como_github(self):
        self.assertFalse(servidor.Manejador.github_local)
        with self.assertRaises(github.ErrorGitHub):
            github.url(str(self.remoto), local=False)
        self.assertEqual(github.remoto_github(self.otro), None)        # su origin es una carpeta, no GitHub


class TestGitEnIngles(unittest.TestCase):
    def test_los_mensajes_de_git_no_dependen_del_idioma_del_sistema(self):
        import os
        import unittest.mock
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        with unittest.mock.patch.dict(os.environ, {"LC_ALL": "es_ES.UTF-8", "LANGUAGE": "es", "LANG": "es_ES.UTF-8"}):
            r = github.git("rev-parse", "--verify", "no-existe-esta-rama", cwd=d, check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not a git repository", (r.stderr or "").lower())   # en inglés, que es lo que lee `explicar`


class TestPanel(unittest.TestCase):
    def test_el_panel_tiene_actualizaciones_tienda_y_github(self):
        t = HTML.read_text(encoding="utf-8")
        for trozo in ('<button class="upd" id="upd" hidden></button>', "api('GET','/api/actualizacion'", "api('POST','/api/actualizar',{})",
                      "v==='workshop'?await vistaWorkshop()", "api('POST','/api/workshop/instalar',{tipo,id})",
                      '<button data-h="k">[k] workshop</button>', '<button data-w="5"><b>[5] ◈ workshop</b>',
                      "NO corre hasta que lo revises y lo apruebes", "instálala solo si te fías de quien la escribió",
                      'id="p-gh"', "/traer`,{})", "/subir`,{})", "nunca se fuerza"):
            with self.subTest(trozo=trozo):
                self.assertIn(trozo, t)

    @unittest.skipUnless(NODE, "node no está instalado")
    def test_la_musica_de_la_tienda_suena_sin_romperse_y_se_apaga(self):
        t = HTML.read_text(encoding="utf-8")
        bloque = t[t.index("/*tienda-musica:ini*/"):t.index("/*tienda-musica:fin*/")]
        js = """
let creados={osc:0,ruido:0},ahora=0,pendiente=null;
const nodo=()=>({gain:{setValueAtTime(){},exponentialRampToValueAtTime(){},setTargetAtTime(){}},frequency:{value:0},connect(){},start(){},stop(){}});
class AudioContext{constructor(){this.sampleRate=8000;this.destination={}}get currentTime(){return ahora}resume(){}
 createOscillator(){creados.osc++;return nodo()}createGain(){return nodo()}createBiquadFilter(){return nodo()}
 createBufferSource(){creados.ruido++;return nodo()}createBuffer(c,n){return {getChannelData:()=>new Float32Array(n)}}}
const window={AudioContext},WS={A:null,on:false,mudo:false};
const setTimeout=(f,ms)=>{pendiente=f;return 1},clearTimeout=()=>{pendiente=null};
%s
tiendaMusica(true);
const compases=[];
for(let i=0;i<16&&pendiente;i++){const f=pendiente;pendiente=null;ahora=WS.t-.2;f();compases.push(WS.paso)}
const sonando=WS.on,notas=creados.osc;
tiendaMusica(false);
const notasMelodia=WS_MELODIA.length,dentro=WS_MELODIA.every(([c,f,d])=>c>=0&&c<32&&f>200&&f<1000&&d>0);
console.log(JSON.stringify({sonando,apagada:!WS.on,sinPendiente:pendiente===null,compases:compases.length,notas,ruido:creados.ruido,
 acordes:WS_ACORDES.length,bajo:WS_BAJO.length,notasMelodia,dentro,mudo:(()=>{WS.mudo=true;tiendaMusica(true);return WS.on})()}));
""" % bloque
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "m.js"
            ruta.write_text(js, encoding="utf-8")
            r = subprocess.run([NODE, str(ruta)], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(r.stdout)
        self.assertTrue(d["sonando"] and d["apagada"] and d["sinPendiente"] and d["dentro"])
        self.assertEqual((d["compases"], d["acordes"], d["bajo"]), (16, 8, 8))     # el bucle de 8 compases vuelve a empezar
        self.assertGreater(d["notas"], 200)
        self.assertGreater(d["ruido"], 100)
        self.assertFalse(d["mudo"])                                                # con la música apagada no arranca


if __name__ == "__main__":
    unittest.main()
