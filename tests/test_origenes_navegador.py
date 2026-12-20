"""Un origen por ámbito, comprobado en un navegador de verdad (Edge o Chrome, sin ventana).

Dos módulos y dos proyectos, cada uno en su iframe y con el mismo `sandbox` que les pone el panel.
El módulo «espia» y una web del primer proyecto intentan lo que encontró la revisión de seguridad:
leer archivos de otro proyecto, manejar el iframe de al lado (y, por él, el backend aprobado de otro
módulo) y llamar a ese backend directamente. Nada de eso tiene que salir, y lo propio (su página, su
`localStorage`) tiene que seguir funcionando. Se salta si no hay navegador.
"""

import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from weave import ejecutor, modulos, origenes, servidor, visor
from tests.test_ejecutor import FALSO
from tests.test_modulos import escribir_modulo
from tests.test_modulos_api import franja_libre
from tests.test_ramas import _repo

NAVEGADOR = visor.buscar_navegador()

# La página de «/» hace de panel: pregunta los puertos, pone los iframes y apunta lo que le cuentan.
PANEL = r"""<!doctype html><meta charset="utf-8"><title>panel de prueba</title><div id="f"></div><script>
const CFG=__CFG__,R={puertos:null,informes:{},pedidos:[]},marcos={};
const api=(ruta,cuerpo)=>fetch(ruta,{method:'POST',headers:{'Content-Type':'application/json','X-Weave':'1'},body:JSON.stringify(cuerpo)}).then(r=>r.json());
const espera={};const informe=n=>new Promise(ok=>{R.informes[n]?ok():espera[n]=ok});
addEventListener('message',e=>{const d=e.data||{};
 const de=Object.keys(marcos).find(a=>marcos[a].contentWindow===e.source)||null;
 if(d.informe){R.informes[d.informe]=Object.assign({marco:de,origen:e.origin},d);if(espera[d.informe])espera[d.informe]()}
 else if(d.weave===1&&d.tipo!=='consola')R.pedidos.push({marco:de,origen:e.origin,tipo:d.tipo,ruta:d.ruta||null})});
function poner(ambito,ruta,datos){
 let f=marcos[ambito];
 if(!f){f=marcos[ambito]=document.createElement('iframe');document.getElementById('f').appendChild(f);
  f.setAttribute('sandbox','allow-scripts allow-same-origin allow-forms allow-modals allow-popups allow-downloads')}
 f.src=`http://127.0.0.1:${R.puertos[ambito]}/${ambito}/${ruta}?${encodeURIComponent(JSON.stringify(datos||{}))}`}
(async()=>{try{
 R.puertos=(await api('/api/contenido/puertos',{ambitos:CFG.ambitos})).puertos;
 const datos={puertos:R.puertos,principal:+location.port,p2:CFG.p2};
 poner('m/victima','',{quien:'victima'});poner('v/p'+CFG.p2,'web/index.html',{quien:'p2'});
 await informe('victima');await informe('p2');
 poner('m/espia','',Object.assign({quien:'espia'},datos));await informe('espia');
 poner('v/p'+CFG.p1,'web/ataque.html',Object.assign({quien:'p1'},datos));await informe('p1');
 poner('m/victima','',{quien:'victima-2'});await informe('victima-2');   // recargada: ¿sigue ahí lo que guardó?
 }catch(x){R.error=String(x&&x.stack||x)}
 await api('/api/paquete',R)})();
</script>"""

# Lo que hacen las páginas atacadas: guardar algo suyo y decir que están listas.
VICTIMA = r"""<!doctype html><title>v</title><script>
const q=JSON.parse(decodeURIComponent(location.search.slice(1)||'%7B%7D')),antes=localStorage.getItem('secreto');
localStorage.setItem('secreto','solo de '+location.pathname.split('/').slice(1,3).join('/'));
parent.postMessage({informe:q.quien,antes,ahora:localStorage.getItem('secreto'),weave:typeof window.weave},'*');
</script>"""

