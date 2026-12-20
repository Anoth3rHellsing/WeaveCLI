"""Utilidades de texto."""


def titulo(texto):
    """Primera letra de cada palabra en mayúscula y espacios de más fuera."""
    return " ".join(p.capitalize() for p in texto.split())
