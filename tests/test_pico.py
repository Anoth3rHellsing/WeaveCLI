"""Alerta de hora pico: DeepSeek en su franja de tarifa doble → Claude por defecto o un gratuito de OpenRouter."""

import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from weave import catalogo, chat, cola, ejecutor, enrutado, pico, precios, servidor
from tests import test_servidor

FALSO = [sys.executable, str(Path(__file__).parent / "hermes_falso.py")]
HTML = Path(servidor.__file__).parent / "vista" / "panel.html"
PICO = datetime(2026, 12, 21, 2, 30, tzinfo=timezone.utc)     # lunes, dentro de 01:00–04:00 UTC
VALLE = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
DOMINGO = datetime(2026, 12, 20, 2, 30, tzinfo=timezone.utc)  # la franja es de lunes a viernes
GRATIS = [{"id": "casa/con-herramientas:free", "nombre": "Con herramientas", "contexto": 128000, "herramientas": True},
          {"id": "casa/sin-herramientas:free", "nombre": "Sin herramientas", "contexto": 8000, "herramientas": False},
          {"id": "casa/no-se-sabe:free", "nombre": "No se sabe", "contexto": 1000000, "herramientas": None}]


class TestAlerta(unittest.TestCase):
    def setUp(self):
        parche = mock.patch.object(catalogo, "gratuitos", lambda ruta_db=None: [dict(m, proveedor="openrouter") for m in GRATIS])
        parche.start()
        self.addCleanup(parche.stop)

    def test_solo_avisa_de_deepseek_y_solo_en_su_franja(self):
        self.assertIsNone(pico.alerta("deepseek", "mecanica", ahora=VALLE))
        self.assertIsNone(pico.alerta("deepseek", "mecanica", ahora=DOMINGO))
        self.assertIsNone(pico.alerta("anthropic", "mecanica", ahora=PICO))
        self.assertIsNone(pico.alerta("openrouter", "mecanica", ahora=PICO))
        a = pico.alerta("deepseek", "mecanica", ahora=PICO)
        self.assertEqual((a["proveedor"], a["hasta_utc"], a["minutos"]), ("deepseek", "2026-12-21T04:00+00:00", 90))
        self.assertIn("tarifa doble hasta las 04:00 UTC (faltan 90 min)", a["texto"])
        self.assertIn("Mejor no usarlo ahora", a["texto"])

    def test_claude_por_defecto_el_de_la_tabla_para_esa_clase(self):
        tabla, datos = enrutado.leer(), precios.leer()
        for clase in tabla["reglas"]:
            with self.subTest(clase=clase):
                a = pico.alerta("deepseek", clase, ahora=PICO)
                self.assertEqual((a["claude"]["proveedor"], a["claude"]["modelo"], a["claude"]["esfuerzo"]),
                                 enrutado.elegir(tabla, datos, clase, 0, True))
                self.assertEqual(a["claude"]["proveedor"], "anthropic")
        # una clase desconocida (o ninguna) cae en la principal; el chat, en su modelo de Anthropic
        self.assertEqual(pico.alerta("deepseek", "rara", ahora=PICO)["claude"], pico.alerta("deepseek", "principal", ahora=PICO)["claude"])
        c = pico.alerta("deepseek", chat=True, ahora=PICO)["claude"]
        self.assertEqual((c["proveedor"], c["modelo"], c["esfuerzo"]), ("anthropic", chat.MODELO_SENSIBLE, chat.ESFUERZO_SENSIBLE))

    def test_gratuitos_de_openrouter_del_catalogo(self):
        a = pico.alerta("deepseek", "mecanica", ahora=PICO)
        # para una tarea con herramientas no vale el que el catálogo marca sin ellas
        self.assertEqual([(g["proveedor"], g["modelo"]) for g in a["gratis"]],
                         [("openrouter", "casa/con-herramientas:free"), ("openrouter", "casa/no-se-sabe:free")])
        self.assertEqual(len(pico.alerta("deepseek", chat=True, ahora=PICO)["gratis"]), 3)      # para charlar valen todos
        s = pico.alerta("deepseek", "mecanica", sensible=True, ahora=PICO)                      # lo sensible no sale a OpenRouter
        self.assertEqual((s["gratis"], s["sensible"], s["claude"]["proveedor"]), ([], True, "anthropic"))
        with mock.patch.object(catalogo, "gratuitos", lambda ruta_db=None: []):                 # sin catálogo no se inventa ninguno
            self.assertEqual(pico.alerta("deepseek", "mecanica", ahora=PICO)["gratis"], [])
        with mock.patch.object(catalogo, "gratuitos", lambda ruta_db=None: [dict(GRATIS[0], id=f"c/m{i}:free") for i in range(30)]):
            self.assertEqual(len(pico.alerta("deepseek", "mecanica", ahora=PICO)["gratis"]), pico.MAX_GRATIS)

    def test_estado(self):
        self.assertEqual(pico.estado(ahora=VALLE), {"activo": False, "proveedor": "deepseek"})
        e = pico.estado(ahora=PICO)
        self.assertEqual((e["activo"], e["proveedor"], e["claude"]["proveedor"], len(e["gratis"])), (True, "deepseek", "anthropic", 2))


