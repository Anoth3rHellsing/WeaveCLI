"""Modo orquestador: un modelo director reparte el encargo y otros modelos lo hacen.

La tarea sigue siendo una sola, con su rama, su carpeta y sus tests. Lo que cambia es quién
trabaja en cada vuelta:

1. El director (un modelo capaz) lee el encargo y el código y devuelve un plan: una lista de
   pasos, cada uno «para» un miembro del equipo.
2. Weave lanza cada paso, en orden y sin preguntar, con el modelo de ese miembro. Cada paso
   abre sesión con un relevo (el encargo, lo hecho hasta entonces y las instrucciones del
   director), igual que al escalar.
3. Al acabar el último paso, el revisor (el mismo modelo que dirigió, en una sesión nueva) mira
   si lo hecho cumple el encargo. Si falta algo reparte los arreglos, pocos y en una sola ronda,
   y se hacen como los pasos. Se apaga en ajustes (`orquestador.revisor`).
4. Después se corren los tests, como en cualquier tarea.

El equipo sale de la tabla de enrutado.md (una entrada por clase, con el modelo que Weave
usaría para ella) más los miembros que el usuario añada en ajustes. El director elige por
clave, nunca por nombre de modelo: no puede inventarse uno ni saltarse lo sensible.

Este módulo no lanza nada: arma los textos y lee el plan. Lo ejecuta weave/ejecutor.py.
Los textos fijos evitan las palabras clave del clasificador (enrutado.md).
"""

import json
import re

from weave import enrutado as _enrutado
from weave import precios as _precios
from weave import proveedores as _proveedores

CLASE_DIRECTOR = "principal"
SIN_PASOS = ("auxiliar",)        # clases que no hacen pasos de trabajo (títulos, mensajes de commit)
MAX_INSTRUCCIONES = 8000
MAX_TITULO = 90
BLOQUE = "weave-plan"
BLOQUE_REVISION = "weave-revision"
MAX_ARREGLOS = 3       # los pasos que puede pedir el revisor; no hay segunda revisión
AVISO_REVISION = "(Weave · orquestador) Revisión: ¿lo hecho cumple el encargo original?"   # lo que queda en el registro
MODO = "orquestador"   # tareas.modo de una tarea orquestada
MARCA = "[Weave · orquestador]"
# Para qué sirve cada clase, dicho sin las palabras clave del clasificador: la nota del director
# no debe cambiar la clase con la que el plugin anota su vuelta.
PARA = {
    "exploracion": "leer el código y localizar cada cosa",
    "mecanica": "cambios repetitivos o ya definidos al detalle, y hacer pasar tests concretos",
    "principal": "trabajo normal de programación",
    "dificil": "problemas enrevesados y decisiones de diseño",
}


class ErrorPlan(ValueError):
    pass


def equipo(sensible=False, extra=(), enrutado=None, datos_precios=None):
    """[{clave, proveedor, modelo, esfuerzo, para}]: quién puede recibir un paso. En un proyecto
    sensible solo quedan los de los proveedores permitidos."""
    enrutado = enrutado or _enrutado.leer()
    datos_precios = datos_precios or _precios.leer()
    out, vistas = [], set()
    for clase, regla in enrutado["reglas"].items():
        if clase in SIN_PASOS:
            continue
        proveedor, modelo, esfuerzo = _enrutado.elegir(enrutado, datos_precios, clase, 0, sensible)
        out.append({"clave": clase, "proveedor": proveedor, "modelo": modelo, "esfuerzo": esfuerzo,
                    "para": PARA.get(clase) or _neutro(enrutado, regla.get("que")) or clase})
        vistas.add(clase)
    for m in extra or ():
        if m["clave"] in vistas or not _proveedores.permitido(m["proveedor"], sensible):
            continue
        vistas.add(m["clave"])
        out.append({k: m[k] for k in ("clave", "proveedor", "modelo", "esfuerzo")}
                   | {"para": _neutro(enrutado, m.get("para")) or m["modelo"]})
    return out


def _neutro(enrutado, texto):
    """El texto, si no lleva palabras clave del clasificador; si las lleva, nada."""
    texto = str(texto or "").strip()
    return texto if texto and _enrutado.clasificar(enrutado, texto)[0] == _enrutado.CLASE_POR_DEFECTO else ""


