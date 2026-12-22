"""Colores por modelo, selector de modelo, interfaz y ritmo de refresco del panel (JS probado con node)."""

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HTML = Path(__file__).resolve().parent.parent / "weave" / "vista" / "panel.html"
NODE = shutil.which("node")
PROVS = [{"id": "anthropic", "nombre": "Anthropic (Claude)", "color": "#ff8a2e", "sensible_ok": True},
         {"id": "deepseek", "nombre": "DeepSeek", "color": "#4070ff", "sensible_ok": False},
         {"id": "openrouter", "nombre": "OpenRouter", "color": "#19d3c5", "sensible_ok": False},
         {"id": "gemini", "nombre": "Google Gemini", "color": "#f2c230", "sensible_ok": False},
         {"id": "fireworks", "nombre": "Fireworks AI", "color": None, "sensible_ok": False}]
MODELOS = [{"id": "claude-sonnet-5-5", "proveedor": "anthropic", "origen": "precios", "gratis": False, "herramientas": True},
           {"id": "deepseek-flash", "proveedor": "deepseek", "origen": "precios", "gratis": False, "herramientas": True},
           {"id": "gemini-3-pro", "proveedor": "gemini", "origen": "favorito", "gratis": False, "herramientas": None},
           {"id": "casa/charla:free", "proveedor": "openrouter", "origen": "gratis", "gratis": True, "herramientas": False}]


def _texto():
    return HTML.read_text(encoding="utf-8")


def _bloque(nombre):
    t = _texto()
    return t[t.index(f"/*{nombre}:ini*/"):t.index(f"/*{nombre}:fin*/")]


@unittest.skipUnless(NODE, "node no está instalado")
class TestSiguientePeldano(unittest.TestCase):
    def test_desde_fable_no_se_ofrece_bajar_al_mas_barato(self):
        lineas = [l for l in _texto().splitlines()
                  if l.startswith(("const ESCALERA=", "const ALIAS=", "const provDeEscalera=", "function siguiente("))]
        js = ("const S={modelos:null},valeSensible=()=>true;" + "\n".join(lineas)
              + "\nconsole.log(JSON.stringify(['claude-fable-5-2','claude-sonnet-5-5','claude-opus-5-5']"
                ".map(modelo=>siguiente({modelo}))))")
        r = subprocess.run([NODE, "-e", js], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [None, "claude-opus-5-5", None])