class TestAPI(unittest.TestCase):
    pedir = test_servidor.TestAPI.pedir

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        db = self.dir / "weave.db"

        class M(servidor.Manejador):
            ruta_db = db
            ejecutor = ejecutor.Ejecutor(db, hermes=FALSO)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), M)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{srv.server_address[1]}"
        st, self.p = self.pedir("POST", "/api/proyectos", {"ruta": str(self.dir / "app"), "crear": True})
        self.assertEqual(st, 200, self.p)

    def en(self, cuando):
        """El reloj de la hora pico, fijado: `cola.fin_del_pico` es quien lo mira."""
        real = cola.fin_del_pico
        return mock.patch.object(cola, "fin_del_pico", lambda ahora=None, datos=None: real(ahora or cuando, datos))

    def test_enrutar_trae_la_alerta(self):
        mecanica = {"proyecto_id": self.p["id"], "texto": "renombra la función suma a sumar"}
        with self.en(PICO), mock.patch.object(pico, "datetime") as reloj:
            reloj.now.return_value = PICO
            st, e = self.pedir("POST", "/api/enrutar", mecanica)
            self.assertEqual((st, e["proveedor"], e["clase"]), (200, "deepseek", "mecanica"))
            a = e["alerta_pico"]
            self.assertEqual((a["proveedor"], a["claude"]["proveedor"], a["claude"]["modelo"]), ("deepseek", "anthropic", "claude-sonnet-5-5"))
            self.assertIn("hora pico", e["hora_pico"])
            # con Claude elegido a mano ya no hay nada que avisar
            st, e = self.pedir("POST", "/api/enrutar", dict(mecanica, manual=a["claude"]))
            self.assertEqual((e["proveedor"], e["alerta_pico"]), ("anthropic", None))
            # un chat nuevo va por defecto al barato, que es de DeepSeek: también avisa, con el Claude del chat
            st, c = self.pedir("POST", "/api/enrutar", {"tipo": "chat"})
            self.assertEqual((st, c["proveedor"], c["alerta_pico"]["claude"]["modelo"]), (200, "deepseek", chat.MODELO_SENSIBLE))
            st, c = self.pedir("POST", "/api/enrutar", {"tipo": "chat", "manual": {"modelo": "claude-haiku-5-5"}})
            self.assertEqual((c["proveedor"], c["alerta_pico"]), ("anthropic", None))
            st, d = self.pedir("GET", "/api/pico")
            self.assertEqual((st, d["activo"], d["proveedor"]), (200, True, "deepseek"))
            # con el orquestador, el director es de Claude pero el equipo reparte pasos a DeepSeek: también se avisa
            st, o = self.pedir("POST", "/api/enrutar", dict(mecanica, orquestar=True))
            self.assertEqual((o["proveedor"], o["orquestar"], o["alerta_pico"]["proveedor"], o["alerta_pico"]["miembros"]),
                             ("anthropic", True, "deepseek", ["mecanica"]))
        with self.en(VALLE), mock.patch.object(pico, "datetime") as reloj:
            reloj.now.return_value = VALLE
            st, e = self.pedir("POST", "/api/enrutar", mecanica)
            self.assertEqual((e["proveedor"], e["alerta_pico"], e["hora_pico"]), ("deepseek", None, None))
            st, d = self.pedir("GET", "/api/pico")
            self.assertEqual(d, {"activo": False, "proveedor": "deepseek"})


