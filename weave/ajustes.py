"""Ajustes del usuario, en `data/ajustes.json` (junto a la base; no se versiona).

- `seleccion_automatica`: True → Weave elige modelo por la tabla de enrutado.md. False → cada
  tarea usa el modelo que el usuario fije (`modelo_code`, `modelo_chat`) o el que elija al pedirla.
- `orquestador`: un modelo director reparte el encargo en pasos y cada paso lo hace otro modelo
  (weave/orquestador.py).
- `escalada`: si los tests de una tarea siguen en rojo tras pedirle el arreglo al modelo, Weave
  sube el esfuerzo o pasa al modelo siguiente (regla de dos ejes, weave/enrutado.py), como mucho
  `max` veces por mensaje del usuario. Solo en tareas cuyo modelo eligió Weave.
- `presupuesto`: los topes con los que nace cada tarea nueva (no los chats): dólares estimados
  y vueltas. None es sin tope. Cada tarea puede cambiar los suyos (weave/presupuesto.py).
- `cola`: cuántas tareas de la cola corren a la vez y si el trabajo de un proveedor con tarifa
  pico espera a la hora valle (weave/cola.py).
- `favoritos`: modelos de cualquier proveedor de Hermes que el usuario quiere tener a mano.
- `catalogo_diario`: refrescar una vez al día el catálogo de OpenRouter y models.dev.
- `motor_chat`: quién atiende los chats de solo texto. «hermes» (de fábrica) o «directo»: la API
  del proveedor sin pasar por Hermes (weave/directo.py), donde el proveedor lo permite.
- `rendimiento`: cuánto gasta el cliente. «auto» (de fábrica: ahorra solo en equipos modestos),
  «completo» (todas las animaciones) o «ahorro» (casi quietas y menos consultas al servidor).
- `interfaz`: el aspecto del cliente. «open-coded» (la terminal de siempre, con olas y marcos) o
  «clean» (limpia, sin animaciones de fondo y con colores suaves para la noche).

Todo lo que entra se valida: un ajuste acaba en la línea de comandos de Hermes.
"""

import json
import os
import threading
from pathlib import Path

from weave import proveedores as _proveedores
from weave import registro as _registro

ESFUERZOS = ["none", "low", "medium", "high", "max"]
MAX_PASOS = 12
MAX_FAVORITOS = 60
MAX_EQUIPO = 12
INTERFACES = ["open-coded", "clean"]
MOTORES_CHAT = ["hermes", "directo"]
RENDIMIENTOS = ["auto", "completo", "ahorro"]
MAX_ESCALADAS = 4
MAX_A_LA_VEZ = 6

DEFECTO = {
    "seleccion_automatica": True,
    "modelo_code": None,      # {proveedor, modelo, esfuerzo}: el fijo de CODE, UPGRADES y CINE
    "modelo_chat": None,      # el fijo del chat; None: el barato de siempre
    "orquestador": {"activo": False, "director": None, "max_pasos": 6, "equipo": [], "revisor": True},
    "escalada": {"activa": True, "max": 2},
    "presupuesto": {"usd": None, "vueltas": None},   # topes de fábrica de una tarea nueva
    "cola": {"a_la_vez": 1, "esperar_valle": True},
    "favoritos": [],          # [{proveedor, modelo, nombre}]
    "catalogo_diario": True,
    "interfaz": "open-coded",
    "rendimiento": "auto",    # «ahorro»: animaciones casi quietas y menos consultas; «completo»: todas
    "motor_chat": "hermes",   # «directo»: los chats nuevos van a la API del proveedor, sin Hermes
}

_cerrojo = threading.Lock()


def ruta(ruta_db=None):
    return Path(ruta_db or _registro.RUTA_DB).resolve().parent / "ajustes.json"


