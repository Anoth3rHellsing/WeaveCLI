import unittest

import texto


class TestSlug(unittest.TestCase):
    def test_minusculas_y_guiones(self):
        self.assertEqual(texto.slug("Hola Mundo"), "hola-mundo")

    def test_sin_tildes_ni_enes(self):
        self.assertEqual(texto.slug("Ñandú en la Cañada"), "nandu-en-la-canada")

    def test_un_solo_guion_por_tramo(self):
        self.assertEqual(texto.slug("uno --  dos__tres!"), "uno-dos-tres")

    def test_sin_guiones_en_los_extremos(self):
        self.assertEqual(texto.slug("  ¿Qué tal?  "), "que-tal")

    def test_conserva_los_numeros(self):
        self.assertEqual(texto.slug("Versión 2.0"), "version-2-0")

    def test_vacio(self):
        self.assertEqual(texto.slug("¡¿...?!"), "")


if __name__ == "__main__":
    unittest.main()
