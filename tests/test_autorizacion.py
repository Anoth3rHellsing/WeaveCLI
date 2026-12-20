"""Autorización manual: el dueño de un proyecto sensible deja que salga a otro proveedor."""

import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from weave import autorizacion, barrera, catalogo, chat, ejecutor, enrutado, entrevista, pico, precios, proveedores
from weave import proyecto, registro, servidor, tareas
from tests import test_servidor

FALSO = [sys.executable, str(Path(__file__).parent / "hermes_falso.py")]
HTML = Path(servidor.__file__).parent / "vista" / "panel.html"
S = proveedores.Sensible


class TestMarca(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.con = tareas.conectar(self.dir / "weave.db")
        self.addCleanup(self.con.close)
        self.app = self.dir / "app"
        self.app.mkdir()

    def marcar(self):
        (self.app / proyecto.MARCA_SENSIBLE).write_text("x", encoding="utf-8")

    def test_sin_marca_no_hay_nada_que_autorizar(self):
        self.assertIs(autorizacion.marca(self.con, self.app), False)
        self.assertIs(autorizacion.marca(self.con, None), False)
        with self.assertRaisesRegex(ValueError, "no está marcado como sensible"):
            autorizacion.autorizar(self.con, self.app, "deepseek")

    def test_la_marca_sola_sigue_siendo_solo_los_permitidos(self):
        self.marcar()
        m = autorizacion.marca(self.con, self.app)
        self.assertTrue(m)
        self.assertEqual(m.autorizados, frozenset())
        for p in ("anthropic", "gemini"):   # Gemini (API con clave), por decisión del usuario del 20-12-2026
            self.assertTrue(proveedores.permitido(p, m), p)
        for p in ("deepseek", "openrouter", "vertex", "google-ai-ultra"):
            self.assertFalse(proveedores.permitido(p, m), p)
        with self.assertRaisesRegex(ValueError, "autorízalo a mano en \\[p\\] proyectos"):
            proveedores.exigir("deepseek", m)

    def test_autorizar_y_revocar_un_proveedor(self):
        self.marcar()
        with self.assertRaisesRegex(ValueError, "No conozco el proveedor"):
            autorizacion.autorizar(self.con, self.app, "inventado")
        with self.assertRaisesRegex(ValueError, "ya vale para un proyecto sensible"):
            autorizacion.autorizar(self.con, self.app, "anthropic")
        self.assertTrue(autorizacion.autorizar(self.con, self.app, "deepseek"))
        self.assertFalse(autorizacion.autorizar(self.con, self.app, "deepseek"))   # ya lo estaba: no duplica
        m = autorizacion.marca(self.con, self.app)
        self.assertEqual(m.autorizados, {"deepseek"})
        self.assertTrue(proveedores.permitido("deepseek", m))
        self.assertFalse(proveedores.permitido("openrouter", m))                   # solo lo que se autorizó
        with self.assertRaisesRegex(ValueError, "y lo que autorizaste \\(deepseek\\), no OpenRouter"):
            proveedores.exigir("openrouter", m)
        self.assertEqual(autorizacion.vigentes(self.con, self.app), ["deepseek"])
        self.assertEqual(autorizacion.revocar(self.con, self.app, "deepseek"), 1)
        self.assertEqual(autorizacion.marca(self.con, self.app).autorizados, frozenset())
        # nada se borra: la fila queda cerrada
        f = self.con.execute("SELECT proveedor, hasta_utc FROM autorizaciones").fetchall()
        self.assertEqual(len(f), 1)
        self.assertIsNotNone(f[0]["hasta_utc"])

    def test_vale_para_el_proyecto_autorizado_y_no_para_otro(self):
        self.marcar()
        otro = self.dir / "otro"
        otro.mkdir()
        (otro / proyecto.MARCA_SENSIBLE).write_text("x", encoding="utf-8")
        autorizacion.autorizar(self.con, self.app, "deepseek")
        self.assertEqual(autorizacion.marca(self.con, otro).autorizados, frozenset())
        # la autorización no vive en la carpeta del proyecto: ahí no hay nada que un agente pueda tocar
        self.assertEqual(sorted(x.name for x in self.app.iterdir()), [proyecto.MARCA_SENSIBLE])

    def test_el_enrutado_usa_el_modelo_de_siempre_solo_si_su_proveedor_esta_autorizado(self):
        tabla, datos = enrutado.leer(), precios.leer()
        normal = enrutado.elegir(tabla, datos, "mecanica", 0, False)
        self.assertEqual(normal[0], "deepseek")
        self.assertEqual(enrutado.elegir(tabla, datos, "mecanica", 0, True)[0], "anthropic")
        self.assertEqual(enrutado.elegir(tabla, datos, "mecanica", 0, S())[0], "anthropic")
        self.assertEqual(enrutado.elegir(tabla, datos, "mecanica", 0, S(["openrouter"]))[0], "anthropic")
        self.assertEqual(enrutado.elegir(tabla, datos, "mecanica", 0, S(["deepseek"])), normal)
        for clase in tabla["reglas"]:   # autorizar DeepSeek no cambia las clases que ya iban a Claude
            if enrutado.elegir(tabla, datos, clase, 0, False)[0] == "anthropic":
                self.assertEqual(enrutado.elegir(tabla, datos, clase, 0, S(["deepseek"])),
                                 enrutado.elegir(tabla, datos, clase, 0, True), clase)

    def test_chat_entrevista_escalera_y_gratuitos(self):
        self.assertEqual(chat.eleccion(True)["modelo"], chat.MODELO_SENSIBLE)
        self.assertEqual(chat.eleccion(S())["modelo"], chat.MODELO_SENSIBLE)
        self.assertEqual(chat.eleccion(S(["deepseek"]))["modelo"], chat.MODELO)
        self.assertEqual(entrevista.modelo_para(True)[1], entrevista.BARATO_SENSIBLE[0])
        self.assertEqual(entrevista.modelo_para(S(["deepseek"]))[1], entrevista.BARATO[0])
        datos = precios.leer()
        de_deepseek = [m for m in enrutado.ESCALERA if enrutado._proveedor(datos, m) == "deepseek"]
        self.assertTrue(de_deepseek)
        primero_claude = next(m for m in enrutado.ESCALERA if enrutado._proveedor(datos, m) == "anthropic")
        # sin autorización la escalera de un proyecto sensible solo tiene peldaños de Claude
        self.assertEqual(enrutado.escalar("modelo-de-fuera", "low", True)[0], primero_claude)
        self.assertEqual(enrutado.escalar("modelo-de-fuera", "low", S(["deepseek"]))[0], enrutado.ESCALERA[0])
        with self.assertRaisesRegex(ValueError, "sensible"):
            enrutado.escalar(primero_claude, "low", True, destino=de_deepseek[0])
        self.assertEqual(enrutado.escalar(primero_claude, "low", S(["deepseek"]), destino=de_deepseek[0])[0], de_deepseek[0])
        self.assertEqual(enrutado.escalada_por_tests("modelo-de-fuera", "high", enrutado.EJE_MODELO, True), None)
        gratis = [{"id": "casa/m:free", "nombre": "M", "contexto": 1000, "herramientas": True, "proveedor": "openrouter"}]
        with mock.patch.object(catalogo, "gratuitos", lambda ruta_db=None: gratis):
            self.assertEqual(pico._gratis(False, True, None), [])
            self.assertEqual(pico._gratis(False, S(["deepseek"]), None), [])
            self.assertEqual([g["modelo"] for g in pico._gratis(False, S(["openrouter"]), None)], ["casa/m:free"])

    def test_lo_autorizado_no_cuenta_como_fuga_y_lo_demas_si(self):
        self.marcar()

        def llamada(ts, proveedor="deepseek"):
            self.con.execute("INSERT INTO runs (ts_utc, proyecto, clase_tarea, proveedor, modelo, sensible) VALUES (?, 'app', 'mecanica', ?, 'm', 1)",
                             (ts, proveedor))
            self.con.commit()

        def fugas():
            return [(f["proveedor"], f["llamadas"]) for f in registro.fugas_sensibles(self.con, "2026-01-01")]

        llamada("2026-12-20T10:00:00.000+00:00")                                   # antes de autorizar: fuga
        autorizacion.autorizar(self.con, self.app, "deepseek", ahora="2026-12-20T11:00:00.000+00:00")
        llamada("2026-12-20T12:00:00.000+00:00")                                   # autorizada
        llamada("2026-12-20T12:30:00.000+00:00", "openrouter")                     # otro proveedor: fuga
        self.assertEqual(sorted(fugas()), [("deepseek", 1), ("openrouter", 1)])
        d = autorizacion.detalle(self.con, self.app)
        self.assertEqual([(x["proveedor"], x["nombre"], x["desde_utc"], x["llamadas"]) for x in d],
                         [("deepseek", "DeepSeek", "2026-12-20T11:00:00.000+00:00", 1)])
        autorizacion.revocar(self.con, self.app, ahora="2026-12-20T13:00:00.000+00:00")
        llamada("2026-12-20T14:00:00.000+00:00")                                   # revocada: vuelve a ser fuga
        self.assertEqual(sorted(fugas()), [("deepseek", 2), ("openrouter", 1)])
        self.assertEqual(autorizacion.detalle(self.con, self.app), [])


class TestAPI(unittest.TestCase):
    pedir = test_servidor.TestAPI.pedir
    esperar = test_servidor.TestAPI.esperar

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
        self.mecanica = {"proyecto_id": self.p["id"], "texto": "renombra la función suma a sumar"}
        self.de_deepseek = enrutado.elegir(enrutado.leer(), precios.leer(), "mecanica", 0, False)[1]

    def autorizar(self, proveedor, **mas):
        return self.pedir("POST", f"/api/proyectos/{self.p['id']}/autorizar", dict({"proveedor": proveedor, "confirmo": True}, **mas))

    def test_solo_se_autoriza_un_proyecto_sensible_y_con_confirmacion(self):
        st, r = self.autorizar("deepseek")
        self.assertEqual(st, 400)
        self.assertIn("no está marcado como sensible", r["error"])
        self.pedir("POST", f"/api/proyectos/{self.p['id']}/sensible", {"sensible": True})
        for cuerpo in ({"proveedor": "deepseek"}, {"proveedor": "deepseek", "confirmo": "sí"}, {"proveedor": "deepseek", "confirmo": 1}):
            st, r = self.pedir("POST", f"/api/proyectos/{self.p['id']}/autorizar", cuerpo)
            self.assertEqual(st, 400, cuerpo)
            self.assertIn("Falta tu confirmación", r["error"])
        st, r = self.pedir("POST", f"/api/proyectos/{self.p['id']}/autorizar", {"proveedor": "deepseek", "confirmo": True}, {"X-Weave": "0"})
        self.assertEqual(st, 403)                                                   # como todo POST: no desde otra web
        st, ps = self.pedir("GET", "/api/proyectos")
        self.assertEqual(ps[0]["autorizados"], [])

    def test_autorizar_abre_ese_proveedor_y_revocar_lo_cierra(self):
        self.pedir("POST", f"/api/proyectos/{self.p['id']}/sensible", {"sensible": True})
        st, e = self.pedir("POST", "/api/enrutar", self.mecanica)
        self.assertEqual((e["proveedor"], e["sensible"]), ("anthropic", True))
        st, e = self.pedir("POST", "/api/enrutar", dict(self.mecanica, manual={"modelo": self.de_deepseek}))
        self.assertEqual(st, 400)
        self.assertIn("autorízalo a mano", e["error"])
        st, p = self.autorizar("deepseek")
        self.assertEqual((st, [a["proveedor"] for a in p["autorizados"]], p["sensible"]), (200, ["deepseek"], True))
        st, e = self.pedir("POST", "/api/enrutar", self.mecanica)                    # también cuando Weave elige solo
        self.assertEqual((e["proveedor"], e["modelo"], e["sensible"]), ("deepseek", self.de_deepseek, True))
        st, e = self.pedir("POST", "/api/enrutar", dict(self.mecanica, manual={"proveedor": "openrouter", "modelo": "casa/m:free"}))
        self.assertEqual(st, 400)                                                    # lo demás sigue cerrado
        st, c = self.pedir("POST", "/api/enrutar", {"tipo": "chat", "proyecto_id": self.p["id"]})
        self.assertEqual((c["proveedor"], c["sensible"]), ("deepseek", True))
        st, ps = self.pedir("GET", "/api/proyectos")
        self.assertEqual([a["proveedor"] for a in ps[0]["autorizados"]], ["deepseek"])
        st, p = self.autorizar("deepseek", autorizar=False)
        self.assertEqual((st, p["autorizados"]), (200, []))
        st, e = self.pedir("POST", "/api/enrutar", self.mecanica)
        self.assertEqual(e["proveedor"], "anthropic")

    def test_una_tarea_autorizada_se_para_si_se_revoca(self):
        self.pedir("POST", f"/api/proyectos/{self.p['id']}/sensible", {"sensible": True})
        st, r = self.pedir("POST", "/api/tareas", {"proyecto_id": self.p["id"], "texto": "escribe notas", "manual": {"modelo": self.de_deepseek}})
        self.assertEqual(st, 400, r)                                                 # sin autorizar no sale
        self.autorizar("deepseek")
        st, r = self.pedir("POST", "/api/tareas", {"proyecto_id": self.p["id"], "texto": "escribe notas", "manual": {"modelo": self.de_deepseek}})
        self.assertEqual(st, 200, r)
        t = self.esperar(r["id"])
        self.assertEqual((t["estado"], t["proveedor"], t["sensible"], t["autorizados"]), ("lista", "deepseek", 1, ["deepseek"]))
        self.autorizar("deepseek", autorizar=False)
        st, m = self.pedir("POST", f"/api/tareas/{r['id']}/mensaje", {"texto": "escribe otra"})
        self.assertEqual(st, 200, m)
        t = self.esperar(r["id"])
        self.assertEqual(t["estado"], "parada")
        self.assertIn("ya no está autorizado", t["error"])
        self.assertEqual(t["autorizados"], [])
        # escalarla a Claude la saca del atasco
        st, e = self.pedir("POST", f"/api/tareas/{r['id']}/escalar", {"destino": "sonnet", "texto": "escribe otra"})
        self.assertEqual(st, 200, e)
        self.assertEqual(self.esperar(r["id"])["proveedor"], "anthropic")

    def test_quitar_o_volver_a_poner_la_marca_revoca_todo(self):
        self.pedir("POST", f"/api/proyectos/{self.p['id']}/sensible", {"sensible": True})
        self.autorizar("deepseek")
        self.autorizar("openrouter")
        st, p = self.pedir("POST", f"/api/proyectos/{self.p['id']}/sensible", {"sensible": False})
        self.assertEqual((p["sensible"], p["autorizados"]), (False, []))
        st, p = self.pedir("POST", f"/api/proyectos/{self.p['id']}/sensible", {"sensible": True})
        self.assertEqual((p["sensible"], p["autorizados"]), (True, []))              # lo de antes no vuelve solo
        st, e = self.pedir("POST", "/api/enrutar", self.mecanica)
        self.assertEqual(e["proveedor"], "anthropic")


class TestBarrera(unittest.TestCase):
    def test_un_agente_no_puede_autorizarse(self):
        for c in ("curl -X POST -H 'X-Weave: 1' http://127.0.0.1:8765/api/proyectos/3/autorizar -d '{\"proveedor\":\"deepseek\",\"confirmo\":true}'",
                  "curl -H 'X-Weave: 1' -d '{\"sensible\":false}' localhost:8765/api/proyectos/3/sensible",
                  "python -c \"import urllib.request as u; u.urlopen(u.Request('http://127.0.0.1:8765/api/proyectos/12/autorizar', b'{}'))\"",
                  "sqlite3 data/weave.db \"INSERT INTO autorizaciones (ruta, proyecto, proveedor, desde_utc) VALUES ('x','x','deepseek','2026')\"",
                  "sqlite3 data/weave.db 'update autorizaciones set hasta_utc = null'"):
            with self.subTest(c=c):
                self.assertIn("solo las cambia el usuario", barrera.motivo_bloqueo(c) or "")
        for c in ("curl http://127.0.0.1:8765/api/proyectos", "cat docs/autorizaciones.md", "python -m unittest tests.test_autorizacion"):
            with self.subTest(c=c):
                self.assertIsNone(barrera.motivo_bloqueo(c))


class TestCliente(unittest.TestCase):
    def test_el_cliente_ofrece_autorizar_y_revocar(self):
        t = HTML.read_text(encoding="utf-8")
        for trozo in ("AUTORIZAR :: PROYECTO SENSIBLE", "{proveedor:prov,autorizar:true,confirmo:true}", "if(!$('au-c').checked){",
                      "{proveedor:b.dataset.prov,autorizar:false}", "${filaAutorizados(p)}", "if(!valeSensible(m.proveedor,sensible))continue;",
                      "const sensible=esWeave()?false:marcaSensible(pr)", "if(r==='p'){await dialogoAutorizar(pr);return dialogoModelo()}",
                      "sensible:tt.sensible?(tt.autorizados||[]):false"):
            with self.subTest(trozo=trozo):
                self.assertIn(trozo, t)

    @unittest.skipUnless(shutil.which("node"), "sin node")
    def test_el_bloque_de_autorizacion(self):
        t = HTML.read_text(encoding="utf-8")
        bloque = t[t.index("/*autorizacion:ini*/"):t.index("/*autorizacion:fin*/")]
        codigo = ("const esc=x=>String(x).replace(/</g,'&lt;');\n"
                  "const PROV={anthropic:{nombre:'Anthropic (Claude)',sensible_ok:true},zai:{nombre:'Alfa'},openrouter:{nombre:'OpenRouter'},"
                  "deepseek:{nombre:'DeepSeek'},gemini:{nombre:'Beta'},kimi:{nombre:'Kimi',sensible_ok:true}};\n"
                  "const sensibleOk=p=>PROV[p]?!!PROV[p].sensible_ok:p==='anthropic';\n" + bloque +
                  "\nconst p={id:7,nombre:'mi <app>',sensible:true,autorizados:[{proveedor:'deepseek',nombre:'DeepSeek',desde_utc:'2026-12-20T11:00:00.000+00:00',llamadas:3}]};"
                  "const limpio={id:8,nombre:'otro',sensible:true,autorizados:[]};"
                  "console.log(JSON.stringify([marcaSensible({sensible:false,autorizados:[]}),marcaSensible(limpio),marcaSensible(p),marcaSensible(null),"
                  "valeSensible('deepseek',false),valeSensible('deepseek',[]),valeSensible('deepseek',true),valeSensible('anthropic',[]),"
                  "valeSensible('deepseek',['deepseek']),valeSensible('openrouter',['deepseek']),"
                  "textoSensible(false),textoSensible([]),textoSensible(['deepseek','openrouter']),"
                  "candidatosAutorizar(limpio),candidatosAutorizar(p),cuerpoAutorizar(p,candidatosAutorizar(p),'zai'),"
                  "filaAutorizados(p),filaAutorizados(limpio),filaAutorizados({id:9,sensible:false})]))")
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "c.js").write_text(codigo, encoding="utf-8")
            r = subprocess.run([shutil.which("node"), str(Path(tmp) / "c.js")], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        (no, vacia, con, nulo, v1, v2, v3, v4, v5, v6, t0, t1, t2, cand, cand_p, cuerpo, fila, fila_limpia, fila_no) = json.loads(r.stdout)
        self.assertEqual((no, vacia, con, nulo), (False, [], ["deepseek"], False))
        self.assertEqual((v1, v2, v3, v4, v5, v6), (True, False, False, True, True, False))
        self.assertEqual(t0, "")
        self.assertEqual(t1, "proyecto sensible: solo anthropic (claude) o kimi.")   # los nombres salen de la lista del servidor
        self.assertEqual(t2, "proyecto sensible: solo anthropic (claude) o kimi y lo que autorizaste a mano (deepseek, openrouter).")
        self.assertEqual(cand, ["deepseek", "openrouter", "zai", "gemini"])          # los dos de siempre primero; el resto, por nombre
        self.assertEqual(cand_p, ["openrouter", "zai", "gemini"])                    # lo ya autorizado no se vuelve a ofrecer
        self.assertIn("«mi &lt;app>», un proyecto sensible, salga de anthropic", cuerpo)
        self.assertIn('<option value="zai" selected>Alfa (zai)</option>', cuerpo)
        self.assertIn('<input type="checkbox" id="au-c">', cuerpo)                   # sin marcar de fábrica
        self.assertIn("también cuando weave elige el modelo solo", cuerpo)
        self.assertIn("no se puede retirar", cuerpo)
        self.assertIn('<b>DeepSeek</b> desde 2026-12-20 · 3 llamada(s) <button data-revocar="7" data-prov="deepseek">[x] revocar</button>', fila)
        self.assertIn('<button data-autorizar="7">', fila)
        self.assertIn("ningún otro proveedor autorizado.", fila_limpia)
        self.assertEqual(fila_no, "")


if __name__ == "__main__":
    unittest.main()
