Añade a `texto.py` una función `slug(texto)` que convierta un título en un
identificador para una URL: en minúsculas, sin tildes ni eñes (á → a, ñ → n),
con cada tramo de caracteres que no sean letras o números convertido en un
solo guion, y sin guiones al principio ni al final. Un texto sin letras ni
números da la cadena vacía.

Los tests de `tests/test_slug.py` tienen que pasar, y los que ya había
también: `python -m unittest discover -s tests -t .`
