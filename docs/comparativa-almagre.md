# Comparativa Almagre: Claude Opus 5.5 contra DeepSeek V4 Pro

24 de noviembre de 2026. Primera prueba de "trabajo pesado" para tener una
base antes de la semana de modo sombra. Los costes son **estimaciones** de
Weave, y cuadran exactamente con lo que estima Hermes por sesión.

## La prueba

- **Encargo:** una pelea de Ramiro Lagos de 30 a 60 s, hecha con la skill
  `sumi-e-canvas-film` en modo auto. El prompt es el mismo para los dos y está
  en `Weave-comparativa\prompt.md`, junto a la carpeta de Weave.
- **Entorno:** Hermes v0.23.4 en modo `-z`, `--reasoning high`, la skill
  cargada con `-s` e invocada con `/sumi-e-canvas-film`. Cada modelo trabaja
  en su propia carpeta con git dentro de `Weave-comparativa\`.
- **Ver las películas:** `python -m weave panel` → Comparativa.

## Números

| | Claude Opus 5.5 | DeepSeek V4 Pro |
|---|---|---|
| Coste estimado | **$10.70** | **$0.47** (+ 18 llamadas de visión gratis en Nous) |
| Tiempo | 49 min | 17 min |
| Llamadas | 56 | 40 |
| Tokens de salida | ~196,000 | ~85,000 |
| De ellos, razonamiento | ~118,000 (60 %) | ~65,000 (76 %) |
| Lectura de caché | 79 % de la entrada | 98 % de la entrada |
| Duración de la película | 50 s, 6 capítulos | 40 s, 6 capítulos |
| Verificación que hizo | barrido cada 0.25 s, 816 eventos de audio, LUFS medidos, hojas de contacto | barrido cada 0.5 s, 130 eventos de audio, capturas |

Claude costó **unas 23 veces más** y tardó casi el triple.

## Calidad (mi lectura; la nota final es del usuario en el panel)

**Claude, «Archivado»:** Ramiro contra el Doctor Beige en el Archivo Central
de Sinergia. Tiene un decorado nuevo y lleno: estanterías con carpetas
etiquetadas, archivadores, reloj, salida de emergencia y suelo de terrazo con
reflejos. La luz de la persiana cae sobre el suelo y los muebles. La pelea
tiene lenguaje de cámara (primeros planos, rótulos «¡PAF!», «COMBO x3») y unos
16 golpes al pulso del tema de Ramiro. Fallo menor: no le puso título a la
pestaña («Mi película»).

**DeepSeek, «Cuac.»:** Ramiro contra un becario de Sinergia en un pasillo
gris. Funciona de principio a fin, con tres asaltos, diálogos y tema musical.
Pero el decorado está casi vacío, el haz de luz de la persiana flota en mitad
de la pared sin ventana, y los personajes salen pequeños y lejos: la pelea
casi no se lee.

## Valoración del usuario (paquete `bugs/paquete-20261124-154509.md`)

- **Claude: 5/5.** Sigue las instrucciones, cuida el detalle al máximo, sin
  bugs visuales y con la música bien compuesta: lista para producción. Lo hizo
  sin recurrir a terceros.
- **DeepSeek: 3/5.** Música 1/10, visuales 5/10. La calidad es mucho más baja,
  pero no tiene forma de ver lo que hace. Cumplió el objetivo básico sin bugs
  visuales y no se estancó: buscó una solución válida, aunque no avisó de que
  iba a usar a un tercero (Nous) para ver.
- **Preferida:** Claude, con diferencia. A cambio, DeepSeek hizo lo pedido
  muchísimo más barato. **Considerarlo para tareas no visuales por coste.**
- **Bugs del panel:** ninguno.

## Revisión del código (pedida por el usuario: "no todo es visual")

Los dos dejaron el motor sin tocar y usaron `build.py` tal cual, como pide la
skill. Ninguno hizo commit en su carpeta.

**DeepSeek · 4 archivos, ~290 líneas · código 7/10**
- **Lo bueno:** se lee de un vistazo. Los tiempos son constantes (`TS`), la
  coreografía son fotogramas clave en datos (`R_X`, `B_X`) y cada función
  hace una cosa. Usa el motor de la forma idiomática y está comentado. Es el
  código que más fácil se mantiene de los dos.
- **De dónde sale la luz flotante:** puso la ventana en la pared izquierda
  (`x = -560`), que la cámara nunca enseña. El haz entra desde fuera de
  cuadro, uno de los "errores ya vistos" que lista la skill. El cielo que pintó
  tras esa ventana tampoco se ve nunca.
- **De dónde sale el 1/10 de la música:** el tema son 12 notas sueltas que
  suenan solo en cinco momentos. Entre los 5 y los 20 s, justo en los dos
  primeros asaltos, no hay música, solo golpes. Tampoco hay mezcla: la música
  no baja con los diálogos.
- **Detalle:** el fundido final está dos veces (`fade` y `fadeTo`).

**Claude · 4 archivos, ~870 líneas · código 8/10**
- **Lo bueno, a nivel de diseño:** hay una sola fuente de verdad. La tabla de
  golpes `PL.H` alimenta la cámara, el hit-stop, las onomatopeyas, el contador
  de combo, los destellos y los efectos de sonido; cambiar un golpe cambia
  todo a la vez. Los golpes caen en la rejilla del tema (`bt(n)` a 152 bpm),
  así que imagen y música no pueden desincronizarse. Los pasos se generan
  leyendo la propia coreografía. El silencio antes del golpe se hace filtrando
  los eventos. Los papeles usan física sin estado, con el aterrizaje resuelto
  por bisección. Además, la música baja bajo los diálogos y hay buses de
  mezcla. Todos los nombres llevan prefijo (`pl`, `ar`, `PL`, `PM`), lo que
  evita choques con el motor, que es otra regla de la skill.
- **Lo malo:** está muy compactado, con líneas de 200 a 300 caracteres y
  varias sentencias cada una, y lleno de números mágicos (posiciones como
  `-480`, `60`, `598`). `ramAt` es una cadena de unos 30 `if/else` por tramo
  de tiempo. Cuesta de leer y de tocar.
- **Rendimiento:** dibujar un cuadro llama a `ramAt` muchas veces. `begAt` lo
  llama por dentro, la cámara de pelea promedia 8 instantes y
  `soloSheets` calcula `begAt(46)` en cada cuadro. Eso cuadra con los 20–27 ms
  por cuadro que reportó; se arregla guardando en caché por cuadro.
- **Detalle:** no puso título (la pestaña dice "Mi película"); DeepSeek sí.

**En resumen:** el código de Claude es más ambicioso y está mejor
*diseñado*; el de DeepSeek es más *legible*. Para tareas no visuales (código
desde un plan, ediciones mecánicas), donde lo que manda es la legibilidad y
no ver la imagen, DeepSeek queda bien parado. Eso coincide con la tabla de
enrutado, que ya le da la clase `mecanica`.

## Lo que esto dice para Weave

- **Para trabajo creativo largo, la calidad no se parece.** La sombra de la
  clase `principal` (Sonnet 5.5) promete un 34 % de ahorro sobre Opus, pero
  que Sonnet llegue a la calidad de Opus en esto no está probado. Eso es lo
  que tiene que medir la fase 3.
- **DeepSeek sirve como borrador.** Por $0.47 dejó una película que compila,
  se mueve y suena. Una idea a probar en la fase 3: borrador con DeepSeek y
  pulido con Claude. No está medido.
- **El razonamiento pesa:** entre el 60 y el 76 % de la salida. `--reasoning
  high` tiene que ganarse su sitio por clase.
- **Bug encontrado y corregido:** las dos tareas salieron como `exploracion`
  porque Hermes mete el texto de la skill en el mensaje del usuario, y la
  skill dice «busca». Ahora el clasificador usa solo la instrucción del
  usuario (el extractor de Hermes, con uno propio de respaldo). Las dos
  sesiones se corrigieron con `python -m weave reclasificar`.
- **La skill se cargó dos veces** (`-s` y `/sumi-e-canvas-film`), lo que le
  pasó por igual a los dos. Para la próxima vez basta con una.