class TestConexion(unittest.TestCase):
    def test_los_colores_fijos_de_claude_y_deepseek_ya_no_mandan(self):
        t = _texto()
        self.assertNotIn("t.proveedor==='deepseek'", t)          # ni el estado, ni quién habla, ni el filtro sensible
        self.assertNotIn("claude:[255,138,46]", t)
        self.assertIn("st==='modelo'?colorTarea(S.t):C[st]", t)   # el acento de la app es el color del modelo que trabaja
        self.assertIn("ponerProveedores(S.modelos.proveedores)", t)
        self.assertIn('<style id="mcs"></style>', t)              # las clases de color por modelo

    def test_interfaz_clean(self):
        t = _texto()
        for trozo in ("html[data-ui=clean]{", 'data-ui="open-coded"', 'data-ui="clean"',
                      "localStorage.getItem('weave-ui')==='clean'",        # se aplica antes de pintar: sin parpadeo
                      "if(limpia()){olas=false;return}",                   # sin olas de fondo: su bucle se para
                      "on=on&&!limpia();const cv=$('ccv')", "on=on&&!limpia();const cv=$('kcv')",
                      "guardarAjustes({interfaz:tema}"):
            with self.subTest(trozo=trozo):
                self.assertIn(trozo, t)
        # el script que aplica el tema va aparte, para que el principal siga siendo el único <script> sin atributos
        self.assertEqual(t.count("<script>"), 1)

    def test_el_logo_de_clean_es_un_svg_y_no_ascii(self):
        t = _texto()
        self.assertIn("html[data-ui=clean] #logo{display:none}", t)      # el ASCII no se ve en «clean»
        self.assertIn("html[data-ui=clean] #logov{display:block}", t)
        svg = re.search(r'<svg id="logov".*?</svg>', t, re.S).group(0)
        self.assertIn('role="img" aria-label="Weave"', svg)
        self.assertEqual(svg.count('pathLength="1"'), 6)                 # cinco letras y el hilo: se dibujan con el trazo
        self.assertNotIn("<text", svg)                                   # letras dibujadas, no una fuente
        self.assertNotIn("<animate", svg)                                # la animación es CSS: se puede apagar
        # barata y apagable: solo trazo y opacidad, quieta con movimiento reducido y en modo ahorro
        for regla in ("@keyframes lv-traza{from{stroke-dashoffset:1}}", "html[data-ahorro] #logov *{animation:none!important}",
                      "@media(prefers-reduced-motion:reduce){#logov.teje *,#logov.pasa *{animation:none!important}}"):
            with self.subTest(regla=regla):
                self.assertIn(regla, t)
        self.assertNotRegex(t, r"#logov[^{]*\{[^}]*animation:[^;}]*infinite")   # nada en bucle sin fin
        self.assertIn("function logoTeje(){if(RM)return;", t)

    def test_ajustes_modelo_y_orquestador_en_el_cliente(self):
        t = _texto()
        for trozo in ('id="segaj" data-h=","', 'id="aj-auto"', "selModelo('aj-mc'", "selModelo('aj-mh'", 'id="aj-orq"', "selModelo('aj-od'",
                      'id="aj-cr"', 'id="aj-orv"', 'id="aj-esc"', 'id="aj-esm"', "escalada:{activa:ev.target.checked}", "tests:'escalada por tests'", "orquestador:{revisor:ev.target.checked}", "'/api/catalogo/refrescar'", 'id="mdl"', "'/modelo':v=>cmdModelo(v)",
                      "'/orquestar':v=>cmdOrquestar(v)", "toast(textoEleccion(e)+(e.hora_pico?",
                      "let manual=S.manual.chat||undefined;",               # el chat también admite modelo a mano
                      "{texto,orquestar:true}",                             # /orquestar en una tarea abierta
                      "nunca su valor"):                                    # de las claves solo se dice si están
            with self.subTest(trozo=trozo):
                self.assertIn(trozo, t)
        envio = t[t.index("async function enviar(v){"):t.index("function cicloSec()")]
        # lo que se enseña al enrutar es lo mismo que se lanza: enrutar, lanzar y, si hay alerta de hora
        # pico, encolar o volver a enrutar con el modelo elegido en su lugar
        self.assertEqual(envio.count("...como"), 4)
        self.assertIn("'bmnpg!wok,'.includes(k)", t)       # la coma y la k también son atajos de teclado

    def test_con_la_ventana_oculta_no_se_anima_ni_se_pregunta_tanto(self):
        t = _texto()
        self.assertIn("await espera(pausa(", t)
        self.assertRegex(t, r"function tickUi\(\)\{\n[^\n]*\n if\(document\.hidden\)return;")   # ni reloj ni oleaje
        self.assertIn("if(document.hidden||now-last<", t)                 # ni olas de fondo
        self.assertIn("addEventListener('visibilitychange'", t)


