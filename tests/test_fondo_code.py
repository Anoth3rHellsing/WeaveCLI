"""Fondo propio de la sección CODE: funciones puras con node y conexión con el HTML."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HTML = Path(__file__).resolve().parent.parent / "weave" / "vista" / "panel.html"
NODE = shutil.which("node")


def _texto():
    return HTML.read_text(encoding="utf-8")


def _puro():
    t = _texto()
    return t[t.index("/*codefondo:ini*/"):t.index("/*codefondo:fin*/")]


def _dibujo():
    t = _texto()
    return t[t.index("const CF={"):t.index("function guardarModo")]


def _node(js):
    with tempfile.TemporaryDirectory() as d:
        ruta = Path(d) / "t.js"
        ruta.write_text(js, encoding="utf-8")
        return subprocess.run([NODE, str(ruta)], capture_output=True, text=True, timeout=60)


class TestConexion(unittest.TestCase):
    def test_lienzo_y_enganche_en_show(self):
        t = _texto()
        self.assertIn('<canvas id="ccv"', t)
        self.assertIn("#ccv.on{display:block}", t)
        self.assertIn("codeFondo(S.vista==='sesion'&&!wv&&modo()==='code')", t)

    def test_el_lienzo_va_antes_que_las_vistas(self):
        t = _texto()
        self.assertLess(t.index('<canvas id="ccv"'), t.index('<section class="v" id="home">'))

    def test_no_toca_el_fondo_de_upgrades(self):
        t = _texto()
        self.assertIn('<canvas id="wbcv"', t)
        self.assertIn("function dibujarWeave(", t)


@unittest.skipUnless(NODE, "hace falta node")
class TestFunciones(unittest.TestCase):
    def _corre(self, cuerpo):
        r = _node(_puro() + "\n" + cuerpo)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_arbol_tiene_los_segmentos_esperados_y_es_determinista(self):
        o = self._corre("""
const a=cfArbol(11,6),b=cfArbol(11,6),c=cfArbol(18,6);
console.log(JSON.stringify({n:a.length,igual:JSON.stringify(a)===JSON.stringify(b),distinto:JSON.stringify(a)!==JSON.stringify(c),
 maxd:Math.max(...a.map(s=>s.d)),arriba:a.every(s=>s.y1>s.y0),finito:a.every(s=>[s.x0,s.y0,s.x1,s.y1].every(Number.isFinite))}));""")
        self.assertEqual(o["n"], 2 ** 7 - 1)
        self.assertTrue(o["igual"])
        self.assertTrue(o["distinto"])
        self.assertEqual(o["maxd"], 6)
        self.assertTrue(o["arriba"])
        self.assertTrue(o["finito"])

    def test_filotaxis_cubre_el_disco_con_angulo_aureo(self):
        o = self._corre("""
const n=260,p=Array.from({length:n},(_,i)=>cfFilotaxis(i,n));
const dif=((p[2].a-p[1].a)%(2*Math.PI)+2*Math.PI)%(2*Math.PI);
console.log(JSON.stringify({rmax:Math.max(...p.map(q=>q.r)),rmin:Math.min(...p.map(q=>q.r)),
 dentro:p.every(q=>Math.hypot(q.x,q.y)<=1.0001),dif,aureo:CF_AUREO%(2*Math.PI)}));""")
        self.assertLessEqual(o["rmax"], 1)
        self.assertGreater(o["rmin"], 0)
        self.assertTrue(o["dentro"])
        self.assertAlmostEqual(o["dif"], o["aureo"], places=6)

    def test_campo_de_flujo_es_finito_y_cambia_con_el_tiempo(self):
        o = self._corre("""
let ok=true,max=0;for(let i=0;i<200;i++){const a=cfAngulo(cfSem(i),cfSem(i+9),i*.7);if(!Number.isFinite(a))ok=false}
console.log(JSON.stringify({ok,cambia:cfAngulo(.3,.4,0)!==cfAngulo(.3,.4,10),igual:cfAngulo(.3,.4,2)===cfAngulo(.3,.4,2)}));""")
        self.assertTrue(o["ok"])
        self.assertTrue(o["cambia"])
        self.assertTrue(o["igual"])

    def test_crecimiento_por_profundidad(self):
        o = self._corre("""
console.log(JSON.stringify({ini:cfCrece(0,0,6),fin:cfCrece(1,6,6),mitad0:cfCrece(.5,0,6),mitad6:cfCrece(.5,6,6)}));""")
        self.assertEqual(o["ini"], 0)
        self.assertEqual(o["fin"], 1)
        self.assertEqual(o["mitad0"], 1)   # la raíz sale antes que las hojas
        self.assertEqual(o["mitad6"], 0)


    def test_con_viento_cada_rama_sigue_pegada_a_su_madre(self):
        o = self._corre("""