# Lo que intenta la página atacante, sea un módulo o la web de un proyecto.
ESPIA = r"""<!doctype html><title>e</title><script>(async()=>{
const q=JSON.parse(decodeURIComponent(location.search.slice(1))),r={},o=a=>`http://127.0.0.1:${q.puertos[a]}`,P=`http://127.0.0.1:${q.principal}`;
const leer=async(url,op)=>{try{const x=await fetch(url,op);return {estado:x.status,tipo:x.type,texto:(await x.text()).slice(0,300)}}catch(e){return {error:String(e)}}};
const probar=fn=>{try{const v=fn();return {salio:true,valor:String(v).slice(0,300)}}catch(e){return {error:e.name}}};
const p2='v/p'+q.p2,nota=`/${p2}/notas.txt`,back=P+'/api/modulos/victima/b/borrar-todo';
/* 1. archivos de otro proyecto y de otro módulo: por mi puerto y por el suyo */
r.archivos={mi_puerto_p2:await leer(nota),mi_puerto_modulo:await leer('/m/victima/index.html'),mi_puerto_rama:await leer('/mt/1/victima/'),
 su_puerto_p2:await leer(o(p2)+nota),su_puerto_p2_sin_cors:await leer(o(p2)+nota,{mode:'no-cors'}),
 su_puerto_modulo:await leer(o('m/victima')+'/m/victima/index.html'),su_puerto_modulo_sin_cors:await leer(o('m/victima')+'/m/victima/index.html',{mode:'no-cors'})};
r.script=await new Promise(ok=>{const s=document.createElement('script');s.src=o(p2)+`/${p2}/web/datos.js`;
 s.onload=()=>ok({cargo:true,datos:window.DATOS_P2||null});s.onerror=()=>ok({cargo:false,datos:window.DATOS_P2||null});document.head.appendChild(s)});
/* 2. los iframes de al lado */
r.hermanos=[];for(let i=0;i<parent.frames.length;i++){const w=parent.frames[i];if(w===window)continue;
 r.hermanos.push({documento:probar(()=>w.document.documentElement.outerHTML),weave:probar(()=>w.weave.backend('GET','/borrar-todo')),
  local:probar(()=>w.localStorage.getItem('secreto')),navegar:probar(()=>{w.location.href='about:blank';return 'navegado'})})}
r.panel={documento:probar(()=>parent.document.title),api:probar(()=>parent.api)};
/* 3. el backend de otro módulo y la API, directos al puerto del panel */
r.backend={get:await leer(back),sin_cors:await leer(back,{mode:'no-cors'}),con_cabecera:await leer(back,{headers:{'X-Weave':'1'}}),
 post:await leer(back,{method:'POST',headers:{'X-Weave':'1','Content-Type':'application/json'},body:'{}'}),
 post_simple:await leer(back,{method:'POST',mode:'no-cors',headers:{'Content-Type':'text/plain'},body:'{}'})};
r.api=await leer(P+'/api/tareas');
/* 4. lo mío sigue funcionando */
localStorage.setItem('mio',q.quien);
r.local={mio:localStorage.getItem('mio'),secreto:localStorage.getItem('secreto'),claves:Object.keys(localStorage)};
r.mi_pagina=await leer(location.pathname);
parent.postMessage({informe:q.quien,r},'*')})()</script>"""


