"""Clasificador por reglas y enrutador, a partir de Instructions/enrutado.md.

El cliente elige con esto el modelo de cada tarea nueva (`ejecutor.elegir_modelo`) y a dónde
escalar si los tests no pasan (`escalada_por_tests`). El plugin, dentro de Hermes, solo anota lo
que el enrutador habría elegido (`sombra`): ahí el modelo lo pone quien lanzó Hermes.
"""

import re
import unicodedata
from pathlib import Path

from weave import coste as _coste
from weave import precios as _precios
from weave import proveedores as _proveedores

RUTA = Path(__file__).resolve().parent.parent / "Instructions" / "enrutado.md"
CLASE_POR_DEFECTO = "principal"
CLASE_AUXILIAR = "auxiliar"
UMBRAL_PROMPT = 100_000


def normalizar(texto):
    texto = unicodedata.normalize("NFKD", (texto or "").lower())
    return "".join(c for c in texto if not unicodedata.combining(c))


def _tablas(texto):
    """{título de sección '## X': [filas como dict]} para cada tabla Markdown."""
    tablas, seccion, cab = {}, None, None
    for linea in texto.splitlines():
        s = linea.strip()
        if s.startswith("## "):
            seccion, cab = s[3:].strip().lower(), None
            continue
        if not s.startswith("|") or seccion is None:
            cab = None if not s.startswith("|") else cab
            continue
        celdas = [c.strip() for c in s.strip("|").split("|")]
        if cab is None:
            cab = [c.lower() for c in celdas]
        elif not all(set(c) <= set("-: ") for c in celdas):
            tablas.setdefault(seccion, []).append(dict(zip(cab, celdas)))
    return tablas


def leer(ruta=RUTA):
    tablas = _tablas(Path(ruta).read_text(encoding="utf-8"))
    reglas = {}
    for f in tablas.get("tabla", []):
        reglas[f["clase"]] = {
            "modelo": f["modelo"],
            "esfuerzo": f["esfuerzo"],
            "si_sensible": f.get("si sensible") or f["modelo"],
            "si_largo": f.get("si prompt > 100k") or None,
            "que": f.get("qué entra") or f.get("que entra") or "",
        }
    senales = []
    for f in tablas.get("señales", []) or tablas.get("senales", []):
        claves = [normalizar(k).strip() for k in f["palabras clave (separadas por coma)"].split(",")]
        senales.append((f["clase"], [k for k in claves if k]))
    if CLASE_POR_DEFECTO not in reglas:
        raise ValueError("enrutado.md: falta la clase por defecto 'principal'")
    for clase, _ in senales:
        if clase not in reglas:
            raise ValueError(f"enrutado.md: la señal '{clase}' no está en la tabla")
    return {"reglas": reglas, "senales": senales}


def _patron(clave):
    """Palabra completa ("format" no salta con "informacion"); un '*' al final
    de una palabra acepta cualquier terminación ("fall*" casa con "fallara")."""
    cuerpo = re.escape(clave).replace(r"\*", r"\w*")
    return r"(?<!\w)" + cuerpo + r"(?!\w)"


LARGO_ENCARGO = 280
CLASES_CORTAS = ("exploracion", "auxiliar")


def clasificar(enrutado, mensaje, auxiliar=False):
    """(clase, motivo). El motivo es la palabra clave que decidió, para auditar.
    Un encargo largo nunca queda en una clase para encargos cortos."""
    if auxiliar:
        return CLASE_AUXILIAR, "llamada auxiliar"
    texto = normalizar(mensaje)
    for clase, claves in enrutado["senales"]:
        for k in claves:
            if re.search(_patron(k), texto):
                if clase in CLASES_CORTAS and len(texto) > LARGO_ENCARGO:
                    return CLASE_POR_DEFECTO, f"encargo largo (decía «{k}»)"
                return clase, k
    return CLASE_POR_DEFECTO, "por defecto"


# ---------- escalar ----------
ESCALERA = ["deepseek-flash", "claude-haiku-5-5", "deepseek-v4-pro", "claude-sonnet-5-5", "claude-opus-5-5"]
ESFUERZOS = ["none", "low", "medium", "high", "max"]
ALIAS = {"opus": "claude-opus-5-5", "sonnet": "claude-sonnet-5-5", "haiku": "claude-haiku-5-5",
         "fable": "claude-fable-5-2", "pro": "deepseek-v4-pro", "v4": "deepseek-v4-pro",
         "v4-pro": "deepseek-v4-pro", "deepseek": "deepseek-v4-pro", "flash": "deepseek-flash"}


