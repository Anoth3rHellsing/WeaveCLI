# Comparativa Almagre: Claude Opus 5.5 contra DeepSeek V4 Pro

24 de noviembre de 2026. Primera prueba de "trabajo pesado" para tener una
base antes de la semana de modo sombra. Los costes son **estimaciones** de
Weave, y cuadran exactamente con lo que estima Hermes por sesión.

## La prueba

- **Encargo:** una pelea de Ramiro Lagos de 30 a 60 s, hecha con la skill
  `sumi-e-canvas-film` en modo auto. El prompt es el mismo para los dos y está
  en `E:\Weave-comparativa\prompt.md`.
- **Entorno:** Hermes v0.23.4 en modo `-z`, `--reasoning high`, la skill
  cargada con `-s` e invocada con `/sumi-e-canvas-film`. Cada modelo trabaja
  en su propia carpeta con git dentro de `E:\Weave-comparativa\`.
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
