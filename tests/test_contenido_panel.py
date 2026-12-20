"""El panel y los orígenes del contenido: cada iframe, en el puerto de su ámbito (enganches y lógica JS, con node)."""

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HTML = Path(__file__).resolve().parent.parent / "weave" / "vista" / "panel.html"
NODE = shutil.which("node")


class TestConexion(unittest.TestCase):
    def test_cada_iframe_pregunta_su_puerto_y_se_ata_a_su_origen(self):
        t = HTML.read_text(encoding="utf-8")
        for trozo in ("api('POST','/api/contenido/puertos',{ambitos:[ambito]})",          # se pregunta antes de cargar
                      "o=await origenDe(a);if(MOD.frames.get(k)!==f)return;f.dataset.org=o;f.src=`${o}/${a}/`",   # módulos y vistas previas
                      "f.dataset.org=x.o;f.dataset.ambito=x.a;f.src=x.u",                 # visor
                      'data-org="${esc(org)}" data-ambito="${esc(amb)}"',                 # cine
                      "for(const [k,f] of MOD.frames)if(esDelMarco(f,e)){key=k;break}",   # un marco solo habla desde SU origen
                      "if(!key&&esDelMarco($('vframe'),e))key='visor'",
                      "e.source!==f.contentWindow||e.origin!==f.dataset.org",             # y la película, igual
                      "e.source.postMessage({weave:1,id:d.id,ok,datos,error},o)",         # la respuesta solo sale hacia él
                      "setInterval(()=>latidoContenido().catch(()=>{}),30000)",           # los puertos en uso se renuevan
                      "const op={method:m,headers:{'X-Weave':'1'}}"):                     # el backend la exige también en GET
            with self.subTest(trozo=trozo):
                self.assertIn(trozo, t)
        # ya no hay un origen común para todo el contenido
        for resto in ("puerto_contenido", "corigen"):
            self.assertNotIn(resto, t)

    def test_los_iframes_conservan_su_origen_para_que_localstorage_funcione(self):
        # El contrato de módulos promete localStorage: el sandbox no puede perder allow-same-origin.
        # El aislamiento lo da que cada ámbito tenga su puerto, no un origen opaco.
        t = HTML.read_text(encoding="utf-8")
        cajas = re.findall(r"""sandbox['"]?\s*[,=]\s*['"]([^'"]+)['"]""", t)
        self.assertEqual(len(cajas), 3, cajas)             # módulos (y vistas previas), visor y cine
        for c in cajas:
            self.assertIn("allow-same-origin", c.split())
            self.assertNotIn("allow-top-navigation", c)    # y ninguno puede llevarse la ventana del panel


@unittest.skipUnless(NODE, "node no está instalado")
class TestLogica(unittest.TestCase):
    def js(self, expresion):
        t = HTML.read_text(encoding="utf-8")
        bloque = t[t.index("/*contenido:ini*/"):t.index("/*contenido:fin*/")]
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "c.js"
            ruta.write_text("%s\nconsole.log(JSON.stringify(%s))\n" % (bloque, expresion), encoding="utf-8")
            r = subprocess.run([NODE, str(ruta)], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_el_ambito_de_cada_pestana(self):
        self.assertEqual(self.js("['m:gasto-semanal','mt:7:gasto-semanal','mt:07:x'].map(ambitoDeKey)"),
                         ["m/gasto-semanal", "mt/7/gasto-semanal", "mt/7/x"])

    def test_el_origen_sale_de_como_se_abrio_el_panel(self):
        self.assertEqual(self.js("[origenDePuerto({protocol:'http:',hostname:'127.0.0.1'},8767),"
                                 "origenDePuerto({protocol:'http:',hostname:'localhost'},8801)]"),
                         ["http://127.0.0.1:8767", "http://localhost:8801"])

    def test_un_marco_solo_habla_desde_su_origen(self):
        r = self.js("""(()=>{const w={},otra={},f={contentWindow:w,dataset:{org:'http://127.0.0.1:8767'}};
          return [esDelMarco(f,{source:w,origin:'http://127.0.0.1:8767'}),
                  esDelMarco(f,{source:w,origin:'http://127.0.0.1:8768'}),      // el marco se fue a la página de otro
                  esDelMarco(f,{source:otra,origin:'http://127.0.0.1:8767'}),   // otro marco diciendo ser de ese origen
                  esDelMarco({contentWindow:w,dataset:{}},{source:w,origin:'null'}),   // aún sin puerto
                  esDelMarco(null,{source:w,origin:'http://127.0.0.1:8767'})]})()""")
        self.assertEqual(r, [True, False, False, False, False])

    def test_lo_que_el_latido_renueva(self):
        r = self.js("""ambitosEnUso(new Map([['m:a',{dataset:{org:'http://h:1'}}],['mt:7:b',{dataset:{org:'http://h:2'}}],
                                             ['m:sin-cargar',{dataset:{}}]]),
                                    {dataset:{org:'http://h:3',ambito:'v/p3'}},null)""")
        self.assertEqual(r, [["m/a", "http://h:1"], ["mt/7/b", "http://h:2"], ["v/p3", "http://h:3"]])
        self.assertEqual(self.js("ambitosEnUso(new Map(),null,{dataset:{org:'http://h:9',ambito:'v/t5'}})"),
                         [["v/t5", "http://h:9"]])


if __name__ == "__main__":
    unittest.main()
