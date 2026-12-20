# Weave — historial de notas por fecha

Notas de desarrollo movidas desde `PLAN.md` para no pagarlas en tokens al inicio de cada sesión.

### 25-11-2026, Antigravity y Gemini 4 Hydrogen (investigación)

Informe completo en `docs/antigravity-gemini.md`.

- **No se conecta Antigravity a Weave con la suscripción.**
  - La sección 6 de sus términos y su FAQ prohíben que software de terceros
    use el login de Antigravity, también envolviendo `agy -p`, `agentapi` o un
    MCP de la comunidad.
  - El riesgo es la suspensión de la cuenta de Google.
  - La vía admitida es una clave de la Gemini API.
- **Hydrogen** (`gemini-4-hydrogen`) por API: 1,50 / 7,50 USD por 1M (de pago);
  el nivel gratuito usa los datos para entrenar.
- **Prioridad del usuario**: Hydrogen para tareas sencillas y, sobre todo,
  **investigación web con Google**.
  - La búsqueda de Google solo existe en el nivel de pago: 5.000 búsquedas al mes
    incluidas y después 14 USD por 1.000.
  - Obliga a mostrar los resultados con sus sugerencias de búsqueda.
  - Hermes no la activa, así que Weave tendría que llamar él mismo a la API.
- El usuario tiene AI Pro gratis por su operador. AI Pro trae 10 USD al mes en
  créditos de Cloud para la Gemini API (con prepago de 5 USD). Esa es la forma
  admitida de aprovechar el plan. Falta confirmar que un plan de operador da
  derecho a los créditos y que cubren la búsqueda con Google.
- **Pendiente** (fase 3 o posterior, decide el usuario): clave con facturación;
  clase `investigacion`; `weave/investigar.py`; precios en `precios.yaml`;
  Hydrogen en sombra para `auxiliar` y `exploracion` en proyectos no sensibles.

### 24-11-2026, fase 0: lo que dice la documentación de Hermes

Fuentes: páginas de instalación, Windows nativo, actualización, plugins,
hooks, almacenamiento de sesiones y API server en
https://hermes-agent.nousresearch.com/docs. Varias se leyeron truncadas.

- **Windows nativo:** soportado. Instalador CLI en PowerShell:
  `iex (irm https://hermes-agent.nousresearch.com/install.ps1)`, que acepta
  `-Commit`, `-HermesHome`, `-SkipBrowser` y `-NonInteractive`. El instalador
  trae su propio `uv` y su Python (3.14). El Python 3.15 de esta máquina no se
  usa para Hermes. Los comandos de shell del agente van por Git Bash.
- **Claves:** la doc indica `%LOCALAPPDATA%\hermes\.env`, que queda fuera del
  repo, y desaconseja ponerlas en variables de usuario de Windows. Esto choca
  con la letra de `AGENTS.md` ("variables de entorno, nunca en archivos").
  **Decidido (24-11-2026):** las claves van en ese `.env`, y `AGENTS.md`
  dice ahora "fuera del repositorio".
- **Plugins:** se descubren en `~/.hermes/plugins/`, en `.hermes/plugins/`
  del proyecto o por entry point de pip. Llevan `plugin.yaml` y `__init__.py`
  con `register(ctx)`, y se activan con `hermes plugins enable <nombre>`.
- **Fase 1, menos trabajo del previsto:** el hook `post_api_request` recibe
  `model`, `response_model`, `provider`, `base_url`, `usage` y `response`.
  Además, `state.db` (SQLite de Hermes) ya guarda por sesión `input_tokens`,
  `output_tokens`, `cache_read_tokens`, `cache_write_tokens`,
  `reasoning_tokens`, `estimated_cost_usd` y `actual_cost_usd`, y tiene una
  tabla `session_model_usage`. Plan para la fase 1: usar el hook por llamada y
  cuadrar contra `state.db` antes de escribir una función de coste propia.
- **DeepSeek:** `thinking` está activo por defecto y `reasoning_effort` vale
  `high` por defecto. Se apaga con `"thinking": {"type": "disabled"}` o con
  `reasoning_effort: "none"`. `usage` trae `prompt_cache_hit_tokens`,
  `prompt_cache_miss_tokens` y `completion_tokens_details.reasoning_tokens`.
  `GET /user/balance` devuelve `balance_infos[].total_balance`, que es texto.
- **YAML sin dependencias:** `precios.yaml` usa un subconjunto plano que lee
  `weave/precios.py`. Si algún día hace falta YAML completo, hay que preguntar
  antes de añadir PyYAML.
- **Esquema `runs` (fase 1):** separar `tokens_cache_escr` en 5 min y 1 h, y
  añadir `sesion_id` y `version_hermes`.

### 24-11-2026, fase 0: llamadas de prueba

- **Los plugins de proyecto no sirven.** Las sesiones corren dentro del
  gateway de Hermes, que no carga `./.hermes/plugins` (lo dice su log). El
  plugin de Weave tiene que ser de usuario: el código vive en `weave/sonda/` y
  hay un enlace (junction) en `%LOCALAPPDATA%\hermes\plugins\weave-sonda`,
  activado en `plugins.enabled` de su `config.yaml`. Copia previa:
  `config.yaml.antes-weave`. Para quitarlo, borrar el enlace y esa línea.
  Hoy la sonda registra **todas** las llamadas de Hermes, no solo las de Weave.
- **Lo que llega en `post_api_request`:** `usage` = `input_tokens`,
  `output_tokens`, `cache_read_tokens`, `cache_write_tokens`,
  `cache_write_by_ttl`, `reasoning_tokens`, `prompt_tokens`, `total_tokens`.
  Además `model`, `response_model`, `provider`, `base_url`, `api_mode`,
  `api_duration`, `finish_reason`, `session_id`, `task_id`, `turn_id` y
  `api_request_id`. No trae coste. Para DeepSeek, Hermes usa
  `https://api.deepseek.com/v1`.
- **El coste de Hermes cuadra con `precios.yaml`** en las tres llamadas, al
  dólar con 9 decimales (`test_cuadra_con_hermes_en_llamadas_reales`). Hermes
  ya estima el coste por su cuenta (`--usage-file`, `estimated_cost_usd`). En
  la fase 1, Weave puede guardar las dos cifras y avisar si divergen.
- **Prefijo fijo de unos 11,600 a 15,500 tokens** por llamada (herramientas
  más system prompt), incluso para una pregunta trivial. La segunda llamada a
  Haiku leyó 15,521 tokens de caché y costó 12 veces menos que la primera. El
  principio 1 (prefijo estable) es real y se puede medir.
- **Ojo (ya resuelto):** el modelo por defecto de Hermes era `anthropic/claude-opus-4.6`
  ($5/$25), más caro que Opus 5.5 ($4/$20) y más viejo. Si se usa `hermes` a
  secas, conviene cambiarlo (`model.default` en `config.yaml`). **Hecho:**
  ahora es `claude-opus-5-5`.

### 24-11-2026, fase 1

- **Instalación del plugin:** enlace (junction)
  `%LOCALAPPDATA%\hermes\plugins\weave-registro` → `weave\hermes_plugin` de este repo,
  activado con `hermes plugins enable weave-registro`, que lo recarga en el
  gateway sin reiniciarlo. La sonda de la fase 0 ya no existe; su línea salió
  de `plugins.enabled`.
