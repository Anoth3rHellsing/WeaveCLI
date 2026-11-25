"""La ventana propia (weave app), con un pywebview falso: no abre nada en pantalla."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from weave import app


class _Eventos:
    def __init__(self):
        self.closing = _Evento()


class _Evento:
    def __init__(self):
        self.manejadores = []

    def __iadd__(self, f):
        self.manejadores.append(f)
        return self


class _Ventana:
    def __init__(self, **kw):
        self.kw = kw
        self.events = _Eventos()
        self.width, self.height, self.x, self.y = 1000, 700, 50, 60


class WebviewFalso:
    def __init__(self):
        self.ventana = None
        self.inicio = None

    def create_window(self, titulo, url, **kw):
        self.ventana = _Ventana(titulo=titulo, url=url, **kw)
        return self.ventana

    def start(self, **kw):
        self.inicio = kw
        for f in self.ventana.events.closing.manejadores:  # el usuario cierra la ventana
            f()


class TestApp(unittest.TestCase):
    def setUp(self):
        self.casa = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.casa, True)
        parche = mock.patch.object(app, "ya_abierta", return_value=False)
        parche.start()
        self.addCleanup(parche.stop)

    def test_abre_la_ventana_del_cliente(self):
        wv = WebviewFalso()
        with mock.patch.object(app, "panel_vivo", return_value=True):
            self.assertEqual(app.abrir(9999, self.casa, webview=wv), 0)
        kw = wv.ventana.kw
        self.assertEqual(kw["titulo"], "Weave")
        self.assertEqual(kw["url"], "http://127.0.0.1:9999/")
        self.assertEqual(kw["background_color"], app.FONDO)
        self.assertTrue(kw["text_select"])
        self.assertFalse(wv.inicio["private_mode"])  # localStorage dura entre aperturas
        self.assertEqual(wv.inicio["storage_path"], str(self.casa / "webview"))
        self.assertTrue(wv.inicio["icon"].endswith("weave.ico"))

    def test_recuerda_tamano_y_posicion(self):
        wv = WebviewFalso()
        with mock.patch.object(app, "panel_vivo", return_value=True), \
                mock.patch.object(app, "_punto_visible", return_value=True):
            app.abrir(9999, self.casa, webview=wv)  # al cerrar guarda 1000x700 en (50, 60)
            self.assertEqual(json.loads((self.casa / "ventana.json").read_text()),
                             {"width": 1000, "height": 700, "x": 50, "y": 60})
            wv2 = WebviewFalso()
            app.abrir(9999, self.casa, webview=wv2)
        self.assertEqual((wv2.ventana.kw["width"], wv2.ventana.kw["x"]), (1000, 50))

    def test_arranca_el_cliente_si_no_esta(self):
        wv = WebviewFalso()
        with mock.patch.object(app, "panel_vivo", return_value=False), \
                mock.patch.object(app, "arrancar_panel") as arrancar, \
                mock.patch.object(app, "esperar_panel", return_value=True):
            self.assertEqual(app.abrir(9999, self.casa, webview=wv), 0)
        arrancar.assert_called_once_with(9999, self.casa)

    def test_si_el_cliente_no_arranca_no_abre_ventana(self):
        wv = WebviewFalso()
        with mock.patch.object(app, "panel_vivo", return_value=False), \
                mock.patch.object(app, "arrancar_panel"), \
                mock.patch.object(app, "esperar_panel", return_value=False):
            self.assertEqual(app.abrir(9999, self.casa, webview=wv), 1)
        self.assertIsNone(wv.ventana)

    def test_sin_pywebview_abre_el_navegador(self):
        with mock.patch.object(app, "panel_vivo", return_value=True), \
                mock.patch.dict("sys.modules", {"webview": None}), \
                mock.patch.object(app.webbrowser, "open") as abrir:
            self.assertEqual(app.abrir(9999, self.casa), 0)
        abrir.assert_called_once_with("http://127.0.0.1:9999/")

    def test_geometria_rara_se_descarta(self):
        ruta = self.casa / "ventana.json"
        for contenido, esperado in (
            ("no es json", {}),
            ('{"width": 100, "height": 100}', {}),  # menor que el mínimo
            ('{"width": true, "height": 900}', {}),
            ('{"width": 900, "height": 600, "x": 10}', {"width": 900, "height": 600}),  # x sin y
        ):
            with self.subTest(contenido=contenido):
                ruta.write_text(contenido)
                self.assertEqual(app.leer_geometria(ruta), esperado)

    def test_minimizada_no_se_guarda(self):
        v = _Ventana()
        v.x = v.y = -32000
        app.guardar_geometria(self.casa / "ventana.json", v)
        self.assertFalse((self.casa / "ventana.json").exists())

    def test_icono_valido(self):
        datos = app.ICONO.read_bytes()
        self.assertEqual(datos[:4], b"\x00\x00\x01\x00")  # cabecera ICO
        self.assertGreaterEqual(int.from_bytes(datos[4:6], "little"), 4)  # varios tamaños

    def test_comando_app(self):
        from weave import consulta
        with mock.patch.object(app, "abrir", return_value=0) as abrir:
            self.assertEqual(consulta.main(["app", "--puerto", "9100"]), 0)
        abrir.assert_called_once_with(9100)


if __name__ == "__main__":
    unittest.main()