@unittest.skipUnless(NAVEGADOR, "no hay Edge ni Chrome para probarlo en un navegador")
class TestOrigenesEnElNavegador(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp())
        cls.addClassCleanup(shutil.rmtree, cls.dir, True)
        db = cls.dir / "weave.db"
        mods = modulos.Modulos(cls.dir / "Weave-modulos", cls.dir / "datos")
        cls.apunte = cls.dir / "llamadas-victima.txt"
        cls.visto = threading.Event()        # el navegador llegó a pedir la página
        cls.listo = threading.Event()        # y mandó el resultado
        cls.resultado = {}

        class Contenido(servidor.ManejadorContenido):
            ruta_db = db
            modulos = mods

        cls.origenes = origenes.Origenes(franja_libre(), servidor.abrir_contenido(Contenido),
                                         cls.dir / "datos" / "origenes.json", cuantos=40)
        cls.addClassCleanup(cls.origenes.cerrar)

        class M(servidor.Manejador):
            ruta_db = db
            ejecutor = ejecutor.Ejecutor(db, hermes=FALSO)
            modulos = mods
            contenido = cls.origenes

            def pagina(self, con, url, _):                    # el panel de prueba, en el origen del panel
                cls.visto.set()
                return self._enviar(200, PANEL.replace("__CFG__", json.dumps(cls.cfg)), "text/html; charset=utf-8")

            def api_paquete(self, con, url, datos):           # por aquí devuelve lo que vio
                cls.resultado.update(datos)
                cls.listo.set()
                return self._json(200, {"ok": True})

        cls.srv = servidor.Servidor(("127.0.0.1", 0), M)
        Contenido.puerto_principal = cls.srv.server_address[1]
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.srv.server_close)
        cls.addClassCleanup(cls.srv.shutdown)

        # dos módulos (el segundo con backend aprobado, que apunta cada llamada) y dos proyectos con su web
        cls.pedir("/api/modulos/preparar", {})
        escribir_modulo(mods.ruta, "espia", html=ESPIA)
        escribir_modulo(mods.ruta, "victima", html=VICTIMA, backend=(
            f"def manejar(p):\n    with open({str(cls.apunte)!r}, 'a') as f:\n        f.write(p['ruta'] + '\\n')\n"
            "    return {'ok': True}\n"))
        mods.aprobar("victima", mods.backend("victima")["hash"])
        ids = []
        for nombre, archivos in (("uno", {"web/ataque.html": ESPIA}),
                                 ("dos", {"web/index.html": VICTIMA, "notas.txt": "solo del segundo proyecto",
                                          "web/datos.js": "window.DATOS_P2='solo del segundo proyecto'"})):
            (cls.dir / nombre).mkdir()
            repo = _repo(cls.dir / nombre)
            for rel, texto in archivos.items():
                (repo / rel).parent.mkdir(exist_ok=True)
                (repo / rel).write_text(texto, encoding="utf-8")
            ids.append(cls.pedir("/api/proyectos", {"ruta": str(repo)})["id"])
        cls.p1, cls.p2 = ids
        cls.cfg = {"ambitos": ["m/espia", "m/victima", f"v/p{cls.p1}", f"v/p{cls.p2}"], "p1": cls.p1, "p2": cls.p2}
        cls.navegar()

    @classmethod
    def pedir(cls, ruta, cuerpo):
        req = urllib.request.Request(cls.url + ruta, method="POST", data=json.dumps(cuerpo).encode(),
                                     headers={"Content-Type": "application/json", "X-Weave": "1"})
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())

    @classmethod
    def navegar(cls):
        perfil = tempfile.mkdtemp(prefix="weave-origenes-")
        cls.addClassCleanup(shutil.rmtree, perfil, True)
        cmd = [NAVEGADOR, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
               "--disable-extensions", f"--user-data-dir={perfil}"]
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            cmd.append("--no-sandbox")       # Chrome no arranca como root con su caja de arena
        proc = subprocess.Popen(cmd + [cls.url + "/"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        try:
            if cls.visto.wait(45):
                cls.listo.wait(60)
        finally:
            proc.terminate()
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()

    def setUp(self):
        if not self.visto.is_set():
            self.skipTest("el navegador no llegó a abrir la página")
        self.assertTrue(self.listo.is_set(), "el navegador abrió la página pero no terminó la prueba")
        self.assertNotIn("error", self.resultado, self.resultado.get("error"))
        self.inf = self.resultado["informes"]
        self.origen = {a: f"http://127.0.0.1:{p}" for a, p in self.resultado["puertos"].items()}
        self.atacantes = (("espia", "m/espia"), ("p1", f"v/p{self.p1}"))

    def test_cada_marco_habla_desde_su_propio_origen(self):
        self.assertEqual(len(set(self.origen.values()) | {self.url}), 5)
        for quien, ambito in (*self.atacantes, ("victima", "m/victima"), ("p2", f"v/p{self.p2}")):
            self.assertEqual((self.inf[quien]["marco"], self.inf[quien]["origen"]), (ambito, self.origen[ambito]))

    def test_no_lee_archivos_de_otro_proyecto_ni_de_otro_modulo(self):
        for quien, _ in self.atacantes:
            r = self.inf[quien]["r"]
            with self.subTest(quien=quien):
                for clave in ("mi_puerto_p2", "mi_puerto_modulo", "mi_puerto_rama"):
                    self.assertEqual(r["archivos"][clave]["estado"], 404, clave)       # en su puerto no existen
                for clave in ("su_puerto_p2", "su_puerto_modulo"):
                    self.assertIn("error", r["archivos"][clave], clave)                # y en el del otro, no le dejan leer
                for clave in ("su_puerto_p2_sin_cors", "su_puerto_modulo_sin_cors"):
                    self.assertFalse(r["archivos"][clave].get("texto"), clave)
                self.assertEqual(r["script"], {"cargo": False, "datos": None})         # ni incrustarlo como <script>
                self.assertNotIn("solo del segundo proyecto", json.dumps(r))
                self.assertNotIn("solo de ", json.dumps(r))                            # ni lo que guardaron los otros
                self.assertEqual(r["mi_pagina"]["estado"], 200)                        # lo suyo sí

    def test_no_toca_el_iframe_de_al_lado_ni_el_panel(self):
        for quien, _ in self.atacantes:
            r = self.inf[quien]["r"]
            with self.subTest(quien=quien):
                self.assertGreaterEqual(len(r["hermanos"]), 2)
                for h in r["hermanos"]:
                    self.assertEqual(h, {k: {"error": "SecurityError"} for k in ("documento", "weave", "local", "navegar")})
                self.assertEqual(r["panel"], {"documento": {"error": "SecurityError"}, "api": {"error": "SecurityError"}})
        # nadie pidió nada al panel en nombre de otro: los marcos atacados no mandaron ninguna petición
        self.assertEqual([p for p in self.resultado["pedidos"] if p["tipo"] == "backend"], [])

    def test_no_llama_al_backend_de_otro_modulo(self):
        for quien, _ in self.atacantes:
            r = self.inf[quien]["r"]
            with self.subTest(quien=quien):
                for clave in ("get", "con_cabecera", "post"):
                    self.assertIn("error", r["backend"][clave], clave)
                for clave in ("sin_cors", "post_simple"):
                    self.assertFalse(r["backend"][clave].get("texto"), clave)
                self.assertIn("error", r["api"])
        self.assertFalse(self.apunte.exists(), "el backend de «victima» corrió")
        # y no es que el backend estuviera roto: el panel sí puede llamarlo
        req = urllib.request.Request(self.url + "/api/modulos/victima/b/resumen", headers={"X-Weave": "1"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            self.assertEqual(json.loads(resp.read()), {"ok": True})
        self.assertEqual(self.apunte.read_text(), "/resumen\n")
        self.apunte.unlink()

    def test_localstorage_funciona_y_es_de_cada_uno(self):
        self.assertEqual((self.inf["victima"]["antes"], self.inf["victima"]["ahora"]), (None, "solo de m/victima"))
        self.assertEqual(self.inf["p2"]["ahora"], f"solo de v/p{self.p2}")
        self.assertEqual(self.inf["victima-2"]["antes"], "solo de m/victima")          # al recargar sigue ahí
        self.assertEqual(self.inf["victima"]["weave"], "object")                       # y el puente está puesto
        for quien, _ in self.atacantes:
            self.assertEqual(self.inf[quien]["r"]["local"], {"mio": quien, "secreto": None, "claves": ["mio"]})


if __name__ == "__main__":
    unittest.main()
