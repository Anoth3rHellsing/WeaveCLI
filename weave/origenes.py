"""Un origen por ámbito: el reparto de puertos del contenido (módulos y visor).

Lo que Weave sirve dentro de un iframe (un módulo, su vista previa en una rama,
la web de un proyecto o de la rama de una tarea) es código que no escribió
Weave. Si todo saliera del mismo puerto compartiría origen, y una página podría
leer los archivos de otro proyecto o manejar el iframe de al lado (y, por él,
el backend aprobado de otro módulo). Por eso cada **ámbito** escucha en su
propio puerto: otro puerto es otro origen, y de separarlos se encarga el
navegador.

    m/<id>             un módulo fusionado
    mt/<tarea>/<id>    ese módulo en la rama de una tarea (vista previa)
    v/p<N> · v/t<N>    la web de un proyecto, o de la rama de una tarea

- Los puertos salen de una franja fija, desde el puerto del cliente + 1.
- El reparto se guarda en disco: un ámbito conserva su puerto de un arranque a
  otro y, con él, su `localStorage`.
- Un puerto solo escucha mientras se usa: lo abre quien lo pide y se cierra
  tras `vida` segundos sin peticiones ni renovaciones del panel.
- Un puerto recién repartido llega marcado `limpiar`: quien lo sirve le dice al
  navegador que vacíe lo guardado en ese origen (`Clear-Site-Data`), para que
  el ámbito nuevo no herede el `localStorage` del anterior.

Este módulo no sabe de HTTP: `abrir(puerto, ambito, esperar)` devuelve algo que
escucha en ese puerto (con `usado`, `limpiar`, `al_limpiar` y `cerrar()`) o None
si está ocupado. Lo pone `weave/servidor.py`.
"""

import json
import os
import re
import threading
import time
from pathlib import Path

AMBITO = re.compile(r"m/[a-z0-9][a-z0-9-]{0,39}|mt/[1-9]\d{0,8}/[a-z0-9][a-z0-9-]{0,39}|v/[pt][1-9]\d{0,8}")
CUANTOS = 100   # puertos de la franja: del cliente + 1 al cliente + 100
VIDA = 180      # segundos sin uso tras los que un puerto se cierra (el panel renueva cada 30)
ESPERA = 2      # segundos que se espera el puerto de siempre: tras un reinicio, el cliente viejo aún lo suelta


def valido(ambito):
    return isinstance(ambito, str) and AMBITO.fullmatch(ambito) is not None


def contiene(ambito, ruta):
    """¿Esa ruta (ya sin %xx) es de ese ámbito? `/m/a` y `/m/a/…` sí; `/m/ab/…`, no."""
    raiz = "/" + ambito
    return ruta == raiz or ruta.startswith(raiz + "/")