def razonamiento(esfuerzo):
    """El valor de `--reasoning` de una llamada a Hermes: siempre uno de ESFUERZOS, nunca vacío.
    Sin él manda el valor por defecto del proveedor, y DeepSeek razona en `high` hasta para un
    mensaje de commit (docs/investigacion.md). Weave lo fija en cada llamada, a todos los
    proveedores; «none» apaga el razonamiento."""
    e = str(esfuerzo or "").strip().lower()
    if e not in ESFUERZOS:
        raise ValueError(f"Falta el esfuerzo de razonamiento (o no vale: «{esfuerzo}»). Valen: {', '.join(ESFUERZOS)}.")
    return e


def modelo_de_alias(texto):
    """'Opus' → 'claude-opus-5-5'; un id_api tal cual; None si no se reconoce."""
    t = (texto or "").strip().lower()
    if t in ALIAS:
        return ALIAS[t]
    return t if t in ESCALERA or t == "claude-fable-5-2" else None


def referencia(texto, datos_precios=None):
    """Lo que el usuario escribe para nombrar un modelo → (proveedor o None, modelo), o None.

    Vale un alias («opus»), un id de precios.yaml («deepseek-flash») o `proveedor:modelo` con
    cualquier proveedor de Hermes («openrouter:z-ai/glm-5.3:free»). Con proveedor None, el
    proveedor sale de precios.yaml (ver `resolver`)."""
    t = (texto or "").strip()
    alias = modelo_de_alias(t)
    if alias:
        return None, alias
    prov, sep, mod = t.partition(":")
    if sep and prov.lower() == "custom" and ":" in mod:   # custom:nombre:modelo
        nombre, _, mod = mod.partition(":")
        prov = f"custom:{nombre}"
    if sep and _proveedores.conocido(prov.lower() if not prov.startswith("custom:") else prov) and _proveedores.modelo_valido(mod):
        return (prov.lower() if not prov.startswith("custom:") else prov), mod
    limpio = _coste.id_limpio(t)
    for m in _precios.modelos(datos_precios or _precios.leer()).values():
        if m.get("id_api") == limpio:
            return None, limpio
    return None


def resolver(datos_precios, modelo, proveedor=None):
    """(proveedor, modelo) listos para Hermes. Con proveedor, se valida el par tal cual (cualquier
    proveedor de Hermes); sin él, el modelo tiene que estar en precios.yaml, que dice de quién es."""
    if proveedor:
        _proveedores.validar(proveedor, modelo)
        return str(proveedor), str(modelo)
    return _proveedor(datos_precios, modelo), _coste.id_limpio(modelo)


def _sube(esfuerzo):
    """low → medium → high; high y max se quedan; none pasa a low."""
    orden = ["none", "low", "medium", "high"]
    if esfuerzo not in orden:
        return esfuerzo
    return orden[min(orden.index(esfuerzo) + 1, 3)]


def escalar(modelo_actual, esfuerzo_actual, sensible=False, destino=None, esfuerzo=None, proveedor=None):
    """(modelo, esfuerzo) tras escalar: al `destino` si se da, si no al siguiente
    peldaño de ESCALERA (si es sensible, solo los de un proveedor permitido). El esfuerzo
    sube un nivel salvo que se fije con `esfuerzo`. `proveedor` es el del destino cuando no
    está en precios.yaml; un proyecto sensible solo acepta destinos de Anthropic o de un
    proveedor que su dueño autorizó a mano."""
    if esfuerzo is not None and esfuerzo not in ESFUERZOS:
        raise ValueError(f"Esfuerzo no válido: {esfuerzo}. Valen: {', '.join(ESFUERZOS)}.")
    if destino:
        if sensible:
            _proveedores.exigir(proveedor or _proveedor(_precios.leer(), destino), sensible)
        if destino == modelo_actual and esfuerzo in (None, esfuerzo_actual):
            raise ValueError(f"La tarea ya usa {destino} · {esfuerzo_actual}.")
        return destino, esfuerzo or _sube(esfuerzo_actual)
    if modelo_actual == ALIAS["fable"]:   # está por encima de la escalera: «escalar» lo bajaba al primer peldaño
        raise ValueError(f"{modelo_actual} ya es el modelo más alto. Para cambiar a otro, di cuál: /escalar opus.")
    peldanos = [m for m in ESCALERA if not sensible or _proveedores.permitido(_proveedor(_precios.leer(), m), sensible)]
    i = peldanos.index(modelo_actual) if modelo_actual in peldanos else -1
    if i + 1 >= len(peldanos):
        raise ValueError(f"{modelo_actual} ya es el último peldaño. Para Fable: /escalar fable.")
    return peldanos[i + 1], esfuerzo or _sube(esfuerzo_actual)


# ---------- escalada por tests: dos ejes ----------
EJE_ESFUERZO, EJE_MODELO = "esfuerzo", "modelo"
_LEE = ("read", "search", "list", "terminal", "grep", "glob", "browse")


def _texto_de(entrada):
    if isinstance(entrada, str):
        return entrada
    if isinstance(entrada, dict):
        return " ".join(_texto_de(v) for v in entrada.values())
    if isinstance(entrada, (list, tuple)):
        return " ".join(_texto_de(v) for v in entrada)
    return ""