- **Registra todas las llamadas de Hermes**, de cualquier carpeta. El
  proyecto es el nombre de la raíz git de la sesión (o de su `cwd`), sacado
  del `state.db` de Hermes.
- **Marca `sensible`:** un archivo `.weave-sensible` en la raíz del
  proyecto. En esta fase solo se registra; el bloqueo de DeepSeek llega en la
  fase 3.
- **`clase_tarea`** vale `sin_clasificar` hasta que llegue el clasificador
  (fase 2).
- **Cuadre contra Hermes:** `python -m weave cuadre` compara el coste por
  sesión con el `estimated_cost_usd` del `state.db`. En la prueba en vivo
  cuadraron 2 de 2. No se capturan las llamadas auxiliares
  (`post_auxiliary_call`: títulos, compresión y similares), que Hermes sí
  suma. Si el cuadre empieza a fallar, la causa más probable es esa.
- **No sabe de festivos chinos:** esos días la hora pico se cobra doble en
  la estimación, que entonces sobreestima.
- **Saldo de DeepSeek bajo** el 24-11-2026: da para pruebas. El modo
  sombra no gasta DeepSeek (solo anota), pero el cuadre de la fase 1 sí
  necesita trabajo real con DeepSeek.

### 24-11-2026, fase 2

- **Cómo se clasifica:** `pre_llm_call` (una vez por turno) clasifica el
  mensaje del usuario y guarda la clase en memoria por `turn_id`. Cada
  `post_api_request` de ese turno la recoge. Comprobado en vivo: los
  `turn_id` de los dos hooks coinciden. El hook devuelve siempre `None`: si
  devolviera texto, Hermes lo metería en el prompt y rompería la caché.
- **Las llamadas auxiliares** (`post_auxiliary_call`: títulos, compresión,
  etc.) ahora también se registran, como clase `auxiliar` y con `tarea_aux`.
  Con esto se cierra el hueco del cuadre contra Hermes.
- **Columnas nuevas** en `runs`: `turno_id`, `tarea_aux`, `motivo_clase` (la
  palabra clave que decidió) y `coste_sombra`. `conectar()` migra sola una
  base de la fase 1.
- **Si se reinicia el gateway a mitad de un turno**, las llamadas que quedan
  de ese turno salen `sin_clasificar` y no entran en el informe.
- **El informe es una cota, y puede salir negativo.** Reprecia los mismos
  tokens con el modelo sombra; no sabe si ese modelo habría necesitado más
  turnos o reintentos. En la primera prueba en vivo, una tarea `mecanica`
  hecha con Haiku habría costado **más** en DeepSeek V4 Pro ($0.0103 contra
  $0.0019): Haiku con caché es más barato que V4 Pro sin ella. Escribir en la
  caché de Claude se reprecia como entrada en DeepSeek, que no cobra por
  escribir pero tampoco tendría ese prefijo guardado la primera vez.
- **Lo que más pesará probablemente:** `principal` tiene como sombra Sonnet
  5.5, y el modelo por defecto es Opus 5.5. Eso es la mitad del precio en
  cada turno normal, siempre que Sonnet baste. Esa duda es justo la que
  resuelve la fase 3 con los tests.
- **Revisar las palabras clave a mitad de semana:** `python -m weave sombra`
  enseña qué clases salen. Si casi todo cae en `principal`, el clasificador
  no está diciendo nada.

### 24-11-2026, prueba con DeepSeek (4 tareas en una copia aislada)

- **Dónde:** un clon del repo en el scratchpad (proyecto `weave-pruebas`),
  porque con `-z` Hermes aprueba solo cualquier acción. En el informe sombra
  hay que quitarlo con `--excluir weave-pruebas`.
- **Cuadre:** contra Hermes, 8 de 8 sesiones exactas; contra el saldo de
  DeepSeek, +1.6 %. DeepSeek tarda unos minutos en descontar, así que `saldo`
  compara contra la primera lectura después de la última recarga, no contra
  la lectura anterior.
- **Subagentes:** `delegate_task` crea una sesión hija con su propio
  `pre_llm_call`. Se registra y se clasifica aparte, con el proyecto de su
  `cwd`, y `sesion_madre` la enlaza con quien la lanzó. En el informe, sus
  llamadas suman en su clase, pero no cuentan como tarea aparte.
- **V4 Pro revisó el código de Weave y encontró 4 fallos reales:**
  `cache_write_by_ttl` como dict, ids con prefijo en el enrutador, verbos
  conjugados que el clasificador no reconocía, y la falta de alternativa si un
  modelo no tiene precio de hora pico. Los tres primeros están corregidos y
  probados. El cuarto ya lo cubre `test_deepseek_pico_es_el_doble_del_valle`,
  que exige esos precios en la tabla.
- **Palabras clave con `*`** para las terminaciones ("fall*" casa con
  "fallará").
- **`--reasoning medium` en DeepSeek se convierte en `high`** (la tabla de
  DeepSeek no tiene `medium`). En la tarea `dificil`, 17,000 de los 20,000
  tokens de salida fueron razonamiento. Para la fase 3: `low` o `high`, no
  `medium`.
- **Dato para la fase 3, no para ahora:** la tarea `dificil` costó $0.063 en
  V4 Pro; la sombra (Opus 5.5 high) habría costado $0.56, nueve veces más. Con
  DeepSeek como modelo real, la sombra sale más cara en casi todas las clases.
  La tabla de partida solo ahorra frente a un uso normal con Opus. Es un
  único caso.

### 24-11-2026, comparativa Almagre (Claude contra DeepSeek)