class Origenes:
    def __init__(self, primero, abrir, archivo=None, cuantos=CUANTOS, vida=VIDA, reloj=time.monotonic):
        self.primero, self.cuantos, self.vida = int(primero), int(cuantos), vida
        self._abrir, self._reloj = abrir, reloj
        self._archivo = Path(archivo) if archivo else None
        self._candado = threading.Lock()
        self._fin = threading.Event()
        self._vivos = {}             # ámbito -> (puerto, lo que escucha)
        self._tabla = self._leer()   # ámbito -> {"puerto", "usado" (epoch), "limpiar"}: lo que se guarda

    # ---------- el reparto, en disco ----------
    def _leer(self):
        try:
            d = json.loads(self._archivo.read_text(encoding="utf-8"))
            if d["primero"] != self.primero:   # otro puerto del cliente: son otros orígenes, el reparto no vale
                return {}
            tabla, vistos = {}, set()
            for ambito, f in d["ambitos"].items():
                puerto = f.get("puerto") if isinstance(f, dict) else None
                usado = f.get("usado") if isinstance(f, dict) else None
                if (valido(ambito) and type(puerto) is int and puerto not in vistos
                        and self.primero <= puerto < self.primero + self.cuantos):
                    vistos.add(puerto)
                    tabla[ambito] = {"puerto": puerto, "limpiar": bool(f.get("limpiar")),
                                     "usado": float(usado) if isinstance(usado, (int, float)) else 0.0}
            return tabla
        except (AttributeError, OSError, ValueError, KeyError, TypeError):
            return {}   # sin archivo, o ilegible: se reparte de nuevo (y cada puerto se vacía al estrenarlo)

    def _guardar(self):
        if self._archivo is None:
            return
        try:
            self._archivo.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._archivo.with_name(self._archivo.name + ".tmp")
            tmp.write_text(json.dumps({"primero": self.primero, "ambitos": self._tabla}, indent=1), encoding="utf-8")
            os.replace(tmp, self._archivo)
        except OSError:
            pass   # sin disco el reparto dura lo que el proceso: se pierde el localStorage al reiniciar, nada más

    def _candidatos(self):
        """Puertos que se pueden dar: primero los que no son de nadie; después, los del ámbito
        que lleva más tiempo sin usarse (y que ahora no escucha)."""
        ocupados = {p for p, _ in self._vivos.values()}
        de_alguien = {f["puerto"]: f["usado"] for f in self._tabla.values()}
        franja = [p for p in range(self.primero, self.primero + self.cuantos) if p not in ocupados]
        return ([p for p in franja if p not in de_alguien]
                + sorted((p for p in franja if p in de_alguien), key=lambda p: de_alguien[p]))

    # ---------- abrir, renovar y cerrar ----------
    def puerto(self, ambito):
        """El puerto en el que escucha ese ámbito; pedirlo lo abre si hace falta y renueva su uso.
        None si no queda ninguno libre en la franja."""
        if not valido(ambito):
            raise ValueError(f"Ámbito no válido: {ambito!r} (m/<módulo>, mt/<tarea>/<módulo>, v/p<proyecto> o v/t<tarea>).")
        with self._candado:
            if ambito in self._vivos:
                puerto, srv = self._vivos[ambito]
                srv.usado = self._reloj()
                return puerto
            srv, fila = None, self._tabla.get(ambito)
            if fila:
                srv = self._abrir(fila["puerto"], ambito, ESPERA)
                if srv is None:   # su puerto lo tiene otro programa: se le da uno nuevo
                    del self._tabla[ambito]
            if srv is None:
                for puerto in self._candidatos():
                    srv = self._abrir(puerto, ambito, 0)
                    if srv is not None:
                        for otro in [a for a, f in self._tabla.items() if f["puerto"] == puerto]:
                            del self._tabla[otro]   # el puerto cambia de dueño
                        fila = self._tabla[ambito] = {"puerto": puerto, "limpiar": True}
                        break
                else:
                    self._guardar()
                    return None
            puerto = fila["puerto"]
            fila["usado"] = time.time()
            srv.usado = self._reloj()
            srv.limpiar = bool(fila.get("limpiar"))
            srv.al_limpiar = lambda: self._limpio(ambito, puerto)
            self._vivos[ambito] = (puerto, srv)
            self._guardar()
            return puerto

    def _limpio(self, ambito, puerto):
        """El navegador ya recibió la orden de vaciar ese origen: no hace falta repetirla."""
        with self._candado:
            fila = self._tabla.get(ambito)
            if fila and fila["puerto"] == puerto and fila.get("limpiar"):
                fila["limpiar"] = False
                self._guardar()

    def vivos(self):
        """Los ámbitos que escuchan ahora mismo, con su puerto."""
        with self._candado:
            return {a: p for a, (p, _) in self._vivos.items()}

    def barrer(self, todos=False):
        """Cierra los puertos que nadie usa desde hace `vida` segundos (o todos). Devuelve sus ámbitos."""
        with self._candado:
            ahora = self._reloj()
            fuera = [(a, s) for a, (_, s) in self._vivos.items() if todos or ahora - s.usado > self.vida]
            for a, _ in fuera:
                del self._vivos[a]
                if a in self._tabla:
                    self._tabla[a]["usado"] = time.time()
            if fuera:
                self._guardar()
        for _, s in fuera:   # fuera del candado: cerrar tarda, y pedir un puerto no tiene que esperar
            try:
                s.cerrar()
            except Exception:
                pass
        return [a for a, _ in fuera]

    def vigilar(self, cada=30):
        """Un hilo que barre cada `cada` segundos, hasta cerrar()."""
        def bucle():
            while not self._fin.wait(cada):
                self.barrer()
        threading.Thread(target=bucle, daemon=True, name="weave-origenes").start()

    def cerrar(self):
        self._fin.set()
        self.barrer(todos=True)