def modelo(valor, campo="modelo"):
    """{proveedor, modelo, esfuerzo} validado, o None si viene vacío."""
    if valor in (None, "", {}):
        return None
    if not isinstance(valor, dict):
        raise ValueError(f"{campo}: se esperaba proveedor, modelo y esfuerzo.")
    prov, mod = str(valor.get("proveedor") or "").strip(), str(valor.get("modelo") or "").strip()
    _proveedores.validar(prov, mod)
    esf = str(valor.get("esfuerzo") or "medium").strip().lower()
    if esf not in ESFUERZOS:
        raise ValueError(f"{campo}: esfuerzo no válido ({esf}). Valen: {', '.join(ESFUERZOS)}.")
    return {"proveedor": prov, "modelo": mod, "esfuerzo": esf}


def _favoritos(valor):
    if not isinstance(valor, list):
        raise ValueError("favoritos: se esperaba una lista.")
    out, vistos = [], set()
    for f in valor[:MAX_FAVORITOS]:
        if not isinstance(f, dict):
            continue
        prov, mod = str(f.get("proveedor") or "").strip(), str(f.get("modelo") or "").strip()
        _proveedores.validar(prov, mod)
        if (prov, mod) in vistos:
            continue
        vistos.add((prov, mod))
        out.append({"proveedor": prov, "modelo": mod, "nombre": str(f.get("nombre") or "").strip()[:80] or mod})
    return out


def _orquestador(valor):
    if not isinstance(valor, dict):
        raise ValueError("orquestador: se esperaba un objeto.")
    try:
        pasos = int(valor.get("max_pasos") or DEFECTO["orquestador"]["max_pasos"])
    except (TypeError, ValueError):
        raise ValueError("orquestador: max_pasos tiene que ser un número.")
    crudo = valor.get("equipo") or []
    if not isinstance(crudo, list):
        raise ValueError("orquestador: el equipo tiene que ser una lista.")
    equipo, claves = [], set()
    for m in crudo[:MAX_EQUIPO]:
        if not isinstance(m, dict):
            continue
        clave = "".join(c for c in str(m.get("clave") or "").strip().lower() if c.isalnum() or c in "-_")[:24]
        if not clave or clave in claves:
            raise ValueError("orquestador: cada miembro del equipo necesita una clave corta y distinta.")
        claves.add(clave)
        equipo.append(dict(modelo(m, f"equipo «{clave}»"), clave=clave, para=str(m.get("para") or "").strip()[:160]))
    return {"activo": bool(valor.get("activo")), "director": modelo(valor.get("director"), "director"),
            "max_pasos": max(1, min(pasos, MAX_PASOS)), "equipo": equipo,
            # tras el último paso, el director mira si lo hecho cumple el encargo (una vuelta más)
            "revisor": bool(valor.get("revisor", True))}


def _entero(valor, defecto, minimo, maximo, campo):
    try:
        n = int(defecto if valor is None or valor == "" else valor)
    except (TypeError, ValueError):
        raise ValueError(f"{campo}: tiene que ser un número.")
    return max(minimo, min(n, maximo))


def _escalada(valor):
    if not isinstance(valor, dict):
        raise ValueError("escalada: se esperaba un objeto.")
    return {"activa": bool(valor.get("activa", True)),
            "max": _entero(valor.get("max"), DEFECTO["escalada"]["max"], 1, MAX_ESCALADAS, "escalada.max")}


def _cola(valor):
    if not isinstance(valor, dict):
        raise ValueError("cola: se esperaba un objeto.")
    return {"a_la_vez": _entero(valor.get("a_la_vez"), DEFECTO["cola"]["a_la_vez"], 1, MAX_A_LA_VEZ, "cola.a_la_vez"),
            "esperar_valle": bool(valor.get("esperar_valle", True))}


def _presupuesto(valor):
    from weave import presupuesto as _p   # aquí dentro: presupuesto importa tareas, y tareas no sabe de ajustes
    if not isinstance(valor, dict):
        raise ValueError("presupuesto: se esperaba un objeto.")
    return {"usd": _p.tope_usd(valor.get("usd")), "vueltas": _p.tope_vueltas(valor.get("vueltas"))}


