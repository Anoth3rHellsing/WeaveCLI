"""Reparto de una lista en páginas."""


def paginar(elementos, por_pagina):
    """Lista de páginas; cada página es una lista de `por_pagina` elementos como mucho."""
    if por_pagina < 1:
        raise ValueError("por_pagina tiene que ser al menos 1")
    total = len(elementos) // por_pagina + 1
    return [elementos[i * por_pagina:(i + 1) * por_pagina] for i in range(total)]