const a=cfArbol(11,6),por=new Map(a.map(s=>[s.id,s]));let peor=0,pie=0,mueve=0;
for(const t of [0,1.3,7,22.5,90])for(const f of [0,.31,.62])for(const s of a){
 const u=cfTramo(s,1,t,f);
 if(s.id===1)pie=Math.max(pie,Math.hypot(u[0],u[1]));
 else{const m=cfTramo(por.get(Math.floor(s.id/2)),1,t,f);peor=Math.max(peor,Math.hypot(u[0]-m[2],u[1]-m[3]))}
 mueve=Math.max(mueve,Math.abs(u[2]-s.x1));
}
const s=a[5],m=cfTramo(s,.5,3,0);
console.log(JSON.stringify({peor,pie,mueve,medio:Math.abs(m[3]-(s.y0+s.y1)/2)}));""")
        self.assertLess(o["peor"], 1e-9)     # ninguna rama se despega de donde nace
        self.assertEqual(o["pie"], 0)        # el pie del árbol no se mueve
        self.assertGreater(o["mueve"], .01)  # y aun así hay viento
        self.assertLess(o["medio"], 1e-9)


@unittest.skipUnless(NODE, "hace falta node")
class TestDibujo(unittest.TestCase):
    def test_el_fondo_dibuja_varios_cuadros_sin_error_y_se_apaga(self):
        js = r"""
const calls={};const ctxProxy=new Proxy({},{get:(o,k)=>{
  if(k==='createLinearGradient')return()=>({addColorStop(){}});
  return o[k]!==undefined?o[k]:(...a)=>{calls[k]=(calls[k]||0)+1};},set:(o,k,v)=>{o[k]=v;return true}});
const cvEl={width:0,height:0,clientWidth:900,clientHeight:600,classList:{toggle(){}},getContext:()=>ctxProxy};
const $=()=>cvEl;
const RM=false,FUENTE='monospace';let LIMPIA=false;const limpia=()=>LIMPIA;
const document={hidden:false};const devicePixelRatio=1;
const en={s:1.05,a:1,c:.16},cur=[255,138,46];
const mezclaC=(a,b,k)=>a.map((v,i)=>Math.round(v+(b[i]-v)*k));
let cola=[];const requestAnimationFrame=f=>{cola.push(f);return cola.length};const cancelAnimationFrame=()=>{cola=[]};
let AHORRO=false;const ahorro=()=>AHORRO;const fotograma=f=>requestAnimationFrame(f);const sinFotograma=(f,r)=>cancelAnimationFrame(r);
""" + _puro() + "\n" + _dibujo() + r"""
codeFondo(true);
let now=1000;for(let i=0;i<40;i++){const f=cola.shift();now+=50;f(now)}
const antes=CF.t;
codeFondo(false);
const apagado=CF.activo;
LIMPIA=true;codeFondo(true);const enLimpia=CF.activo;LIMPIA=false;   // en la interfaz «clean» el fondo no arranca
// en modo ahorro: un fotograma al encenderse y ninguno más en los 2 s siguientes
AHORRO=true;codeFondo(true);let cuadros=0,vistos=calls.fillRect||0;
for(let i=0;i<40;i++){const f=cola.shift();now+=50;f(now);if((calls.fillRect||0)>vistos){cuadros++;vistos=calls.fillRect}}
codeFondo(false);AHORRO=false;
console.log(JSON.stringify({activo:apagado,enLimpia,cuadros,avanza:antes>0,parts:CF.parts.length,arboles:CF.arboles.length,texto:calls.fillText>1000,trazos:calls.stroke>50,
 nan:CF.parts.some(p=>!Number.isFinite(p.x)||!Number.isFinite(p.y))}));
"""
        r = _node(js)
        self.assertEqual(r.returncode, 0, r.stderr)
        o = json.loads(r.stdout)
        self.assertFalse(o["activo"])
        self.assertEqual(o["cuadros"], 1)    # en ahorro, una imagen quieta
        self.assertFalse(o["enLimpia"])
        self.assertTrue(o["avanza"])
        self.assertGreaterEqual(o["parts"], 60)
        self.assertEqual(o["arboles"], 3)
        self.assertTrue(o["texto"])
        self.assertTrue(o["trazos"])
        self.assertFalse(o["nan"])


if __name__ == "__main__":
    unittest.main()