- **Prueba:** la misma escena (pelea de Ramiro, 30–60 s) con la skill
  `sumi-e-canvas-film` en modo auto, cargada en Hermes con `-s`. La skill está
  enlazada (junction) en `%LOCALAPPDATA%\hermes\skills\creative\`. Las carpetas
  van en `Weave-comparativa\almagre-claude` y `...\almagre-deepseek`, junto a la carpeta de Weave, cada
  una con su propio git. El prompt está en `Weave-comparativa\prompt.md`.
- **Hallazgo de privacidad:** con DeepSeek, que no tiene visión, Hermes mandó
  las capturas de verificación a **`nous/welcome`** (portal de Nous) como
  llamadas auxiliares `vision`: 18 llamadas. Es un tercer proveedor que nadie
  eligió. **Para la fase 3:** la marca `sensible` tiene que cubrir también los
  proveedores auxiliares de Hermes, no solo el modelo principal. Weave ya los
  registra, aunque "sin precio".
- **Decidido con el usuario (24-11-2026):** Nous está bien para proyectos
  normales (gratis); los sensibles, por Claude. No hace falta tocar Hermes:
  la visión en `auto` usa primero el modelo principal (comprobado:
  `almagre-claude` hizo 0 llamadas a Nous). Basta con que un proyecto sensible
  lleve Claude como principal, que es la regla de la fase 3, y con no fijar
  `auxiliary.vision.provider`. Mientras no exista el bloqueo, Weave avisa de
  **fugas** (`sensible = 1` y proveedor distinto de Anthropic) en el panel y
  en `python -m weave hoy`.
- **Resultado** (detalle en `docs/comparativa-almagre.md`): Claude $10.70 y
  49 min; DeepSeek $0.47 y 17 min. La de Claude es mucho mejor. Esta es la
  base para la semana de comparativa.
- **Valoración del usuario:** Claude 5/5, DeepSeek 3/5 (música 1/10,
  visuales 5/10). Código, según mi revisión: Claude 8/10 (mejor diseño, poco
  legible), DeepSeek 7/10 (muy legible, poco ambicioso). **Para la fase 3:**
  las tareas visuales o creativas, a Claude; las no visuales, a DeepSeek por
  coste, como ya hace la clase `mecanica`. Una tarea "que se ve" podría
  necesitar su propia clase.
- **Bug del clasificador corregido:** con `/skill`, Hermes mete el texto de
  la skill en `user_message`. Ahora se clasifica solo la instrucción del
  usuario. `python -m weave reclasificar PROYECTO CLASE` corrige a mano lo ya
  registrado.
- **Panel adelantado:** a petición del usuario, una versión mínima del panel
  de la fase 6 (`python -m weave panel`) para probar con interfaz. Sin canvas
  ni tutorial, que siguen en la fase 6.

### 25-11-2026, lista de tareas: búsqueda, archivo y animación

- Barra lateral con buscador (título o proyecto, tecla `f`), filtro por proyecto
  y vista de archivo `[a] archivo`. Cada tarea tiene `[a]` (archivar) y en el
  archivo `[r]` (sacar). Entrada escalonada, barra de acento y salida animada
  (respeta `prefers-reduced-motion`).
- API: `GET /api/tareas?q=&proyecto=&archivadas=1`, `POST /api/tareas/<id>/archivar`.
  Columna nueva `tareas.archivada` (migra sola).
- Limpieza: las archivadas de más de 60 días se borran de la base (tarea y
  eventos) al arrancar y, como mucho una vez por hora, al pedir la lista. Se
  conservan las archivadas con rama sin fusionar. El gasto no se toca.
  Tests: `tests/test_archivo.py`. **Sin probar:** pantallas táctiles.

### 25-11-2026, vista code: cuando el agente pregunta, se lee la pregunta

- Caso real (tarea 15, una mejora del núcleo): el agente acabó la vuelta con
  tres preguntas y sin tocar nada. La vista code decía «LISTA PARA REVISAR»
  (diff +0 -0, con merge) y de las preguntas solo se veía la última línea,
  «Contéstame a 1 y 2 y sigo»: el registro de salida enseña una línea por
  mensaje y nada más lo mostraba entero.
- Ahora, si la vuelta acaba sin cambios en la rama, no sale el aviso de
  revisión: el editor enseña el mensaje entero («EDITOR :: mensaje del
  agente»), el estado dice «ESPERA TU RESPUESTA» y el merge queda apagado.
  Con cambios, el aviso sigue igual y gana `[L] leer el mensaje del agente`
  (avisa si pregunta algo). El registro dice cuántas líneas más tiene cada
  mensaje.
- De paso: Hermes manda el texto por trozos y a veces pierde saltos de línea
  entre ellos («…de Code.2. **Proyecto…»). El evento `fin` trae el mensaje
  bien formado: chat y code pintan ese cuando coincide. En la base los
  trozos siguen como llegaron. Tests: `tests/test_mensajes_panel.py` (node).
  **Sin probar:** `[L]` en una tarea real con cambios (no había ninguna).

### 26-11-2026, GitHub: versiones, actualizaciones, Workshop y proyectos con remoto

Pedido del usuario: no depender de ramas locales, detectar actualizaciones del
cliente y tener una tienda de módulos y skills.

- **Todo por git, sin API ni tokens** (`weave/github.py`). Las credenciales
  las pone el gestor de git del sistema; Weave no las lee. Las órdenes de red
  nunca preguntan (fallan si haría falta una contraseña) y solo se aceptan
  `dueño/nombre` o URLs https de GitHub. Sirve con repos privados si el
  equipo tiene acceso, y con públicos sin cuenta.
- **Versiones** (`weave/version.py`, `instalar/publicar.py`): cada release
  es una etiqueta `vX.Y.Z`. Publicar pasa los tests, revisa **todo el
  historial** con las reglas del paquete (claves del `.env`, formas de clave,
  nombres de secreto), pone la versión, arma el paquete, etiqueta, sube y crea
  la release con el ZIP (`gh`).
- **Actualizaciones** (`weave/actualizar.py`): el cliente mira las etiquetas
  cada 6 h, sin bloquear nada, y avisa arriba y en UPGRADES. Actualizar
  fusiona la última etiqueta en `main`: avance directo, o merge si la copia
  tiene mejoras propias; si choca, se deshace. Nunca con tareas trabajando,
  cambios sueltos o fuera de `main`. Después reinicia cliente y gateway.
  - Una copia instalada desde el paquete no comparte historial con el repo:
    no se puede actualizar sola y lo dice. Pendiente: que el instalador clone
    cuando haya acceso.
- **Workshop** (`weave/workshop.py`): el repo lleva `workshop.json` y
  `modulos/<id>` y `skills/<id>`. El cliente guarda una copia en
  `data/workshop` y la refresca por detrás. Instalar un módulo lo copia al
  proyecto de módulos con un commit; su backend sigue sin correr hasta que el
  usuario lo aprueba y sus tests no se ejecutan al instalar. Una skill va a
  `<hermes>/skills/workshop/<id>`; una que el usuario ya tenía no se toca.
  Ids validados, sin enlaces simbólicos, con topes de tamaño.
  - La tienda (UPGRADES → workshop, `[k]`) pide confirmación para todo. Su
    música es una bossa propia con WebAudio (no es la de ninguna otra tienda).
  - Publicados para empezar: el Laboratorio MT5 1.1.1 y la skill
    `sumi-e-canvas-film`.
- **Proyectos con GitHub**: alta clonando, `[↓] traer` (solo avance directo)
  y `[↑] subir` (nunca forzado), siempre a petición del usuario. La URL del
  remoto no sale por la API: puede llevar credenciales.
- Medido de paso: una vez, clonar 65 archivos en `data/` tardó minutos; al
  repetir, 7 s (2 s en la carpeta temporal). Crear archivos en el `data/` de la instalación
  (otra unidad) es más lento que en la unidad del sistema. Por eso la tienda no espera a la red al abrirse.
- **Sin probar:** actualizar de verdad un cliente desde GitHub (solo con
  repos locales en los tests), oír la música, y todo esto en macOS.

### 26-11-2026, guardián de arranque: modo seguro, rescate y post mortem

Pedido del usuario: que una actualización (de un módulo o del núcleo) no pueda
dejar la app sin arrancar, y que lo dañado se aparte en vez de borrarse.

- **`guardian.py`** (raíz del repo, sin importar nada de `weave/`, solo
  librería estándar): arranca el cliente y espera a que conteste por HTTP.
  Cuando contesta, apunta ese commit como el último que funcionó
  (`data/guardian.json`). Si no arranca, por orden:
  1. módulos congelados (`WEAVE_MODULOS_CONGELADOS=todos`);
  2. si SQLite dice que `data/weave.db` está dañada, la mueve a un post
     mortem y prueba otra vez;
  3. copia de rescate en `~/.weave/rescate/<commit o versión>`: el último
     commit que funcionó (`git archive`, sin red) o la última versión de
     GitHub. Su `data/` es un enlace a la de siempre (unión de carpetas en
     Windows) y arranca con `WEAVE_REPARAR=<instalación rota>`.
  También congela los módulos si el cliente se cae 3 veces en 10 minutos.
  Nunca toca los cambios sin commit por su cuenta: en un equipo de desarrollo
  eso sería llevarse el trabajo a medias.
- **Qué módulo fue** (`weave/salud.py`): cada llamada a un backend deja una
  marca mientras dura. Si el cliente muere con una puesta, a la segunda vez el
  módulo vuelve a su versión anterior (cada instalación es un commit del
  proyecto de módulos) y la que fallaba queda en un post mortem. Sin versión
  anterior, o con cambios a medias del usuario en esa carpeta, se congela.
- **Post mortem**: ZIP en `data/postmortem/` con lo apartado y un manifiesto
  (qué era, por qué, la traza y cómo devolverlo). El original solo se quita
  si el ZIP se lee entero. Desde `[7] salud` se analiza con una sesión, que
  lo vuelve a implementar en una rama, o se devuelve a su sitio sin pisar.
- **Reparación**: en modo rescate el panel abre sola, a los 20 s y con tiempo
  para cancelar, una tarea sobre la instalación rota con el diagnóstico
  dentro (motivo, traza, commits desde el último bueno, cambios sueltos).
  Trabaja en una rama, con tests y con el merge del usuario. Al reiniciar, el
  guardián prueba otra vez la instalación de verdad.
- Lanzadores de Windows y macOS, `weave reiniciar` y `weave app` arrancan
  por el guardián. Tests: `tests/test_guardian.py` (un Weave de mentira que
  se rompe de seis formas) y `tests/test_salud.py`.
- Ensayado con el Weave real: una copia clonada, rota con un commit con error
  de sintaxis, arrancó desde la copia de rescate con sus datos y apuntando a
  la instalación rota.
- **Sin probar:** la sesión de reparación con un modelo de verdad, un módulo
  real que mate el proceso, un backend que se queda colgado sin matar al
  cliente (no se detecta) y todo esto en macOS (el enlace de `data/` ahí es
  un enlace simbólico).

### 26-11-2026, ajustes: buscar actualizaciones a mano

- Vista nueva `[,] ajustes` (también en la barra lateral). Enseña la versión
  instalada, la última publicada y cuándo se miró por última vez, con un
  botón que pregunta a GitHub en el momento en vez de esperar las 6 horas y,
  si hay versión nueva, otro para ponerla. Reúne además los dos interruptores
  de sonido que ya existían (arranque de UPGRADES y música de la tienda).
- No hay API nueva: usa `/api/actualizacion?forzar=1` y `/api/actualizar`.
  Tests: `tests/test_ajustes_panel.py` (node).

### 26-11-2026, CINE: la cuarta sección, para la skill sumi-e-canvas-film

Pedido del usuario: un sitio propio para hacer películas, con su chat y sus
ramas, vista previa, guion, títulos y miniaturas, y un fondo distinto.

- No es un módulo de `Weave-modulos`: un módulo vive aislado y no puede
  lanzar tareas. Es una sección del cliente, como CHAT, CODE y UPGRADES.
- **Proyecto de películas** (`weave/cine.py`): una carpeta con la marca
  `.weave-cine` (por defecto `Weave-peliculas`, junto a Weave; se crea con la
  primera película). Sus tareas viven en la sección `cine` y no salen en CODE.
- **Tiquete de producción**: el formulario del cliente lleva los campos del
  tiquete de la skill (modo control/auto/asistido, idea, sagrado, no quiero,
  personajes, lugares, bloques) y se convierte en el bloque `# TIQUETE` con su
  mismo formato. La sesión de Hermes arranca con `-s sumi-e-canvas-film`, una
  sola vez; el encargo no usa `/sumi-e-canvas-film` para no cargarla dos veces.