class TestCliente(unittest.TestCase):
    def test_el_cliente_pregunta_antes_de_lanzar(self):
        t = HTML.read_text(encoding="utf-8")
        for trozo in ("if(e.alerta_pico){", "const d=await decidirPico(e.alerta_pico,false);", "if(ec.alerta_pico){",
                      "renderChip();revisarPicoElegido();", "api('GET','/api/pico')", "$('ot').innerHTML=avisoPico(S.pico)+h;",
                      "const cab=avisoPico(pk)+", "HORA PICO :: DEEPSEEK COBRA EL DOBLE", ".alerta{border:1px solid"):
            with self.subTest(trozo=trozo):
                self.assertIn(trozo, t)

    @unittest.skipUnless(shutil.which("node"), "sin node")
    def test_el_aviso_y_sus_decisiones(self):
        t = HTML.read_text(encoding="utf-8")
        bloque = t[t.index("/*pico:ini*/"):t.index("/*pico:fin*/")]
        a = {"texto": "DeepSeek está en hora pico: cobra tarifa doble hasta las 04:00 UTC (faltan 90 min). Mejor no usarlo ahora.",
             "claude": {"proveedor": "anthropic", "modelo": "claude-sonnet-5-5", "esfuerzo": "medium"}, "sensible": False,
             "gratis": [{"proveedor": "openrouter", "modelo": "casa/<m>:free", "nombre": "Casa M", "contexto": 128000, "herramientas": True},
                        {"proveedor": "openrouter", "modelo": "casa/n:free", "nombre": "Casa N", "contexto": 1000000, "herramientas": None}]}
        codigo = ("const esc=x=>String(x).replace(/</g,'&lt;');\nconst nombresSensibles=()=>'anthropic (claude) o beta';\n" + bloque + "\nconst a=" + json.dumps(a) + ";console.log(JSON.stringify(["
                  "cuerpoPico(a,false),cuerpoPico({...a,gratis:[],sensible:true},true),cuerpoPico({...a,gratis:[]},false),"
                  "cuerpoPico({...a,miembros:['mecanica']},false),"
                  "botonesPico(a,false),botonesPico({...a,gratis:[]},true),"
                  "decisionPico('enter',a,'casa/n:free'),decisionPico('o',a,'casa/n:free'),decisionPico('o',a,null),"
                  "decisionPico('q',a,null),decisionPico('d',a,null),decisionPico('esc',a,null),"
                  "avisoPico({...a,activo:true}),avisoPico({activo:false}),avisoPico(null),ctxCorto(128000),ctxCorto(1000000),ctxCorto(null)]))")
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "c.js").write_text(codigo, encoding="utf-8")
            r = subprocess.run([shutil.which("node"), str(Path(tmp) / "c.js")], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        (cuerpo, sensible, sin_cat, orquestada, botones, botones_chat, claude, gratis, gratis_sin, cola_, seguir, cancelar,
         aviso, sin_aviso, nulo, k, m, nada) = json.loads(r.stdout)
        self.assertIn('class="alerta"', cuerpo)
        self.assertIn("tarifa doble hasta las 04:00 UTC", cuerpo)
        self.assertIn("<b>claude</b> (por defecto): claude-sonnet-5-5 · medium", cuerpo)
        self.assertIn('<option value="casa/&lt;m>:free">Casa M · 128k de contexto</option>', cuerpo)
        self.assertIn("Casa N · 1M de contexto · herramientas sin confirmar", cuerpo)
        self.assertIn("dejarla en la cola", cuerpo)
        self.assertNotIn("orquestador", cuerpo)
        self.assertIn("miembros del equipo: mecanica", orquestada)
        self.assertIn("solo puede usar anthropic (claude) o beta, no openrouter", sensible)
        self.assertNotIn("dejarla en la cola", sensible)                      # un chat no se encola
        self.assertIn("no hay gratuitos de openrouter en el catálogo", sin_cat)
        self.assertEqual([b[0] for b in botones], ["enter", "o", "q", "d", "esc"])    # claude primero: es el de por defecto
        self.assertEqual([b[0] for b in botones_chat], ["enter", "d", "esc"])
        self.assertEqual(claude, {"manual": {"proveedor": "anthropic", "modelo": "claude-sonnet-5-5", "esfuerzo": "medium"}})
        self.assertEqual(gratis, {"manual": {"proveedor": "openrouter", "modelo": "casa/n:free"}})
        self.assertEqual((gratis_sin, cola_, seguir, cancelar), (None, {"en_cola": True}, {"seguir": True}, None))
        self.assertIn("en su lugar: claude o un gratuito de openrouter (2 en el catálogo de hoy)", aviso)
        self.assertEqual((sin_aviso, nulo, k, m, nada), ("", "", "128k de contexto", "1M de contexto", ""))


if __name__ == "__main__":
    unittest.main()