def eje_de_escalada(eventos, comando_tests=None):
    """(eje, motivo) para una tarea cuyos tests siguen en rojo, según lo que hizo el modelo en
    `eventos` (los de su intento). Regla de dos ejes: si no se esforzó —no miró ningún archivo
    o no corrió los tests él mismo— sube el esfuerzo; si hizo las dos cosas y aun así falló, no
    sabía: cambia de modelo."""
    herramientas = [e for e in eventos if e.get("tipo") == "herramienta"]
    if not herramientas:
        return EJE_ESFUERZO, "no usó ninguna herramienta"
    miro = any(any(k in normalizar(e.get("texto")) for k in _LEE) for e in herramientas)
    if not miro:
        return EJE_ESFUERZO, "no miró ningún archivo antes de cambiar nada"
    marcas = ["test"]
    if comando_tests:   # p. ej. «make comprobar»: sin la palabra «test»
        marcas.append(normalizar(" ".join(str(comando_tests).split()[:2])))
    corrio = any(m in normalizar(_texto_de((e.get("datos") or {}).get("input")))
                 for e in herramientas if "terminal" in normalizar(e.get("texto")) for m in marcas)
    if not corrio:
        return EJE_ESFUERZO, "no corrió los tests por su cuenta"
    return EJE_MODELO, "miró el código y corrió los tests, y aun así siguen en rojo"


def escalada_por_tests(modelo, esfuerzo, eje, sensible=False, datos_precios=None):
    """(modelo, esfuerzo, eje aplicado) para seguir tras unos tests en rojo, o None si ya no hay
    a dónde subir. Eje «esfuerzo»: el mismo modelo, un nivel más (con `high` o `max` ya no sube:
    pasa al eje «modelo»). Eje «modelo»: el siguiente peldaño de ESCALERA con el mismo esfuerzo;
    un proyecto sensible salta los que no son de un proveedor permitido. Un modelo de fuera de
    la escalera solo sube de esfuerzo: Weave no sabe qué hay por encima de él."""
    if eje == EJE_ESFUERZO and _sube(esfuerzo) != esfuerzo:
        return modelo, _sube(esfuerzo), EJE_ESFUERZO
    datos_precios = datos_precios or _precios.leer()
    peldanos = [m for m in ESCALERA if _proveedores.permitido(_proveedor(datos_precios, m), sensible)]
    if modelo in peldanos and peldanos.index(modelo) + 1 < len(peldanos):
        return peldanos[peldanos.index(modelo) + 1], esfuerzo, EJE_MODELO
    if _sube(esfuerzo) != esfuerzo:   # último peldaño (o fuera de la escalera): queda el esfuerzo
        return modelo, _sube(esfuerzo), EJE_ESFUERZO
    return None


def _proveedor(datos_precios, id_api):
    id_api = _coste.id_limpio(id_api)
    for m in _precios.modelos(datos_precios).values():
        if m.get("id_api") == id_api:
            return m["proveedor"]
    raise ValueError(f"'{id_api}' no está en precios.yaml")


def elegir(enrutado, datos_precios, clase, tokens_prompt, sensible=False):
    """(proveedor, modelo, esfuerzo) que el enrutador habría usado."""
    r = enrutado["reglas"].get(clase) or enrutado["reglas"][CLASE_POR_DEFECTO]
    modelo = _coste.id_limpio(r["si_largo"] if r["si_largo"] and tokens_prompt > UMBRAL_PROMPT else r["modelo"])
    # sensible: la columna «si sensible», salvo que el modelo de siempre sea de un proveedor
    # que el dueño del proyecto autorizó a mano
    if sensible and _proveedor(datos_precios, modelo) not in _proveedores.autorizados(sensible):
        modelo = _coste.id_limpio(r["si_sensible"])
    proveedor = _proveedor(datos_precios, modelo)
    if not _proveedores.permitido(proveedor, sensible):
        raise ValueError(f"clase '{clase}': la opción sensible tiene que ser de Anthropic, no de {proveedor}")
    return proveedor, modelo, r["esfuerzo"]


def sombra(enrutado, datos_precios, clase, usage, ts, sensible=False):
    """{eleccion, coste_usd} de la elección sombra con los MISMOS tokens.

    Es una cota: supone que el otro modelo gastaría los mismos tokens y
    acertaría igual, cosa que no tiene por qué pasar.
    """
    u = usage or {}
    prompt = sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_read_tokens", "cache_write_tokens"))
    proveedor, modelo, esfuerzo = elegir(enrutado, datos_precios, clase, prompt, sensible)
    c = _coste.coste(datos_precios, proveedor, modelo, u, ts)
    return {"eleccion": f"{modelo}/{esfuerzo}", "coste_usd": c["coste_usd"]}