- **Estudio**: la película de la rama (o de la filmoteca) en pantalla, servida
  por el visor (`/v/t<id>/…`). El puente que Weave inyecta contesta la ficha
  (`FILM.DUR`, `FILM.CHAPTERS`), salta a un segundo y devuelve el fotograma
  (`__seek` y el lienzo, en el modo `?t=` de la skill). Con eso hay capítulos,
  barra de tiempos y **miniaturas** compuestas en el cliente (1280×720 o
  720×1280, con el título en tres estilos), guardadas en `data/cine/`.
  **Títulos**: una llamada corta a un modelo barato.
- **Filmoteca**: las películas que hay en `main` del proyecto y las que se
  traen de fuera (`peliculas/*.html`, con su commit).
- **Fondo propio**: papel oscuro, aguadas de tinta, un sol de almagre, una
  pincelada que cruza, los bordes de un rollo con perforaciones, cuenta atrás
  3-2-1 al entrar y código de tiempo. Respeta «reducir movimiento».
- Probado con «Vive y deja arder» (3,2 MB): entra en la filmoteca, carga en
  el estudio, salen sus 19 capítulos y su duración (12:10), salta al capítulo
  y saca la miniatura con título.
- De paso: `data/weave-chat` estaba dentro del repo de Weave y el `git status`
  de Hermes dejó un `index.lock` huérfano en `main` (16:17). La carpeta del
  chat es ahora su propio repo vacío.
- **Sin probar:** una película nueva hecha de principio a fin por un agente
  desde el tiquete (es una tarea larga y cara), los títulos con el modelo
  real, una película vertical y todo en macOS. En `E:` crear el proyecto y
  traer la película tardó más de dos minutos (el disco).

### 20-12-2026, QA, todos los proveedores de Hermes, catálogo diario, orquestador y ajustes (adelantado por el usuario)

Pedido directo del usuario, fuera de la fase activa (la 2 sigue abierta: nada
de esto cambia qué anota la sombra). Rama `claude/zen-cray-a09683`.

- **Proveedores.** `Instructions/proveedores.yaml` lista los 47 que Hermes
  admite con `--provider` (nombre de la variable de clave, nunca la clave).
  `weave/proveedores.py` valida proveedor y modelo antes de que lleguen a la
  línea de comandos de Hermes. Un modelo de fuera de `precios.yaml` se
  escribe `proveedor:modelo`.
- **Sensible = solo Anthropic.** Antes se comparaba con "deepseek"; con 47
  proveedores eso dejaba salir un proyecto sensible por cualquier otro. Ahora
  es una lista de permitidos (`PROVEEDORES_SENSIBLES`) y la pasan la tabla, el
  modelo fijo, la elección a mano, el chat, la entrevista de módulos, los
  títulos de cine, el director y cada paso del orquestador.
- **Catálogo diario** (`weave/catalogo.py`): OpenRouter (su API pública de
  modelos) y models.dev, una vez al día, en `data/catalogo/`. De ahí salen los
  gratuitos de OpenRouter, que se pueden usar tal cual, y el precio de lo que
  no está en `precios.yaml` (se etiqueta como estimación del catálogo).
  **Cambia una regla del proyecto:** los precios ya no salen solo de
  `precios.yaml`. Los de Claude y DeepSeek siguen saliendo de ahí.