@unittest.skipUnless(NODE, "node no está instalado")
class TestLogica(unittest.TestCase):
    def js(self, expresion, bloque="colores"):
        codigo = "%s\nponerProveedores(%s);\nconst M=%s;\nconsole.log(JSON.stringify(%s))\n" % (
            _bloque("colores"), json.dumps(PROVS), json.dumps(MODELOS), expresion)
        if bloque != "colores":
            codigo = _bloque(bloque) + "\n" + codigo
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "c.js"
            ruta.write_text(codigo, encoding="utf-8")
            r = subprocess.run([NODE, str(ruta)], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_cada_proveedor_tiene_su_color_y_cada_modelo_su_matiz(self):
        c = self.js("""{sonnet:colorDe('anthropic','claude-sonnet-5-5'),opus:colorDe('anthropic','claude-opus-5-5'),
          ds:colorDe('deepseek','deepseek-flash'),gem:colorDe('gemini','gemini-3-pro'),
          fw:colorDe('fireworks','un-modelo'),fw2:colorDe('fireworks','un-modelo'),raro:colorDe('no-existe','x')}""")
        self.assertNotEqual(c["sonnet"], c["opus"])                      # misma casa, matiz distinto
        for k in ("sonnet", "opus"):                                     # los de Claude siguen siendo naranjas
            r, g, b = c[k]
            self.assertTrue(r > 200 and r > g > b, c[k])
        r, g, b = c["ds"]
        self.assertTrue(b > 200 and b > g and b > r, c["ds"])            # y los de DeepSeek, azules
        r, g, b = c["gem"]
        self.assertTrue(r > 180 and g > 150 and b < 140, c["gem"])       # Gemini, amarillo
        self.assertEqual(c["fw"], c["fw2"])                              # sin color en el catálogo: uno fijo por nombre
        for v in c.values():
            self.assertTrue(all(isinstance(x, int) and 0 <= x <= 255 for x in v) and len(v) == 3, v)

    def test_en_openrouter_manda_la_casa_del_modelo(self):
        c = self.js("""{a:casaDe('openrouter','anthropic/claude-sonnet-5-5'),g:casaDe('openrouter','google/gemini-3:free'),
          x:casaDe('openrouter','casa/charla:free'),d:casaDe('deepseek','deepseek-flash'),
          ma:marcaDe('openrouter','anthropic/claude-sonnet-5-5'),md:marcaDe('deepseek','deepseek-flash'),
          mc:marcaDe('anthropic','claude-opus-5-5'),mx:marcaDe('openrouter','meta-llama/llama-4:free'),
          igual:String(colorDe('openrouter','deepseek/deepseek-flash'))===String(colorDe('deepseek','deepseek-flash')),
          libre:String(colorDe('openrouter','x/y:free'))===String(colorDe('openrouter','x/y'))}""")
        self.assertEqual((c["a"], c["g"], c["x"], c["d"]), ("anthropic", "gemini", "casa", "deepseek"))
        self.assertEqual((c["ma"], c["md"], c["mc"], c["mx"]), ("claude", "deepseek", "claude", "meta-llama"))
        self.assertTrue(c["igual"])       # el mismo modelo se ve igual venga por donde venga
        self.assertTrue(c["libre"])       # y su versión gratuita también

    def test_pastel_y_nombre_corto(self):
        c = self.js("{p:pastel([255,138,46]),c1:corto('claude-opus-5-5'),c2:corto('deepseek-flash'),c3:corto('casa/charla:free'),c4:corto(null)}")
        self.assertTrue(c["p"][0] < 255 and c["p"][2] > 46)              # más apagado, hacia el gris cálido
        self.assertEqual((c["c1"], c["c2"], c["c3"], c["c4"]), ("opus-5-5", "ds-flash", "charla:free", ""))

    def test_proveedor_y_modelo_escritos(self):
        c = self.js("""[partirModelo('openrouter:casa/charla:free'),partirModelo('sin-dos-puntos'),partirModelo('a:'),
          claveModelo({proveedor:'deepseek',modelo:'deepseek-flash'}),claveModelo({proveedor:'gemini',id:'gemini-3-pro'}),claveModelo(null),
          partirEscrito('OpenRouter:casa/charla:free',{}),partirEscrito('opus',{opus:'claude-opus-5-5'}),
          partirEscrito('casa/charla:free',{}),partirEscrito('  ',{})]""")
        self.assertEqual(c[0], {"proveedor": "openrouter", "modelo": "casa/charla:free"})
        self.assertEqual((c[1], c[2]), (None, None))
        self.assertEqual((c[3], c[4], c[5]), ("deepseek:deepseek-flash", "gemini:gemini-3-pro", ""))
        self.assertEqual(c[6], {"proveedor": "openrouter", "modelo": "casa/charla:free"})
        self.assertEqual(c[7], {"modelo": "claude-opus-5-5"})            # un alias: el servidor dice de quién es
        self.assertEqual(c[8], {"modelo": "casa/charla:free"})           # «casa» no es un proveedor: no se parte
        self.assertIsNone(c[9])

    def test_opciones_del_selector(self):
        c = self.js("""{todo:opcionesModelo(M,''),sens:opcionesModelo(M,'',true),herr:opcionesModelo(M,'',false,true),
          otro:opcionesModelo(M,'fireworks:uno-raro'),ya:opcionesModelo(M,'deepseek:deepseek-flash')}""")
        self.assertEqual([g[0] for g in c["todo"]], ["con precio en precios.yaml", "tus favoritos",
                                                     "gratuitos de openrouter (catálogo de hoy)"])
        self.assertEqual(c["todo"][2][1], [{"v": "openrouter:casa/charla:free",
                                            "t": "openrouter · casa/charla:free · gratis · sin herramientas"}])
        # en un proyecto sensible solo se ofrece lo que puede salir: Anthropic
        self.assertEqual([o["v"] for g in c["sens"] for o in g[1]], ["anthropic:claude-sonnet-5-5"])
        # para una tarea que necesita herramientas no se ofrece el que no las admite
        self.assertNotIn("openrouter:casa/charla:free", [o["v"] for g in c["herr"] for o in g[1]])
        self.assertEqual(c["otro"][0], ["elegido ahora", [{"v": "fireworks:uno-raro", "t": "fireworks · uno-raro"}]])
        self.assertEqual(len(c["ya"]), 3)                                # el elegido ya está en la lista: no se repite

    def test_se_dice_quien_eligio_el_modelo(self):
        base = {"modelo": "m1", "esfuerzo": "low", "clase": "mecanica", "sensible": False}
        casos = [dict(base, origen="weave"), dict(base, origen="manual"), dict(base, origen="ajustes"),
                 dict(base, origen="orquestador"), dict(base, origen="weave", sensible=True, aviso="el fijo no vale")]
        c = self.js("%s.map(textoEleccion)" % json.dumps(casos))
        self.assertEqual(c[0], "weave elige m1 · low (clase mecanica)")
        self.assertIn("a mano", c[1])
        self.assertIn("fijo de ajustes", c[2])
        self.assertIn("orquestador: dirige m1 · low", c[3])
        self.assertIn("proyecto sensible", c[4])
        self.assertIn("⚠ el fijo no vale", c[4])

    def test_ritmo(self):
        c = self.js("[pausa(true,false),pausa(false,false),pausa(true,true),pausa(false,true)]", bloque="ritmo")
        self.assertEqual(c[:2], [1200, 4000])                            # a la vista, como siempre
        self.assertTrue(c[2] >= 5000 and c[3] >= 20000)                  # oculta, mucho menos

    def test_modo_ahorro(self):
        c = self.js("""{ritmo:[pausa(true,false,true),pausa(false,false,true),pausa(true,true,true),pausa(false,true,true)],
          modesto:[equipoModesto({hardwareConcurrency:2,deviceMemory:8}),equipoModesto({hardwareConcurrency:8,deviceMemory:4}),
                   equipoModesto({hardwareConcurrency:8,deviceMemory:8}),equipoModesto({}),equipoModesto(null)],
          modo:[enAhorro('ahorro',false,false),enAhorro('completo',true,true),enAhorro('auto',false,false),
                enAhorro('auto',true,false),enAhorro('auto',false,true),enAhorro(undefined,true,false)],
          lento:[vaLento(60*50,60),vaLento(60*130,60),vaLento(10*500,10)]}""", bloque="ritmo")
        self.assertEqual(c["ritmo"][:2], [2500, 10000])                  # a la vista, la mitad de consultas o menos
        self.assertEqual(c["ritmo"][2:], [6000, 30000])                  # oculta, lo mismo que sin ahorro
        self.assertEqual(c["modesto"], [True, True, False, False, False])  # si el navegador no dice nada, no se supone
        self.assertEqual(c["modo"], [True, False, False, True, True, True])  # «completo» manda aunque el equipo sea modesto
        self.assertEqual(c["lento"], [False, True, False])               # hacen falta 60 fotogramas para decidir

    def test_en_ahorro_ningun_bucle_pide_fotogramas_sin_parar(self):
        t = _texto()
        # los cuatro fondos pasan por `fotograma`, que en ahorro usa un temporizador lento
        for bucle in ("wave", "dibujarCode", "dibujarCine", "dibujarWeave"):
            with self.subTest(bucle=bucle):
                self.assertIn(f"fotograma({bucle})", t)
        self.assertIn("if(limpia()){olas=false;return}", t)            # en «clean» el bucle de las olas se para
        self.assertNotRegex(t, r"setInterval\([^)]*,\s*(60|150)\)")    # nada de temporizadores fijos de 60 o 150 ms
        self.assertIn("html[data-ahorro] .scan{display:none}", t)
        self.assertIn("localStorage.getItem('weave-ahorro')==='1'", t)   # se aplica antes de pintar, como la interfaz

    def test_el_estado_trabajando_no_depende_del_proveedor(self):
        t = _texto()
        est = re.search(r"function estV\(t\)\{.*\}", t).group(0)
        js = "const abierta=e=>e==='preparando'||e==='trabajando';\n" + est + \
             "\nconsole.log(JSON.stringify([estV(null),estV({estado:'trabajando',proveedor:'gemini'}),estV({estado:'lista'}),estV({estado:'error'}),estV({estado:'fusionada'})]))"
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "e.js"
            ruta.write_text(js, encoding="utf-8")
            r = subprocess.run([NODE, str(ruta)], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), ["idle", "modelo", "ok", "decision", "idle"])


if __name__ == "__main__":
    unittest.main()
