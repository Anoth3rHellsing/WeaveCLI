# Banco de pruebas de Weave

El banco sirve para medir un cambio antes de dejarlo fijo: las mismas tareas,
con sus tests, hechas con varias configuraciones («brazos»). Es la fase 5 de
`PLAN.md`. El código está en `weave/banco.py`.

```
bench/
  brazos.yaml            qué configuraciones se comparan
  reglas/                textos de reglas que usa algún brazo (los pones tú)
  tareas/<id>/
    encargo.md           lo que se le pide al modelo, tal cual
    tarea.yaml           clase y comando de tests
    base/                el proyecto de partida
    verificacion/        los tests que deciden, en su ruta dentro del proyecto
  resultados/            una fila por ejecución (no se versiona)
```

## Una tarea

- `encargo.md`: el texto del encargo. Nada más: ni pistas ni la solución.
- `tarea.yaml`, claves sueltas:
  - `tests`: el comando que decide si está hecha (obligatorio).
  - `clase`: la clase del enrutado (`mecanica`, `principal`, `dificil`…). El
    informe separa los resultados por clase.
  - `tests_ocultos: si`: el modelo no ve `verificacion/` mientras trabaja.
    Por defecto sí la ve (es lo normal en «haz que pasen estos tests»).
  - `sensible: si`: la tarea solo se corre con Claude por Anthropic.
- `base/`: se copia a una carpeta temporal con su propio git. El modelo nunca
  trabaja sobre el proyecto de verdad.
- `verificacion/`: se copia encima de la copia de trabajo al acabar, antes de
  correr los tests. Si el modelo retocó esos tests, no le sirve de nada.

Las dos tareas `ejemplo-*` enseñan el formato y sirven para probar que todo
está conectado. **No cuentan**: el banco de verdad son entre 20 y 30 tareas
reales tuyas, ya resueltas. Cada una se trae con un comando:

```
python -m weave banco importar 42
```

Eso convierte la tarea #42 del cliente (tiene que haber acabado con los tests
en verde) en `bench/tareas/<proyecto>-42/`: `base/` es el proyecto en el
commit del que salió la rama, `verificacion/` los tests que la tarea añadió o
cambió, y `encargo.md` lo que pediste. Revísala antes de usarla: si el encargo
no basta para saber qué interfaz esperan los tests, complétalo. Una tarea de
un proyecto sensible no se importa (esta carpeta se versiona con Weave).

## Los brazos

`brazos.yaml` define cada brazo: `modelo` (un alias o un id de
`Instructions/precios.yaml`, o `proveedor:modelo`), `esfuerzo` y, si acaso,
`reglas` (un archivo de esta carpeta cuyo texto se antepone al encargo).
`referencia` dice contra qué brazo se compara el resto; un brazo puede
compararse con otro con `contra`.

El archivo de fábrica trae los tres brazos de la prueba de ponytail. Las
reglas de ponytail **no están en este repositorio**: copia tú su texto (el
`AGENTS.md` del repositorio oficial, en la versión que fijes) a
`bench/reglas/ponytail.md`. Mientras no exista, esos brazos se saltan. No
copies esas reglas al `AGENTS.md` de Weave hasta acabar la prueba:
contaminaría el brazo de control.

## Correr y leer

```
python -m weave banco lista                      # tareas, brazos y cuántas ejecuciones son
python -m weave banco correr --veces 6 --tope 5  # todo, 6 veces, hasta 5 dólares estimados
python -m weave banco correr --tarea ejemplo-slug --brazo control
python -m weave banco informe                    # el informe de la última corrida
```

- El orden de las ejecuciones se baraja para que la hora (la tarifa pico de
  DeepSeek, la caché) no favorezca a ningún brazo. `--semilla` lo repite.
- El gasto sale del registro de Weave (`data/weave.db`), por la sesión de
  Hermes de cada ejecución. Es una **estimación**, y solo existe si el plugin
  de Weave está cargado en Hermes. Sin él, la fila dice «sin registro de
  gasto» y no entra en las medianas.
- El informe compara por pares: para cada tarea, la mediana del brazo contra
  la mediana de su control; después, la mediana de esas razones y cuántas
  tareas salieron más baratas y más caras. Con menos de 6 ejecuciones por
  brazo y tarea lo avisa: la diferencia puede ser ruido.
- El informe no decide. Dónde quedan activas unas reglas (por clase y por
  modelo) lo decides tú con esos números delante.

Cada ejecución llama a un modelo de verdad y cuesta dinero. Empieza con una
tarea, un brazo y `--tope`.