- **Ajustes** (`data/ajustes.json`): la selección automática se puede apagar
  (manda el modelo fijo de CODE); modelo del chat; favoritos; interfaz.
- **Orquestador** (`weave/orquestador.py`): un director devuelve un bloque
  `weave-plan` con pasos y cada paso lo ejecuta, sin preguntar, el modelo del
  miembro del equipo que le toca. Tests una vez, al final. Si el director no
  deja plan, queda como una vuelta normal.
- **Cliente:** pestaña AJUSTES, botón de modelo en el prompt (`/modelo`,
  `/orquestar`, `/interfaz`), color por modelo (el del proveedor con un matiz
  por modelo; en OpenRouter manda la casa del modelo) y dos interfaces: «Open
  Coded» (la de siempre) y «Clean» (sin olas, marcos ni fondos animados;
  colores suaves). Con la ventana oculta no se anima nada y se pregunta al
  servidor cada 6-30 s.
- **QA y seguridad, lo arreglado:** el guardián ya no da por bueno el arranque
  cuando contesta otro cliente viejo; rutas con espacios o tildes en las URI
  de SQLite; nombres con tildes en `git status`; el `.env` de Hermes en macOS;
  XSS desde la ficha de una película; el visor ya no sirve `.git` ni archivos
  con pinta de secreto; los tests de un módulo de la tienda no se ejecutan
  solos; la aprobación de un backend cubre todos sus `.py`; la barrera cierra
  `send-pack`, `-C`, `--git-dir`, alias y escrituras en `.git`; el panel no se
  deja enmarcar por otra web; `/peli` va en un sandbox sin origen;
  `salud.restaurar` no escribe fuera de la instalación; los mensajes de git se
  leen en inglés aunque el sistema esté en otro idioma. El coste de la lista
  de tareas sale de una consulta por lote (antes, una por tarea cada 1,2 s).
- **Riesgo que queda (el más serio):** todos los módulos y las webs del visor
  comparten un mismo origen (puerto del cliente + 1). El frontend de un módulo
  malicioso o una web de un proyecto puede leer archivos no secretos de otros
  proyectos por `/v/pN/…` y hablar con el backend aprobado de otro módulo.
  La solución es un origen (puerto) por módulo y por proyecto; es un cambio de
  diseño y no está hecho.
- **Sin probar:** nada de esto con el Hermes real (solo con `hermes_falso.py`),
  ni en Windows ni en macOS; un proveedor de verdad distinto de Anthropic y
  DeepSeek; que cada modelo gratuito de OpenRouter admita de verdad las
  herramientas que dice el catálogo; la captura de coste del plugin con
  modelos de OpenRouter (depende de qué nombre de modelo devuelva Hermes).
- **Pendiente:** el origen por módulo; `leer_archivo` lee el archivo entero
  aunque enseñe un trozo; `modulos.listar()` vuelve a calcular hashes cada 4 s.
- Dependencia de Hermes, medida: el bucle de agente, las herramientas, las
  sesiones (`--resume`), las skills, la compresión de contexto y los 47
  proveedores son de Hermes; de Weave son el enrutado, las ramas, los tests,
  el registro de coste, la barrera y el cliente. Llamar a las API sin Hermes
  solo es barato para el CHAT (ya va sin herramientas); para CODE habría que
  reescribir el agente. Recomendación: no independizarse; como mucho, una vía
  directa opcional para el chat y el director del orquestador.

### 20-12-2026, orquestador: el revisor (pedido del usuario)

- Idea tomada de NOCA (NVIDIA), que separa planificador, ejecutor y evaluador;
  de su código no se ha incluido nada. Tras el último paso, el modelo director
  abre una sesión nueva como revisor: no cambia archivos, mira la rama y deja
  un bloque `weave-revision` con `cumple`, `motivo` y, si falta algo, hasta 3
  correcciones repartidas por clave. Se hacen como los pasos y después van los
  tests. Una sola ronda: no hay segunda revisión.
- Cuesta una vuelta más del director por tarea orquestada. Viene encendido y
  se apaga en AJUSTES (`orquestador.revisor`).
- En el registro de la tarea queda una línea del pedido de revisión, no el
  pedido entero: quien corrige recibe la conversación en su relevo y no debe
  leer ahí «no cambies ningún archivo». Tras la revisión, el siguiente mensaje
  del usuario abre sesión nueva por la misma razón.
- Si el revisor no deja veredicto, se dice y los tests se corren igual; si su
  vuelta falla, el trabajo de los pasos queda guardado y se indica `[T]`.
- **Sin probar:** con un modelo real (solo con `hermes_falso.py`): que el
  revisor respete el formato y no pida mejoras que el encargo no pide.

### 20-12-2026, fase 3: enrutado real y escalada por tests (adelantada por el usuario)

El usuario pidió seguir con todas las fases sin esperar a la semana en sombra
de la fase 2, que sigue abierta y solo puede hacerla él. La fase 3 queda
escrita y probada con el Hermes falso; no se ha medido con modelos de verdad.

- **Frontera de tarea.** El cliente ya enrutaba al crear la tarea; ahora hay
  un test que lo fija: un mensaje de otra clase dentro de una tarea no cambia
  de modelo ni de sesión. El plugin dentro de Hermes sigue solo anotando la
  elección sombra: ahí el modelo lo pone quien lanzó Hermes.
- **Escalada por tests.** Tras una vuelta, Weave corre los tests. En rojo, le
  pide el arreglo al mismo modelo una vez (como antes). Si siguen en rojo,
  escala: el intento nuevo abre sesión con el relevo (encargo entero y lo
  hecho) más el registro del fallo. Como mucho `escalada.max` veces por
  mensaje del usuario (2 de fábrica, tope 4). Solo en tareas cuyo modelo
  eligió Weave: con modelo a mano, fijo de ajustes, `/escalar` u orquestador,
  no se cambia solo.
- **Dos ejes.** `eje_de_escalada` mira los eventos del intento: sin
  herramientas, sin haber mirado ningún archivo o sin haber corrido los tests
  → sube el esfuerzo con el mismo modelo; si hizo todo eso y falló → modelo
  siguiente de la escalera con el mismo esfuerzo. Con el esfuerzo en `high`
  el eje esfuerzo ya no da más y cambia de modelo; en el último peldaño queda
  subir el esfuerzo; con todo arriba, para y avisa. Fable nunca entra solo.
  Es una heurística sobre nombres de herramientas de Hermes (`read_file`,
  `search_files`, `terminal`): **no verificada** con un modelo real.
- **`escalada_de`.** Tabla nueva `intentos` (un modelo con un esfuerzo en una
  tarea hasta que corren los tests; vale su último resultado). El intento
  nuevo apunta al que falló. En `runs`, las llamadas de la sesión nueva
  apuntan a la última llamada de la sesión anterior, y `runs.tests_ok` se
  rellena con el primer resultado de tests posterior a cada llamada.
- **Tasa de éxito.** (éxitos + 1) / (intentos + 2) por (clase, modelo,
  esfuerzo). No cuentan chats ni tareas orquestadas (sus tests son de varios
  modelos). De momento **solo se informa**: la tabla de enrutado no se
  corrige sola con ella; con menos de 5 intentos el informe lo marca.
