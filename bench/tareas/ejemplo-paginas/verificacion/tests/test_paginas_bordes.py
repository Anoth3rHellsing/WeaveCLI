import unittest

import paginas


class TestBordes(unittest.TestCase):
    def test_multiplo_exacto_no_deja_pagina_vacia(self):
        self.assertEqual(paginas.paginar([1, 2, 3, 4], 2), [[1, 2], [3, 4]])

    def test_lista_vacia_no_tiene_paginas(self):
        self.assertEqual(paginas.paginar([], 3), [])

    def test_no_pierde_el_final(self):
        elementos = list(range(10))
        self.assertEqual(sum(paginas.paginar(elementos, 3), []), elementos)

    def test_no_modifica_la_lista(self):
        elementos = [1, 2, 3]
        paginas.paginar(elementos, 2)
        self.assertEqual(elementos, [1, 2, 3])


if __name__ == "__main__":
    unittest.main()