def director(sensible=False, fijado=None, enrutado=None, datos_precios=None):
    """{proveedor, modelo, esfuerzo} del director: el de ajustes si vale para el proyecto; si no,
    el de la clase principal."""
    if fijado and _proveedores.permitido(fijado["proveedor"], sensible):
        return {k: fijado[k] for k in ("proveedor", "modelo", "esfuerzo")}
    enrutado = enrutado or _enrutado.leer()
    proveedor, modelo, esfuerzo = _enrutado.elegir(enrutado, datos_precios or _precios.leer(), CLASE_DIRECTOR, 0, sensible)
    return {"proveedor": proveedor, "modelo": modelo, "esfuerzo": esfuerzo}


def nota_director(miembros, max_pasos):
    """Lo que se antepone al encargo en la vuelta del director."""
    lista = "\n".join(f"- {m['clave']}: {m['modelo']} · {m['esfuerzo']} — {m['para']}" for m in miembros)
    return (f"{MARCA} En este encargo eres el director: no lo programes tú, repártelo entre el equipo. "
            "Puedes leer los archivos de esta carpeta para decidir, pero no los cambies.\n\n"
            f"Equipo (se elige por su clave):\n{lista}\n\n"
            f"Divide el trabajo en pasos, entre 1 y {max_pasos}, en el orden en que deben hacerse. Cada paso lo hace "
            "un modelo distinto que no ha visto esta conversación: recibe el encargo original, lo que ya esté hecho "
            "en la rama y tus instrucciones, así que escríbelas para que basten solas (qué archivos, qué cambiar, cómo "
            "comprobarlo). Da cada paso al miembro más barato que pueda hacerlo bien; el último paso tiene que dejar "
            "los tests pasando.\n\n"
            "Termina tu respuesta con este bloque y nada después:\n"
            f"```{BLOQUE}\n"
            '{"pasos": [{"para": "<clave>", "titulo": "<qué se hace, en una línea>", "instrucciones": "<todo lo que '
            'necesita quien lo haga>"}]}\n'
            "```\n"
            'Si el encargo es una pregunta o no requiere cambios, contéstalo tú y pon {"pasos": []}.\n\n'
            "Encargo del usuario:\n")


def _json_del_plan(texto, bloque=BLOQUE, primera='"pasos"'):
    t = str(texto or "")
    m = None
    # La valla que cierra va en su línea: unas instrucciones con código llevan ``` dentro del JSON.
    # Si ningún bloque la tiene así, vale también pegada al final del JSON.
    for cierre in (r"\n[ \t]*```", r"```"):
        for m in re.finditer(r"```" + bloque + r"\s*\n(.*?)" + cierre, t, re.S):
            pass   # el último bloque: el director puede citar el formato antes
        if m:
            break
    crudo = m.group(1) if m else None
    if crudo is None:   # sin la valla: el último objeto que empieza por la clave esperada
        i = t.rfind("{" + primera)
        if i < 0:
            i = t.rfind("{\n")
        if i < 0:
            raise ErrorPlan("no trae el bloque esperado")
        crudo = t[i:t.rfind("}") + 1]
    try:
        return json.loads(crudo)
    except json.JSONDecodeError as e:
        raise ErrorPlan(f"el bloque no es JSON válido ({e.msg})")


def leer_plan(texto, miembros, max_pasos):
    """Los pasos del plan del director: [{n, clave, proveedor, modelo, esfuerzo, titulo, instrucciones}].
    Lista vacía si el director dijo que no hacen falta. ErrorPlan si no hay plan que seguir."""
    d = _json_del_plan(texto)
    pasos = d.get("pasos") if isinstance(d, dict) else None
    if not isinstance(pasos, list):
        raise ErrorPlan("el plan no trae la lista «pasos»")
    return _pasos(pasos, miembros, max_pasos)


def _pasos(pasos, miembros, max_pasos):
    por_clave = {m["clave"]: m for m in miembros}
    if not por_clave:
        raise ErrorPlan("no hay equipo al que repartir")
    reserva = por_clave.get(CLASE_DIRECTOR) or next(iter(por_clave.values()))
    out = []
    for p in pasos:
        if not isinstance(p, dict):
            continue
        instrucciones = str(p.get("instrucciones") or "").strip()[:MAX_INSTRUCCIONES]
        if not instrucciones:
            continue
        m = por_clave.get(str(p.get("para") or "").strip().lower()) or reserva   # clave inventada: el de reserva
        titulo = (str(p.get("titulo") or "").strip() or instrucciones).splitlines()[0][:MAX_TITULO]
        out.append({"n": len(out) + 1, "clave": m["clave"], "proveedor": m["proveedor"], "modelo": m["modelo"],
                    "esfuerzo": m["esfuerzo"], "titulo": titulo, "instrucciones": instrucciones})
        if len(out) >= max_pasos:
            break
    if pasos and not out:
        raise ErrorPlan("ningún paso trae instrucciones")
    return out