- **DeepSeek.** Weave fija `--reasoning` en cada llamada (`none` apaga el
  razonamiento). Lo que Hermes manda a DeepSeek con ese valor no se ha visto
  (el hook no trae la petición); la prueba de la fase 0 dio 0 tokens de
  razonamiento con `none`. Las llamadas auxiliares de Hermes (títulos,
  compresión) no pasan por Weave: su razonamiento lo decide el `config.yaml`
  de Hermes. **Pendiente del usuario:** mirarlo ahí si usa DeepSeek de
  auxiliar.
- "Hecho cuando: el gasto semanal baja respecto a la fase 2" no se puede
  comprobar sin la línea base de la fase 2.

### 20-12-2026, fase 4: presupuestos, cola, horarios y tablero (adelantada por el usuario)

Todo probado con el Hermes falso y con relojes de mentira; nada con modelos
de verdad ni con el `hermes cron` o el `hermes kanban` reales.

- **Presupuesto.** Cada tarea puede llevar un tope en dólares y otro de
  vueltas (`/presupuesto 5`, `/presupuesto vueltas 30`, `/presupuesto no`; de
  fábrica, en ajustes; el chat no lleva). Se mira antes de cada vuelta y, el
  de dólares, cada 5 segundos durante la vuelta: al llegar, la tarea queda
  parada con un mensaje que dice cuánto lleva y cómo subir el tope. No sigue
  sola: es el «para y pregunta». Las llamadas sin precio cuentan cero, por eso
  existe también el tope de vueltas.
- **Cola.** Una tarea se encola con `/cola <encargo>` y sale cuando le toca
  (`cola.a_la_vez`, 1 de fábrica). Orden: primero las del mismo (proyecto,
  proveedor, modelo) que la última que salió, hasta 4 seguidas para que nadie
  se quede esperando siempre; después, por antigüedad. «Mismas herramientas»
  se aproxima con el modelo: Weave no sabe qué herramientas usará una tarea
  antes de lanzarla.
- **Hora pico.** Con `cola.esperar_valle` (encendido de fábrica), el trabajo
  de DeepSeek en cola espera a que acabe la franja de `precios.yaml`; lo de
  otros proveedores sigue saliendo. Una tarea lanzada a mano no se retiene:
  el cliente solo avisa de la tarifa doble.
- **Estimación.** Rango por tarea con los percentiles 25, 50 y 90 del coste
  de las tareas ya hechas de la misma clase y modelo (si no hay tres, del
  mismo modelo; si tampoco, «sin historial»). La de la cola es la suma.
  Siempre etiquetada como estimación; nunca una sola cifra.
- **Horarios.** `Instructions/horarios.yaml` lista jobs (modelo, esfuerzo,
  cron, prompt, carpeta). `python -m weave horarios` enseña los comandos y
  `--aplicar` los ejecuta: `hermes cron create` para los nuevos, `cron edit`
  para los que ya existen y `cron remove` para los `weave-*` que ya no están
  en el archivo. Avisa si un cron de DeepSeek cae en hora pico (necesita
  `zoneinfo`; sin él, no avisa y lo dice) y se niega a mandar una carpeta
  sensible fuera de Anthropic. La sintaxis de `hermes cron` sale de su
  documentación (leída el 20-12-2026): **el usuario tiene que probar
  `--aplicar` en su equipo.** Sigue pendiente saber si el plugin registra el
  gasto de los jobs de cron.
- **Tablero.** `/tablero` lee `hermes kanban list --json` y apunta tarjetas
  con `hermes kanban create`. Mover, asignar y despachar se queda en Hermes.
  La forma del JSON no está documentada: se prueban los nombres de campo
  probables y, si no se entiende, el cliente lo dice en vez de fallar. El
  kanban de Hermes no guarda tokens ni coste, así que el tablero no enseña
  gasto.

### 20-12-2026, fase 5: banco de pruebas (adelantada por el usuario)

Queda hecha la herramienta; la medición no. Sin tareas reales y sin gastar
ejecuciones con modelos de verdad no hay nada que decidir sobre ponytail.

- **Formato.** Una tarea del banco es `encargo.md`, `tarea.yaml` (clase y
  comando de tests), `base/` y `verificacion/` (los tests que deciden). Un
  brazo es modelo + esfuerzo + reglas opcionales que se anteponen al encargo.
- **Ejecución.** Copia de `base/` en una carpeta temporal con su git (nunca el
  proyecto de verdad), el mismo `hermes chat` que usa el cliente, los tests de
  `verificacion/` repuestos al acabar (retocarlos no sirve) y una fila en
  `bench/resultados/` (no se versiona). El orden se baraja para que la hora
  pico de DeepSeek no caiga siempre en el mismo brazo. `--tope` corta la
  corrida por gasto estimado. Lo sensible solo sale a Anthropic.
- **Gasto.** Sale del registro por la sesión de cada ejecución: hace falta el
  plugin cargado en Hermes. Sin registro la fila lo dice y no entra en las
  medianas. **No comprobado** con Hermes real: que la sesión que imprime
  `hermes chat` sea la misma con la que el plugin anota las llamadas (en el
  cliente lo es).
- **Informe.** Por brazo (tests en verde, medianas de coste, tokens de salida,
  líneas y duración) y por pares, tarea a tarea, contra el control: mediana de
  las razones y cuántas tareas salen más baratas y más caras, también por
  clase. Avisa con menos de 6 ejecuciones por brazo y tarea (el mínimo que
  cita `docs/investigacion.md`), cuando falta gasto y cuando un brazo se
  compara con un control de otro modelo. No decide.
- **Ojo con los tres brazos del plan.** «Con reglas en DeepSeek» contra «sin
  reglas en Claude» mezcla reglas y modelo. `brazos.yaml` trae comentado un
  cuarto brazo, `control-deepseek`, para separarlos. Recomendado.
- **Reglas de ponytail.** No están en el repositorio ni se han escrito de
  memoria: las pone el usuario en `bench/reglas/ponytail.md`. `AGENTS.md`
  sigue sin ellas.
- **Importar.** `banco importar N` solo acepta tareas con tests en verde que
  añadieron o cambiaron tests, y se niega con proyectos sensibles (el banco se
  versiona). Lo que se entiende por «test» va por nombre de archivo
  (`banco.es_test`).

### 20-12-2026, fase 6: progreso y tutorial (adelantada por el usuario)

Igual que las fases 3 a 5: probado con tests y con el Hermes falso, no con un
Hermes ni un modelo de verdad.

- **Progreso.** `weave/progreso.py`, `python -m weave progreso` y la barra de
  cada proyecto en `[p] proyectos`. Solo cuentan las tareas acabadas con sus
  tests en verde; las acabadas sin tests o en rojo se enseñan aparte y no
  suman. Chats y tareas descartadas quedan fuera. Un proyecto sin comando de
  tests no puede pasar del 0 %: es a propósito.
- **Tutorial.** `/tutorial` (`weave/tutorial.py`): seis pasos (proyecto,
  encargo, vuelta, tests, coste, fusionar) que se deducen del primer proyecto
  y su primera tarea, sin estado propio. Antes de mandar nada enseña el modelo
  que elegiría Weave, su precio y un rango de coste; después, lo que costó
  según el registro. Las dos cifras son estimaciones y lo dicen.