def normalizar(crudo):
    """Los ajustes completos y válidos a partir de lo que haya (lo desconocido se ignora)."""
    crudo = crudo if isinstance(crudo, dict) else {}
    a = {
        "seleccion_automatica": bool(crudo.get("seleccion_automatica", True)),
        "modelo_code": modelo(crudo.get("modelo_code"), "modelo_code"),
        "modelo_chat": modelo(crudo.get("modelo_chat"), "modelo_chat"),
        "orquestador": _orquestador(crudo.get("orquestador") or {}),
        "escalada": _escalada(crudo.get("escalada") or {}),
        "presupuesto": _presupuesto(crudo.get("presupuesto") or {}),
        "cola": _cola(crudo.get("cola") or {}),
        "favoritos": _favoritos(crudo.get("favoritos") or []),
        "catalogo_diario": bool(crudo.get("catalogo_diario", True)),
        "interfaz": str(crudo.get("interfaz") or DEFECTO["interfaz"]).strip().lower(),
        "rendimiento": str(crudo.get("rendimiento") or DEFECTO["rendimiento"]).strip().lower(),
        "motor_chat": str(crudo.get("motor_chat") or DEFECTO["motor_chat"]).strip().lower(),
    }
    if a["motor_chat"] not in MOTORES_CHAT:
        raise ValueError(f"motor_chat: no conozco «{a['motor_chat']}». Valen: {', '.join(MOTORES_CHAT)}.")
    if a["rendimiento"] not in RENDIMIENTOS:
        raise ValueError(f"rendimiento: no conozco «{a['rendimiento']}». Valen: {', '.join(RENDIMIENTOS)}.")
    if a["interfaz"] not in INTERFACES:
        raise ValueError(f"interfaz: no conozco «{a['interfaz']}». Valen: {', '.join(INTERFACES)}.")
    if not a["seleccion_automatica"] and a["modelo_code"] is None:
        raise ValueError("Para apagar la selección automática, elige antes el modelo fijo de CODE.")
    return a


def leer(ruta_db=None):
    """Los ajustes guardados. Un archivo roto no tumba nada: valen los de fábrica. Si lo que no vale es
    un ajuste suelto, solo ese vuelve a fábrica: los demás (el tope de gasto, por ejemplo) se quedan."""
    try:
        crudo = json.loads(ruta(ruta_db).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return normalizar({})
    try:
        return normalizar(crudo)
    except ValueError:
        pass
    buenos = {}
    # la selección automática, al final: apagarla solo vale con un modelo fijo ya puesto
    for k in sorted((k for k in DEFECTO if k in crudo), key=lambda k: k == "seleccion_automatica"):
        try:
            normalizar(dict(buenos, **{k: crudo[k]}))
        except ValueError:
            continue
        buenos[k] = crudo[k]
    return normalizar(buenos)


def guardar(cambios, ruta_db=None):
    """Mezcla `cambios` (solo las claves conocidas) con lo guardado, valida y escribe. Devuelve el resultado."""
    if not isinstance(cambios, dict):
        raise ValueError("Se esperaba un objeto con los ajustes que cambian.")
    with _cerrojo:
        actual = leer(ruta_db)
        nuevo = dict(actual)
        for k in DEFECTO:
            if k in cambios:
                # los ajustes que son un grupo se cambian por partes: lo que no viene, se queda
                parcial = isinstance(DEFECTO[k], dict) and isinstance(cambios[k], dict)
                nuevo[k] = dict(actual[k], **cambios[k]) if parcial else cambios[k]
        nuevo = normalizar(nuevo)
        destino = ruta(ruta_db)
        destino.parent.mkdir(parents=True, exist_ok=True)
        tmp = destino.with_suffix(f".tmp{os.getpid()}")
        tmp.write_text(json.dumps(nuevo, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, destino)
    return nuevo