def texto_paso(paso, total, arreglo=False):
    """El mensaje que recibe el modelo de un paso (va como «mensaje nuevo» del relevo).
    `arreglo`: el paso lo pidió el revisor, después del plan."""
    cabecera = (f"Corrección {paso['n']} de {total}, pedida por el modelo revisor" if arreglo
                else f"Paso {paso['n']} de {total}, encargado por el modelo director")
    return (f"(Weave · orquestador) {cabecera}: {paso['titulo']}\n\n"
            f"{paso['instrucciones']}\n\n"
            "Haz solo este paso, sobre lo que ya hay en la carpeta. Al acabar di qué cambiaste y qué queda para el "
            "paso siguiente.")


def texto_revision(pasos, miembros, max_arreglos=MAX_ARREGLOS):
    """El mensaje que recibe el revisor (va como «mensaje nuevo» del relevo, que ya trae el encargo
    entero, lo que contestó cada paso y los archivos que cambió la rama)."""
    hechos = "\n".join(f"  {p['n']}. {p['titulo']} ({p['clave']})" for p in pasos)
    lista = "\n".join(f"- {m['clave']}: {m['modelo']} · {m['esfuerzo']} — {m['para']}" for m in miembros)
    return (f"{MARCA} En esta vuelta eres el revisor: los pasos del plan ya están hechos y toca comprobar si el "
            "resultado cumple el encargo original, que va arriba entero. No cambies ningún archivo: mira lo que hay "
            "en la carpeta y la diferencia de la rama con su base, y decide.\n\n"
            f"Pasos hechos:\n{hechos}\n\n"
            f"Equipo (se elige por su clave):\n{lista}\n\n"
            "Si el encargo está cumplido, dilo en una frase. Si falta algo o algo quedó mal, reparte las correcciones "
            f"entre el equipo, {max_arreglos} como mucho, con instrucciones que basten solas. No pidas mejoras que el "
            "encargo no pide: cada corrección cuesta otra vuelta. Los tests los corre Weave después.\n\n"
            "Termina tu respuesta con este bloque y nada después:\n"
            f"```{BLOQUE_REVISION}\n"
            '{"cumple": true, "motivo": "<una frase>", "pasos": [{"para": "<clave>", "titulo": "<una línea>", '
            '"instrucciones": "<todo lo que necesita quien lo haga>"}]}\n'
            "```\n"
            'Con "cumple": true la lista de pasos va vacía.')


def leer_revision(texto, miembros, max_arreglos=MAX_ARREGLOS):
    """(cumple, motivo, correcciones) del veredicto del revisor. ErrorPlan si no hay veredicto que seguir.
    Si dice que cumple no se hace ninguna corrección, traiga lo que traiga la lista."""
    d = _json_del_plan(texto, BLOQUE_REVISION, '"cumple"')
    if not isinstance(d, dict) or not isinstance(d.get("cumple"), bool):
        raise ErrorPlan("el veredicto no dice si cumple")
    motivo = str(d.get("motivo") or "").strip().splitlines()[0][:300] if str(d.get("motivo") or "").strip() else ""
    pasos = d.get("pasos") if isinstance(d.get("pasos"), list) else []
    if d["cumple"] or not pasos:
        return d["cumple"], motivo, []
    try:
        return False, motivo, _pasos(pasos, miembros, max_arreglos)
    except ErrorPlan:
        return False, motivo, []


def texto_veredicto(cumple, motivo, arreglos):
    """El veredicto del revisor, para el registro de la tarea."""
    dicho = f" {motivo}" if motivo else ""
    if cumple:
        return f"Orquestador: el revisor da el encargo por cumplido.{dicho}"
    if not arreglos:
        return f"Orquestador: el revisor dice que falta algo, pero no repartió correcciones.{dicho} Lee su respuesta."
    return "Orquestador: el revisor pide %d corrección(es).%s\n%s" % (len(arreglos), dicho, "\n".join(
        f"  {p['n']}. {p['titulo']} → {p['modelo']} · {p['esfuerzo']} ({p['clave']})" for p in arreglos))


def texto_plan(pasos):
    """El plan, en una línea por paso, para el registro de la tarea."""
    if not pasos:
        return "Orquestador: el director no repartió pasos (contestó él)."
    return "Orquestador: plan de %d paso(s).\n%s" % (len(pasos), "\n".join(
        f"  {p['n']}. {p['titulo']} → {p['modelo']} · {p['esfuerzo']} ({p['clave']})" for p in pasos))