- **Sin comprobar.** Las vistas nuevas solo se han visto en Chromium sin
  ventana, con datos de prueba; nadie las ha usado en una sesión real.

### 20-12-2026, alerta de hora pico y pesos abiertos (pedido del usuario)

- **Alerta.** Se entendió «tips» como DeepSeek y «Cloud» como Claude. Si la
  tarea, el chat o un miembro del equipo del orquestador iría a DeepSeek en
  hora pico (tarifa doble, `precios.yaml`), el cliente para y pregunta antes
  de mandar: Claude (por defecto, el de la columna «si sensible» de la tabla),
  un gratuito de OpenRouter del catálogo de hoy, la cola hasta el valle o
  seguir con DeepSeek. También avisa al elegir DeepSeek a mano y con una
  franja en tablero, cola y ajustes (`weave/pico.py`, `GET /api/pico`).
- **Límites.** En una tarea ya abierta en DeepSeek solo avisa, no cambia el
  modelo (perdería la caché). Con el orquestador, elegir otro modelo hace la
  tarea con ese modelo solo; el equipo se cambia en ajustes. A un proyecto
  sensible nunca se le ofrece OpenRouter. Los gratuitos necesitan la clave de
  OpenRouter en Hermes y su calidad no está medida: el banco de la fase 5
  sirve para eso.
- **Pesos abiertos.** El catálogo guarda el dato tal como lo dan OpenRouter
  (`is_open_weight`) y models.dev (`open_weights`); donde la fuente no lo
  dice, queda sin marcar. Se ve en los selectores y en ajustes («solo pesos
  abiertos») y en `python -m weave catalogo --abiertos`.
- **Pendiente.** Las horas pico solo se conocen para DeepSeek. Si otro
  proveedor cobra por franjas, hay que añadirlas a `precios.yaml` y
  generalizar `cola.PROVEEDOR_CON_PICO`.

### 20-12-2026, autorización manual para proyectos sensibles (pedido del usuario)

El usuario pidió poder saltarse a mano la regla de lo sensible. Cambia una
regla de `AGENTS.md`, que queda reescrita: nada sensible sale de Anthropic
**sin que el usuario lo autorice a mano**.

- **Qué es.** En `[p] proyectos`, un proyecto sensible tiene «autorizar otro
  proveedor a mano»: se elige el proveedor (DeepSeek, OpenRouter o cualquier
  otro de Hermes), se marca la casilla «entiendo que estos datos salen de
  Anthropic» y se autoriza. Vale para ese proyecto y ese proveedor, hasta
  revocarlo. También se llega desde el diálogo de modelo (`[p]`).
- **Alcance.** Autorizado, ese proveedor vale como en un proyecto normal:
  elección a mano, modelo fijo de ajustes, enrutado automático, equipo del
  orquestador, escalada, chat y entrevista de módulos. Lo no autorizado sigue
  cerrado. Los horarios de cron y el banco de pruebas no miran la
  autorización: siguen siendo solo Anthropic.
- **Dónde vive.** En la tabla `autorizaciones` de `data/weave.db`
  (`weave/autorizacion.py`), no en la carpeta del proyecto: un agente puede
  escribir en la carpeta, y no debe poder concedérsela. Revocar no borra,
  cierra la fila. La barrera bloquea que un agente llame a
  `/api/proyectos/N/autorizar` o `/sensible` o escriba en esa tabla; es una
  expresión regular, no una garantía.
- **Efectos.** Una llamada autorizada ya no sale como «FUGA» en el gasto; la
  tarjeta del proyecto dice cuántas llamadas salieron desde que se autorizó.
  Revocar para la tarea abierta en ese proveedor en su vuelta siguiente
  (se escala a Claude o se vuelve a autorizar). Quitar la marca o volver a
  ponerla revoca todo.
- **Límites.** Las fugas se casan por nombre de proyecto: dos proyectos con
  la misma carpeta de nombre comparten ese dato del informe (no el permiso,
  que va por ruta). Lo ya enviado no se puede retirar, y qué hace el
  proveedor con los datos lo dicen sus condiciones.

### 20-12-2026, fase 7: instaladores nativos por GitHub Actions (pedido del usuario)

- **Instaladores, no binarios congelados.** Weave vive como un repo git por
  usuario: se actualiza solo (`weave actualizar`), se mejora en ramas y guarda
  sus datos dentro. Un binario de PyInstaller rompería las tres cosas. Cada
  instalador lleva dentro el paquete de `instalar/empaquetar.py` y lanza el
  instalador de siempre (`instalar-paquete.ps1` o `instalar-mac.sh`).
- **Qué sale:** `Weave-Setup-X.Y.Z.exe` (Inno Setup, sin permisos de
  administrador), `Weave-X.Y.Z.dmg` (con `Instalar Weave.command`),
  `weave-cli_X.Y.Z_all.deb` y `weave-cli-X.Y.Z-1-any.pkg.tar.zst`. En Linux el
  paquete se llama `weave-cli` y deja `weave` y `weave-instalar` en `/usr/bin`:
  el paquete del sistema solo trae los archivos; Weave se instala por usuario
  la primera vez que se lanza.
- **Comprobado en GitHub** (ejecución 50670468604, rama de trabajo): los cuatro
  trabajos en verde. Cada uno arma su instalador en su sistema, lo instala
  (`apt-get install`, `pacman -U`, el `.exe` en silencio, la imagen montada) y
  corre la instalación de Weave en modo simulación.
- **La cuota de artefactos de la cuenta está llena** (no es de este repo, que
  no guarda ninguno). La primera ejecución falló por eso. Ahora ningún trabajo
  depende del almacén: cada uno consigue el paquete con
  `.github/scripts/paquete.sh` y, con etiqueta, sube su instalador directo a la
  release. Sin etiqueta el artefacto es opcional: mientras la cuota siga llena
  no habrá descarga de las ejecuciones de prueba, solo el visto bueno.
- **Sin probar:** adjuntar a una release de verdad (los pasos `gh release
  upload` y el trabajo de las sumas no han corrido nunca); una instalación real
  (no simulada) con cada instalador; el `.exe` con ventana.
- **Riesgos:** el `.exe` y el `.dmg` van sin firmar, así que SmartScreen y
  Gatekeeper avisarán al abrirlos; firmarlos exige certificados de pago y
  secretos en el flujo. El repo es privado: los minutos de macOS cuentan por 10
  y los de Windows por 2. Sin etiqueta el paquete se arma sin módulos; con
  etiqueta se usa el ZIP de la release, que sí los lleva. Los cuatro trabajos
  que adjuntan tienen permiso de escritura sobre el contenido del repo: el
  token no se guarda en el clon y solo se entrega al paso que sube.

### 20-12-2026, fase 8: términos de Nous Research y motor directo (pedido del usuario)

- **Términos.** Hermes Agent es MIT («Copyright (c) 2025 Nous Research»), con
  una sección añadida que prohíbe a forks y redistribuciones reutilizar el
  cliente OAuth de Google de Nous. Weave no copia, no modifica y no redistribuye
  Hermes: no se encontró conflicto. Los términos del Portal de Nous (10-11-2026)
  solo cuentan si el usuario elige el proveedor `nous`; ahí queda una zona gris
  sin confirmar (peticiones automáticas, 10.2(3)). Todo, con citas y con lo que
  no se pudo leer, en `docs/hermes-terminos.md`. No es asesoría legal.
