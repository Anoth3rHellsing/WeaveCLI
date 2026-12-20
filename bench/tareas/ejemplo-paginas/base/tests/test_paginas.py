import unittest

import paginas


class TestPaginar(unittest.TestCase):
    def test_reparte(self):
        self.assertEqual(paginas.paginar([1, 2, 3], 2), [[1, 2], [3]])

    def test_por_pagina_invalido(self):
        with self.assertRaises(ValueError):
            paginas.paginar([1], 0)


if __name__ == "__main__":
    unittest.main()
