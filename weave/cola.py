"""La cola de tareas (fase 4 de PLAN.md): encargos que no corren ya, sino cuando les toca.

Una tarea en cola es una tarea normal en estado `en_cola`: ya tiene modelo, presupuesto y texto,
y vive en la base, así que la cola sobrevive a un reinicio. El despachador las suelta de una en
una (ajuste `cola.a_la_vez`) y decide el orden con tres reglas:

- **Afinidad de caché.** Las tareas del mismo proyecto y el mismo modelo van seguidas: comparten
  el prefijo del prompt (reglas del proyecto y herramientas), que es lo que la caché abarata.
  Entre grupos manda la antigüedad. Para que un grupo no se cuele siempre, tras `MAX_SEGUIDAS`
  tareas suyas le toca al más antiguo.
- **Hora pico.** La cola conoce la hora UTC: en la franja pico de `precios.yaml` (tarifa doble)
  no suelta trabajo de ese proveedor; las demás tareas siguen saliendo. Se apaga con
  `cola.esperar_valle`.
- **Presupuesto.** Cada tarea lleva sus topes (weave/presupuesto.py).

La estimación previa es un rango —bajo, típico y alto—, nunca una cifra: sale de lo que costaron
las tareas ya hechas de la misma clase y modelo. Sin historial suficiente, se dice.
"""

import threading
from datetime import datetime, timedelta, timezone

from weave import ajustes as _ajustes
from weave import coste as _coste
from weave import precios as _precios
from weave import tareas as _tareas

ESTADO = "en_cola"
MAX_SEGUIDAS = 4
MIN_HISTORIAL = 3        # tareas hechas de la misma clase y modelo para atreverse a dar un rango
MAX_HISTORIAL = 300      # las más recientes
# El único proveedor con tarifa pico en precios.yaml (`deepseek_pico_utc`): es un dato de precios.
PROVEEDOR_CON_PICO = "deepseek"


def pendientes(con):
    """Las tareas en cola, de la más antigua a la más nueva."""
    return [dict(f) for f in con.execute(
        "SELECT t.*, p.nombre AS proyecto, p.ruta AS proyecto_ruta FROM tareas t JOIN proyectos p ON p.id = t.proyecto_id "
        "WHERE t.estado = ? ORDER BY t.id", (ESTADO,))]


def afinidad(t):
    """Lo que dos tareas comparten para aprovechar la caché: proyecto, proveedor y modelo."""
    return (t["proyecto_id"], t["proveedor"], t["modelo"])


def ordenar(tareas, ultima=None, seguidas=0):
    """El orden de salida. `ultima`: la afinidad de la última tarea que salió; `seguidas`: cuántas
    de esa afinidad han salido ya una tras otra."""
    grupos = {}
    for t in sorted(tareas, key=lambda t: t["id"]):
        grupos.setdefault(afinidad(t), []).append(t)
    orden = sorted(grupos, key=lambda k: grupos[k][0]["id"])
    if ultima in grupos and seguidas < MAX_SEGUIDAS:
        orden.remove(ultima)
        orden.insert(0, ultima)
    return [t for k in orden for t in grupos[k]]


def fin_del_pico(ahora=None, datos_precios=None):
    """Si ahora es hora pico, cuándo acaba (datetime UTC); si no, None."""
    ahora = (ahora or datetime.now(timezone.utc)).astimezone(timezone.utc)
    datos = datos_precios or _precios.leer()
    if not _coste.es_hora_pico(datos, ahora):
        return None
    minuto = ahora.hour * 60 + ahora.minute
    fin = next(b for a, b in _coste._franjas_pico(datos) if a <= minuto < b)
    return ahora.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(minutes=fin)


def retenida(t, ahora=None, datos_precios=None, esperar_valle=True):
    """Por qué la tarea no puede salir ahora (texto), o None si puede."""
    if not esperar_valle or t["proveedor"] != PROVEEDOR_CON_PICO:
        return None
    fin = fin_del_pico(ahora, datos_precios)
    if fin is None:
        return None
    return f"hora pico de {t['proveedor']} (tarifa doble) hasta las {fin:%H:%M} UTC"


def siguiente(tareas, ultima=None, seguidas=0, ahora=None, datos_precios=None, esperar_valle=True):
    """La tarea que toca soltar, o None si no hay ninguna que pueda salir ahora."""
    for t in ordenar(tareas, ultima, seguidas):
        if retenida(t, ahora, datos_precios, esperar_valle) is None:
            return t
    return None


# ---------- estimación previa ----------
def _percentil(ordenados, p):
    """Percentil por interpolación lineal de una lista ya ordenada (no vacía)."""
    if len(ordenados) == 1:
        return ordenados[0]
    pos = (len(ordenados) - 1) * p
    i = int(pos)
    j = min(i + 1, len(ordenados) - 1)
    return ordenados[i] + (ordenados[j] - ordenados[i]) * (pos - i)