- **Cambios por la revisión:** el LÉEME del paquete dice que Weave no está
  afiliado a Nous Research. Weave sigue sin licencia propia: es decisión del
  usuario antes de publicarlo.
- **Motor directo** (`weave/directo.py`). El chat de solo texto puede ir a la
  API del proveedor sin Hermes. Es un proceso aparte que imita la salida de
  `hermes chat --format stream-json`, así el ejecutor no cambia: lo lee, lo
  para y lo presupuesta igual. Vale para los proveedores con `api` y `url` en
  `proveedores.yaml` (Anthropic, DeepSeek y OpenRouter). Una conversación
  sigue con el motor con el que empezó. De fábrica manda Hermes.
- **Sin SDK.** La guía de Anthropic recomienda su SDK para Python; aquí se usa
  `urllib` porque la regla del proyecto es librería estándar y no añadir
  dependencias sin preguntar. Si el usuario aprueba la dependencia, el motor de
  Anthropic se puede pasar al SDK (reintentos y tipos hechos).
- **Esfuerzo.** A Anthropic va como `output_config.effort` («none» de Weave es
  `low`: en los Claude 5 el razonamiento no se apaga). A OpenRouter, como
  `reasoning.effort`, solo low, medium y high. A DeepSeek no se le manda nada
  porque no se comprobó cómo lo pide su API: el chat avisa de que no se aplica.
- **Sin probar:** ninguna llamada a una API de verdad (los tests usan un
  servidor de mentira en este equipo); que DeepSeek acepte el identificador de
  `precios.yaml` tal cual y devuelva los tokens en la respuesta en directo; un
  rechazo del modelo (`refusal`) solo se avisa, no se reintenta con otro modelo.
- **Riesgos:** el coste de un chat directo se calcula con los tokens que dice
  el proveedor; si no los devuelve, la llamada queda sin coste y el tope en
  dólares no la ve. El historial de cada chat directo queda en claro en
  `data/directo/` (como el de Hermes en su base). El motor no reintenta: un
  corte de red es un error y se vuelve a escribir.

### 20-12-2026, limpieza, modo ahorro y logo de «clean» (pedido del usuario)

- **Datos personales fuera de los archivos.** `PLAN.md` nombraba la carpeta de
  usuario de Windows; `horarios.yaml` traía como zona de fábrica la de quien
  desarrolla (ahora `UTC`: quien programe jobs pone la suya); el panel buscaba
  las películas de la comparativa en una unidad fija (ahora, la carpeta
  `Weave-comparativa` vecina de Weave); documentos y tests citaban la ruta de
  la instalación y la ciudad. `tests/test_repo_limpio.py` falla si vuelve una
  carpeta personal, un correo de verdad o una ruta fija en el código.
- **Lo que editar archivos no arregla:** el historial de git guarda las
  versiones anteriores de esos archivos, y cada commit lleva el nombre y el
  correo de su autor. Si el repositorio se hace público, eso se publica. Las
  salidas son reescribir el historial o publicar desde un repositorio nuevo
  con un solo commit; las dos las decide el usuario. Las releases v0.1.0 a
  v0.3.0 llevan paquetes hechos con los archivos de antes.
- **Archivos que podrían sobrar:** no se borró nada. La lista, con qué hace
  cada uno, está en el issue 1 del repositorio.
- **Modo ahorro** (`rendimiento` en ajustes: auto, completo, ahorro). En
  ahorro: fondos quietos (se repintan solo si cambia el estado), los bucles
  de dibujo pasan de pedir fotogramas 60 veces por segundo a un temporizador
  de un segundo, sin capa de líneas ni brillos, reloj sin segundos, y el
  cliente pregunta cada 10 s en reposo (2,5 s con algo trabajando) y mira los
  módulos cada 15 s. En auto se activa con 4 núcleos o 4 GB o menos (lo que
  cuente el navegador) o si las olas no llegan a 10 fotogramas por segundo;
  avisa una vez. Para todos: en «clean» el bucle de las olas se para, las
  olas no se calculan bajo el fondo opaco de CODE/CINE, y `leer_archivo` lee
  solo el trozo que enseña.
- **Medido** (Chromium sin ventana ni GPU, 4 núcleos, 10 s en reposo; son
  cifras de ese equipo, sirven para comparar): Open Coded, de 38 % de CPU de
  la pestaña a 0,2 % en ahorro (en CODE, de unos 85 % a 1,8 %); Clean, de
  1,6 % a 0,1 % (0,7 % con el logo nuevo y rendimiento completo); consultas
  al servidor, de 36 a 6 por minuto. El servidor: 32 MB y menos de 0,3 % de
  CPU antes y después.
- **Logo de «clean»:** SVG en línea (`#logov`), sin ASCII: «weave» de un trazo
  y un hilo del color del modelo que pasa por encima y por debajo de las
  letras y hace de barra de las «e». Al aparecer se dibuja una vez (1,7 s) y
  cada 16 s una luz recorre el hilo; entre medias no hay ninguna animación en
  marcha. Quieto con movimiento reducido y en ahorro. Open Coded conserva su
  logo ASCII.
- **Sin probar:** en un equipo modesto de verdad ni con la ventana de
  pywebview (WebView2); el umbral del modo auto (10 fotogramas por segundo)
  es una elección razonada, no medida en varios equipos.
- **Riesgos:** en auto, un equipo de 4 núcleos que iba bien verá las
  animaciones quietas tras actualizar (avisa y se cambia en ajustes); en
  ahorro los cambios de otra ventana o de un agente tardan hasta 10 s en
  verse en reposo.

### 20-12-2026, soporte directo para la API de Google Gemini (pedido del usuario)

- **Motor directo con Gemini** (`weave/directo.py`, `Instructions/proveedores.yaml`):
  el proveedor `gemini` (`GEMINI_API_KEY`) ya puede atender chats de texto sin
  Hermes usando la API nativa `v1beta/models/{modelo}:streamGenerateContent?alt=sse`
  con la clave solo en la cabecera `x-goog-api-key` (nunca en la URL).
- **Razonamiento y uso:** envía `generationConfig.thinkingConfig.thinkingLevel`
  en modelos Gemini 3/4 (evita `thinkingLevel` en Gemini 1.x/2.x y `minimal` en
  Neon/Hydrogen/Carbon para no provocar HTTP 400), filtra partes `thought: true`,
  conserva `thoughtSignature` entre turnos de la sesión, normaliza
  `usageMetadata` (`input_tokens` sin caché y `output_tokens` incluyendo
  `thoughtsTokenCount`) y respeta la barrera de proyectos sensibles.
- **Endurecimiento del motor directo:** bloquea redirecciones HTTP 3xx para no
  reenviar cabeceras con claves a otro host, y tacha el secreto también si llega
  en un evento de error SSE o en un error JSON en lista de Gemini.
- **Plantillas de `.env`:** `instalar-paquete.ps1` e `instalar-mac.sh` incluyen
  `GEMINI_API_KEY=` comentado.
- **Sin probar:** ninguna llamada real contra `generativelanguage.googleapis.com`
  (solo servidor falso local en `tests/test_directo.py`); el coste sigue saliendo
  del catálogo diario (`models.dev`) como estimación.

