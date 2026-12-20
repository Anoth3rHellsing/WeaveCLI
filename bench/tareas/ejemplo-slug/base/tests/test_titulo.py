import unittest

import texto


class TestTitulo(unittest.TestCase):
    def test_titulo(self):
        self.assertEqual(texto.titulo("  hola   mundo "), "Hola Mundo")


if __name__ == "__main__":
    unittest.main()