def historial(con):
    """{(clase, modelo): [coste estimado de cada tarea hecha]} de las tareas recientes que ya
    terminaron alguna vuelta y dejaron gasto en el registro. Los chats no cuentan."""
    filas = con.execute(
        "SELECT id, clase, modelo, sesion_id, sesiones_previas FROM tareas WHERE tipo IS NULL AND vueltas > 0 "
        "AND estado NOT IN ('preparando', 'trabajando', ?) ORDER BY id DESC LIMIT ?", (ESTADO, MAX_HISTORIAL)).fetchall()
    costes = _tareas.costes(con, filas)
    out = {}
    for f in filas:
        c = costes[f["id"]]
        if c["llamadas"] and not c["sin_precio"]:
            out.setdefault((f["clase"], f["modelo"]), []).append(c["coste_usd"])
    return out


def rango(hist, clase, modelo):
    """{bajo, tipico, alto, muestras, base} de una tarea de esa clase y modelo, o None si no hay
    historial suficiente. Bajo y alto son los percentiles 25 y 90; típico, la mediana. `base`
    dice de dónde sale: la misma clase y modelo, o ese modelo en cualquier clase."""
    propias = hist.get((clase, modelo)) or []
    base = "clase y modelo"
    if len(propias) < MIN_HISTORIAL:
        propias = [c for (_, m), cs in hist.items() if m == modelo for c in cs]
        base = "modelo"
    if len(propias) < MIN_HISTORIAL:
        return None
    o = sorted(propias)
    return {"bajo": _percentil(o, 0.25), "tipico": _percentil(o, 0.5), "alto": _percentil(o, 0.9),
            "muestras": len(o), "base": base}


def estimar(con, tareas=None):
    """Lo que puede costar la cola: {bajo, tipico, alto, tareas, sin_historial, por_tarea,
    estimacion: True}. Las tareas sin historial no entran en el rango y se cuentan aparte."""
    tareas = pendientes(con) if tareas is None else tareas
    hist = historial(con)
    total = {"bajo": 0.0, "tipico": 0.0, "alto": 0.0}
    por_tarea, sin = {}, 0
    for t in tareas:
        r = rango(hist, t["clase"], t["modelo"])
        por_tarea[t["id"]] = r
        if r is None:
            sin += 1
            continue
        for k in total:
            total[k] += r[k]
    return dict(total, tareas=len(tareas), sin_historial=sin, por_tarea=por_tarea, estimacion=True)


def texto_estimacion(e):
    if not e["tareas"]:
        return "La cola está vacía."
    con_rango = e["tareas"] - e["sin_historial"]
    partes = []
    if con_rango:
        partes.append(f"{con_rango} tarea(s): entre ${e['bajo']:.2f} y ${e['alto']:.2f}, típico ${e['tipico']:.2f} "
                      "(estimación, por lo que costaron tareas parecidas)")
    if e["sin_historial"]:
        partes.append(f"{e['sin_historial']} sin historial parecido (menos de {MIN_HISTORIAL} tareas hechas con ese "
                      "modelo): no se puede estimar")
    return "; ".join(partes) + "."


# ---------- despachador ----------
class Despachador(threading.Thread):
    """Suelta las tareas de la cola cuando hay hueco. Un hilo del servidor; mira cada `cada` s."""

    def __init__(self, ejecutor, ruta_db=None, cada=3, ahora=None):
        super().__init__(daemon=True, name="weave-cola")
        self.ejecutor, self.ruta_db, self.cada = ejecutor, ruta_db, cada
        self.ahora = ahora or (lambda: datetime.now(timezone.utc))
        self.ultima, self.seguidas = None, 0
        self.fin = threading.Event()

    def trabajando(self):
        """Cuántas tareas tienen una vuelta viva ahora mismo (las de la cola y las lanzadas a mano)."""
        with self.ejecutor.cerrojo:
            hilos = list(self.ejecutor.hilos.values())
        return sum(1 for h in hilos if h.is_alive())

    def una_pasada(self):
        """Suelta las que quepan. Devuelve los ids lanzados."""
        aj = _ajustes.leer(self.ruta_db)["cola"]
        lanzadas = []
        con = _tareas.conectar(self.ruta_db)
        try:
            while not self.fin.is_set() and self.trabajando() < aj["a_la_vez"]:
                t = siguiente(pendientes(con), self.ultima, self.seguidas, self.ahora(), esperar_valle=aj["esperar_valle"])
                if t is None:
                    break
                try:
                    self.ejecutor.lanzar_de_cola(t["id"])
                except ValueError as e:   # p. ej. su presupuesto ya no da: queda visible y no bloquea la cola
                    if not _tareas.pasar(con, t["id"], ESTADO, "parada"):
                        continue   # la lanzó el usuario en ese instante: ya está trabajando, no se toca
                    _tareas.actualizar(con, t["id"], error=str(e))
                    _tareas.evento(con, t["id"], "error", f"No salió de la cola: {e}")
                    continue
                self.seguidas = self.seguidas + 1 if afinidad(t) == self.ultima else 1
                self.ultima = afinidad(t)
                lanzadas.append(t["id"])
        finally:
            con.close()
        return lanzadas

    def run(self):
        while not self.fin.wait(self.cada):
            try:
                self.una_pasada()
            except Exception as e:   # el hilo no muere por una pasada mala
                print(f"weave: la cola falló en una pasada ({type(e).__name__}: {e})")

    def parar(self):
        self.fin.set()
