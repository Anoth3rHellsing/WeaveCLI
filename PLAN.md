# Weave — plan de arranque

Escrito el 24 de noviembre de 2026. "Weave" es nombre provisional, tomado de la
carpeta. Es un proyecto de prueba: el objetivo de este plan es llegar rápido a
algo que mida ahorro real, no construir las diez piezas de la idea original.

El porqué de cada decisión está en `docs/investigacion.md`.

## Decisiones ya tomadas

- **Base:** Hermes Agent, sin fork. Se extiende con plugins y configuración.
- **Instrucciones:** Markdown. `AGENTS.md` es la fuente; `CLAUDE.md` solo lo importa.
- **Enrutado:** reglas simples más escalada cuando fallan los tests. Sin
  predictor de dificultad.
- **Esfuerzo:** fijo por tipo de tarea, nunca cambia a mitad de conversación.
- **Debate entre modelos:** último recurso, después de que fallen el intento
  barato y la escalada.
- **Interfaz visual:** panel web con canvas. La terminal es solo para desarrollo.
- **Ponytail:** se prueba con medición propia antes de adoptarlo.
- **Un solo agente por defecto.** El paralelismo queda aparcado.

## Los cuatro principios de ahorro

1. **Prefijo estable.** Herramientas, system prompt e instrucciones no cambian
   dentro de una conversación, para que la caché acierte.
2. **Salida corta.** Ediciones por diff, resúmenes breves de subagentes, salida
   de tests filtrada a los fallos.
3. **Barato primero.** El modelo barato intenta; se escala solo con tests rojos.
4. **Un agente.** Más agentes compran tiempo, no ahorro.

## Estructura prevista

```
Weave/
  AGENTS.md            reglas para todos los agentes
  CLAUDE.md            una línea: @AGENTS.md
  PLAN.md              este archivo
  Instructions/
    precios.yaml       tabla de precios con fecha de verificación
    enrutado.md        clases de tarea -> modelo -> esfuerzo
    horarios.yaml      tareas programadas (fase 4)
  weave/               plugin (Python, librería estándar)
  tests/
  bench/               banco de tareas propio
  data/                weave.db (ignorado por git)
  docs/investigacion.md
```

---

## Fase 0 — Preparar el terreno

Objetivo: Hermes corriendo con los dos proveedores y un repositorio limpio.

- [x] Confirmar cómo corre Hermes Agent en esta máquina. Según la
      documentación, Windows nativo está soportado sin WSL (y aquí WSL no está
      instalado). Datos en `%LOCALAPPDATA%\hermes\`. Ver "Notas".
- [x] Instalar Hermes y **fijar la versión**: v0.23.4, commit
      `8fc0374447313e276f6b9a2764bfc750190c966a` (el instalador no acepta
      etiqueta, sí `-Commit`). Desactivar avisos con
      `hermes config set updates.check false`. No usar `hermes update` a ciegas.
- [x] Configurar `ANTHROPIC_API_KEY` y `DEEPSEEK_API_KEY`. Quedaron en
      `%LOCALAPPDATA%\hermes\.env`, fuera del repo. En DeepSeek, cargar un saldo
      prepago pequeño: sirve de tope duro.
- [x] Hacer una llamada de prueba a cada proveedor desde Hermes y guardar la
      respuesta cruda. Hecho el 24-11-2026 con `weave/sonda` y
      `--usage-file`; las muestras están en `muestras/`, que no se versiona.
- [x] `git init`, `.gitignore` con `data/`, `.env` y cachés.
- [x] Crear `Instructions/precios.yaml` con la tabla del final de este archivo,
      revisándola contra las páginas oficiales. Revisada el 24-11-2026: la
      tabla coincide. Se añadió la escritura de caché de 1 hora. Lo leen
      `weave/precios.py` y `tests/test_precios.py`.

Hecho cuando: una pregunta trivial funciona con Claude y con DeepSeek, y hay un
primer commit.

## Fase 1 — Registro y contador

Objetivo: saber cuánto cuesta cada llamada. Es la pieza central; todo lo demás
son vistas o reglas sobre estos datos.

- [x] Plugin mínimo de Hermes en `weave/` que se engancha a cada respuesta del
      modelo: `weave/hermes_plugin` (`weave-registro`, hook `post_api_request`).
- [x] Base `data/weave.db` con la tabla `runs`. El esquema vigente está en
      `weave/registro.py`; el de abajo es el inicial.
- [x] Función de coste (`weave/coste.py`): tokens por precio de
      `precios.yaml`, con tres casos especiales: lectura y escritura de caché,
      hora pico de DeepSeek, y el escalón de Haiku 5.5 por encima de 100k
      tokens de prompt.
- [x] Comando de consulta: `python -m weave hoy` (también `dias N`, `saldo`
      y `cuadre`).
- [x] Tests de la función de coste con casos calculados a mano.
- [x] Aviso cuando `precios.yaml` lleve más de 30 días sin verificarse (en
      la consulta y en el log de Hermes).

Hecho cuando: tras una sesión de trabajo normal, el total del registro cuadra
con la diferencia de saldo de DeepSeek (`GET /user/balance`) dentro de un margen
razonable. **Cumplido el 24-11-2026:** en una sesión de 4 tareas reales con
DeepSeek (22 llamadas) el saldo bajó $0.09 y el registro estimó $0.0915
(+1.6 %, dentro del ±0.01 que da el saldo). Es poco dinero: conviene repetir
el cuadre tras la semana de la fase 2.

```sql
CREATE TABLE runs (
  id                 INTEGER PRIMARY KEY,
  ts_utc             TEXT NOT NULL,
  proyecto           TEXT NOT NULL,
  tarjeta            TEXT,
  clase_tarea        TEXT NOT NULL,
  proveedor          TEXT NOT NULL,
  modelo             TEXT NOT NULL,
  esfuerzo           TEXT,
  tokens_entrada     INTEGER,
  tokens_cache_escr  INTEGER,
  tokens_cache_lect  INTEGER,
  tokens_salida      INTEGER,
  tokens_razon       INTEGER,
  coste_usd          REAL,
  version_precios    TEXT,
  hora_pico          INTEGER,
  tests_ok           INTEGER,
  reintentos         INTEGER DEFAULT 0,
  escalada_de        INTEGER REFERENCES runs(id),
  eleccion_sombra    TEXT,
  duracion_s         REAL,
  sensible           INTEGER DEFAULT 0
);
```

## Fase C — Cliente completo (adelantada por el usuario, 24-11-2026)

Objetivo: una interfaz web donde se pide qué programar, se ve trabajar al
agente y se decide qué entra en `main`. Va antes de la semana de la fase 2,
y la semana se hace ya con el cliente. Decisiones del usuario:

- **Cada tarea en su rama paralela** (`weave/t<id>`, con git worktree), con
  aprobación automática. **`main` solo cambia a mano:** el usuario prueba la
  rama, da el visto bueno y se hace el merge.
- **Weave elige el modelo** con la tabla de enrutado (fase 3 activa en el
  cliente). El ajuste fino se hace después de una semana.

- [x] Ramas: crear el worktree, guardar el trabajo en un commit, diff, merge
      y descartar.
- [x] Proyectos: dar de alta un repo, comando de tests y marca sensible.
- [x] Tareas: lanzar Hermes con `--format stream-json`, guardar los
      eventos, continuar con `--resume` y parar.
- [x] Barrera del plugin: en las ramas de tareas se bloquean `git push`,
      `merge` y los cambios de rama. Es rápida, porque Hermes corta los hooks
      a los 30 s.
- [x] Interfaz: lista de tareas, conversación en vivo, coste, diff, tests,
      visto bueno → merge, y el gasto con el informe sombra que ya existía.
- [x] Prueba completa en el navegador y paquete de bugs para arreglarlos en
      lote. Probado con dos tareas reales en `notas-app`; el lote (6 hallazgos
      míos y 1 del usuario) está en `bugs/hallazgos-claude-20261124.md`.

### 24-11-2026, cliente: todo en la rama y siempre fusionable (pedido del usuario)

- **Todo lo que hace una tarea entra en su rama**, también lo que está en
  `.gitignore` (builds, ejecutables, datos). `ramas.guardar` lo añade con
  `git add -f`. Nunca entran las cachés (`__pycache__`, `node_modules`…),
  los secretos (`.env*`, `*.key`, `*.pem`, claves SSH, credenciales;
  regla de AGENTS.md) ni los archivos de más de 50 MB.
- **El agente lo sabe desde el principio:** la primera vuelta lleva una nota
  (`ejecutor.nota_rama`) con la rama, el destino del merge y las reglas (no
  hacer commit, push ni merge). Está escrita sin palabras clave para no cambiar
  la clase de la tarea; hay un test que lo comprueba.
- **El merge siempre se puede**, aunque el cambio sea mínimo o no haya
  ninguno. Antes guarda lo que quede en la carpeta. Solo se niega si el repo no
  está en la rama base, si pisaría cambios locales o si hay conflicto (en ese
  caso lo deshace).
- **El botón de merge pregunta si borrar la rama.** La carpeta de trabajo se
  limpia siempre.
- Probado con una tarea real (t3, Sonnet 5.5, 0.06 USD): el CSV generado
  llegó a `main`.

### 24-11-2026, cliente con el diseño TUI del usuario

- La interfaz es ahora el diseño del usuario («WEAVE ASCII TUI», artifact
  9CmDdbp2fJTPPmFsRwnw9L) conectado a datos reales. Tareas en la barra
  lateral, con mini-olas. CODE y CHAT son dos vistas de la misma tarea. El
  EDITOR muestra el último archivo que cambió en la rama, la SALIDA los
  eventos y el ESTADO el modelo, el diff, los tests y el coste. El color
  depende del estado: naranja Claude, azul DeepSeek, verde lista y rojo error
  o parada.
- Lo que el diseño traía y no se conectó: el conflicto Claude contra DeepSeek
  (el debate sigue aparcado) y las barras de carga por modelo (no hay dato
  real; se muestra qué modelo trabaja).
- Bugs encontrados al conectarla y arreglados: el guardado metía
  `__pycache__` (y metería un `.env`) si el repo no tenía `.gitignore`;
  el editor quedaba vacío tras guardar la vuelta; la `m` chocaba entre
  merge y code/chat; el `#` de la URL no abría la tarea. Las carpetas que
  la terminal de Hermes deja en uso se reintentan borrar solas durante 15 min.

### 24-11-2026, alta automática de proyectos

- Cualquier carpeta se convierte en proyecto sin pasos manuales:
  `ramas.preparar_repo` la crea si hace falta, hace `git init` (rama main),
  pone la identidad de git del usuario (la del repo de Weave), crea un
  `.gitignore` básico si no hay y hace el commit inicial. Solo hace lo que
  falte. `detectar_tests` propone el comando (unittest, pytest, npm, cargo,
  go). En Proyectos hay un explorador de carpetas con botón de carpeta nueva.
- **Incidente, ya corregido:** la carpeta personal del usuario era un repo git (vacío,
  creado el 21-11-2026, antes de este proyecto). La primera versión usaba el
  repo que ENVOLVÍA a la carpeta elegida, así que los tests acabaron trabajando
  sobre la carpeta personal: le pusieron una identidad de prueba, crearon
  un `.gitignore` en ella y lanzaron un `git add -A` sobre toda la
  carpeta, que se cortó sin commit. Se deshizo todo y el repo personal quedó
  como estaba. Reglas nuevas: una carpeta dentro de otro repo recibe su propio
  repo y el de fuera no se toca; nunca se usa la carpeta personal ni la raíz
  de una unidad; no se hace commit inicial con más de 5,000 archivos. Los tests
  fijan `GIT_CEILING_DIRECTORIES` para no ver repos por encima de la
  carpeta temporal.
- **Resuelto (24-11-2026):** con el permiso del usuario se borró ese `.git`.
  No tenía commits, ramas, índice ni remotos. Sus 503 objetos (3.3 GB) los había
  escrito el `git add` cortado de los tests, entre las 20:51 y las 20:54;
  antes no había ninguno. La carpeta personal ya no es un repo.

### 25-11-2026, escalar a mano y clasificación de encargos largos

- La tarea 5 (una extensión de escritorio de unas 84 llamadas) acabó en Haiku
  · low porque «se encuentra en…» casó con `encuentr*`, y no había forma
  de escalarla: el agente no puede cambiarse de modelo. Arreglos:
  - **`/escalar`** en el cliente (también `[E]` y `/escalate`): sube un
    peldaño de `enrutado.ESCALERA` o va al modelo pedido (`/escalar opus
    high <mensaje>`). Abre una **sesión nueva** con un relevo (ver abajo). Un
    proyecto sensible salta DeepSeek. Si un mensaje dice "escala a Opus", el
    cliente pregunta y lo hace.
  - Un encargo de más de 280 caracteres nunca queda en `exploracion` ni en
    `auxiliar`. `encuentr*` pasa a frases concretas («encuentra el»…).
- **Escalar abre sesión nueva (corregido el mismo día):** Hermes v0.23.4 no deja
  retomar una sesión con otro `-m` o `--reasoning` ("creation overrides are
  unsupported on resume"); solo cambia con `/model` en el chat interactivo. La
  primera versión fallaba con código 2. Ahora la escalada abre una sesión nueva
  con el modelo nuevo y le pasa un **relevo**: los mensajes del usuario, la
  respuesta final de cada vuelta, los commits y los archivos de la rama. Sale
  además mucho más barato que releer el historial (en t5, unos 757,000 tokens
  por vuelta). El coste de la tarea suma todas sus sesiones
  (`sesiones_previas`). El Hermes falso de los tests rechaza ahora lo mismo
  que el real.
- Es el primer trozo de la fase 3 (escalada), pero manual. La automática, por
  tests en rojo, sigue pendiente.

### 25-11-2026, tests obligatorios, base bloqueada e instalador de macOS

- **Tests obligatorios** (pedido del usuario): la nota de la rama lo exige;
  Weave corre los tests solo al acabar cada vuelta. Si el proyecto no tiene
  comando, lo detecta en la rama y lo guarda. Si no hay tests o están en rojo,
  se lo pide al agente automáticamente una vez por mensaje (los mensajes
  automáticos aparecen como «weave»).
- **Una tarea quedó «trabajando» sin hacer nada.** Era "database is locked":
  cada conexión volvía a fijar el modo WAL y a crear las tablas, y con el
  servidor, la tarea, el plugin dentro de Hermes y la app de escritorio de t5
  leyendo a la vez, chocaban. El hilo moría al conectar, fuera del try, y nadie
  marcaba el error. Ahora el esquema se prepara una vez por proceso, el modo WAL
  solo se fija si falta y con reintentos, el fallo al arrancar queda en error,
  y el servidor rescata tareas «trabajando» sin hilo vivo. Parar mientras
  arranca también se respeta. **Pendiente:** el plugin que corre dentro de
  Hermes sigue con el código viejo hasta un `hermes gateway restart`.
- **Señal de vida:** mientras el modelo piensa o escribe un archivo grande sin
  emitir eventos, la SALIDA dice cuánto lleva sin novedades y cuándo fue la
  última llamada al modelo.
- **Instalador de macOS** en `instalar/macos/` (y `desinstalar.sh`):
  comprueba git, Python ≥ 3.12 y Hermes (ofrece instalarlos), enlaza el
  plugin, crea `weave`, un `Weave.command` de doble clic y, opcional, un
  LaunchAgent. Probado con `--simular` en Git Bash, también la rama de
  macOS, y con tests; **sin probar en un Mac real**. Weave ya no depende de
  rutas de Windows (`WEAVE_HERMES`, `WEAVE_PELICULAS`), y
  `.gitattributes` obliga a LF en los `.sh`.
- El gateway se reinició al acabar t5: el plugin ya corre con el código nuevo.

### 25-11-2026, instalador de Windows y arranque con Windows

- [x] **Instalador de Windows** en `instalar/windows/` (doble clic en
  `instalar.cmd`; `-Si`, `-Simular`, `-SinArranque`). Comprueba git y
  Python ≥ 3.12 (ofrece winget) y Hermes (ofrece su instalador oficial), pasa
  los tests, enlaza el plugin, y deja **arrancando solos al iniciar sesión** el
  gateway (`hermes gateway install`, que aquí eligió la carpeta Inicio) y el
  cliente (tarea programada «Weave panel»). Crea el comando `weave` y el acceso
  **«Weave»** en el Escritorio y el menú Inicio, que arranca lo que falte
  (gateway y cliente) y abre el navegador. Se puede repetir sin estropear nada.
  Instalado y probado en este equipo: con todo parado, el acceso lo levantó
  todo en 13 s. Hay un desinstalador, `desinstalar.cmd`.
- Los lanzadores van en `%USERPROFILE%\.weave` y no en `%LOCALAPPDATA%`: la
  app de Claude es MSIX y desvía a su almacén privado las carpetas nuevas que
  crea en AppData, así que la tarea programada no las veía. Si alguna vez algo
  «existe para mí pero no para Windows», es esto.
- **Un solo cliente por puerto:** un segundo `weave panel` (por ejemplo, el
  de inicio de sesión más uno abierto a mano) compartía el puerto en Windows
  y, antes de fallar, marcaba como «parada» las tareas del primero. Ahora
  reserva el puerto primero, en exclusiva, y si está ocupado sale sin tocar
  nada. Los cortes del navegador ya no llenan el registro de trazas.
- **Paquete para compartir** (pedido del usuario, para un amigo):
  `python instalar/empaquetar.py` arma `dist/Weave-AAAAMMDD.zip` con el último
  commit de Weave y del proyecto de módulos, más `INSTALAR.cmd`, que copia las
  dos carpetas a `%USERPROFILE%` y llama al instalador de siempre con
  `-PrepararRepos` (nuevo: una copia sin `.git` recibe `git init` y su primer
  commit, para que la automejora y las ramas de módulos funcionen). Al final
  abre el `.env` de Hermes en el Bloc de notas con una plantilla comentada.
  - Lo que nunca lleva: `data/`, `muestras/`, el `.env`, nada de la carpeta de
    Hermes ni el historial de git. Tampoco `PLAN.md` (va uno vacío), `docs/`,
    `bugs/` ni `.claude/`, salvo con `--con-notas`.
  - Revisión antes de escribir el ZIP: ningún valor del `.env` de Hermes ni de
    las variables de entorno con nombre de clave, ningún archivo con nombre de
    secreto o de base, nada con forma de clave. Avisa (sin bloquear) de
    rastros de quien empaqueta: usuario, carpeta personal y firma de git.
  - Tests: `tests/test_empaquetar.py` (arma el paquete del árbol de trabajo y
    corre su instalador con `-Simular`). **Sin probar:** una instalación de
    verdad en un equipo limpio (Hermes recién instalado, su primer arranque).
- **El mismo paquete sirve en macOS** (26-11-2026): lleva `instalar-mac.sh`,
  que copia a `~/Weave` y `~/Weave-modulos`, llama a
  `instalar/macos/instalar.sh --preparar-repos` y abre `~/.hermes/.env` en
  TextEdit. El instalador de macOS deja además el gateway arrancando al
  iniciar sesión y el atajo lo arranca antes de abrir la ventana.
  - Un Mac limpio no trae Python 3.12. Hermes se instala ahora antes de
    buscar Python, y si el sistema no tiene uno vale el que Hermes trae en
    `~/.hermes/tools/python-*` (visto en Windows; en macOS, suposición). Si
    no, Homebrew o el instalador oficial de python.org (3.14.10, comprobado
    que existe).
  - El paquete se hacía con `git archive` en Windows y todo salía con CRLF.
    Ahora sale con LF salvo `.ps1`, `.cmd` y el LÉEME, y los `.sh` van
    marcados como ejecutables dentro del ZIP.
  - **Sin probar en un Mac de verdad.** Todo lo de macOS está probado en
    simulación desde Git Bash.

### 25-11-2026, la tarea 8: candado de git, vuelta huérfana y parada de verdad

La tarea 8 (módulo «Laboratorio MT5») terminó tres vueltas en error y costó unos
23,88 USD (estimación): 12,15 de Opus y 11,72 de Fable. El trabajo estaba hecho;
fallaba Weave. Se rescató sin gastar más: commit en `weave/t8` y tests en verde.

Qué pasó:
- **Candado de git huérfano.** Al arrancar cada sesión, Hermes corre
  `git status` con un límite de 2,5 s y, si se pasa, mata a git a la fuerza
  (`agent/coding_context.py`). Git muerto deja `index.lock`, y desde entonces
  ningún `git add` funciona: Weave no podía guardar la rama.
- **Vuelta huérfana.** El cliente `hermes chat` perdió a su gateway («keepalive
  ping timeout»). El gateway, por diseño, deja que la vuelta siga hasta el final:
  Opus trabajó 23 min más (45 llamadas) sin que Weave lo viera, y al escalar a
  Fable hubo dos agentes en la misma carpeta.
- **Abrir la base tardaba segundos.** Sin ninguna conexión abierta, SQLite borra
  el WAL al cerrar la última y lo recrea al abrir la siguiente. Medido aquí:
  abrir pasaba de 2,5 ms a 2,7 s de mediana, con picos de 9 s y «database is
  locked». El cliente abría una conexión por petición.

Qué cambió:
- [x] `ramas.guardar` quita un `index.lock` de más de 30 s y reintenta; a uno
  reciente lo espera. Las lecturas de Weave llevan `GIT_OPTIONAL_LOCKS=0`. El
  error de git se muestra corto.
- [x] Un fallo al guardar ya no tumba la vuelta. `[G]` «guardar y probar»
  (`/guardar`, `POST /api/tareas/<id>/guardar`) guarda la carpeta en la rama y
  corre los tests **sin llamar a ningún modelo**.
- [x] **Parar para de verdad** (`weave/vida.py`): matar el cliente no detiene la
  vuelta, así que la sesión se marca en la tabla `paradas` y el hook
  `pre_tool_call` del plugin le bloquea todas las herramientas. Actúa en la
  siguiente herramienta; no corta una respuesta a medias.
- [x] **Desconexión = parada** (decisión del usuario): Weave marca la sesión,
  espera hasta 90 s a que la vuelta termine, guarda lo que haya y deja la tarea
  «parada».
- [x] **Nunca dos agentes en una carpeta:** `continuar` y `escalar` se niegan si
  alguna sesión de la tarea sigue viva en el gateway (se lee, solo lectura, la
  tabla `session_admissions` del `state.db` de Hermes 0.23; si cambia de
  versión, la respuesta es «no se sabe» y no bloquea).
- [x] La salida de Hermes la vacía un hilo aparte: una base lenta ya no puede
  bloquear al cliente (sospecha del «ping timeout»; sin confirmar).
- [x] `registro.ancla()`: el servidor y el plugin dejan una conexión siempre
  abierta, para que el WAL persista.
- [x] El relevo lleva el encargo original entero (hasta 30.000 caracteres): a
  Fable le llegó la especificación cortada a 2.000.
- [x] La nota de la rama pide escribir con `write_file`/`patch`, archivo a
  archivo, y avisa de que `python -c`, heredocs y borrados recursivos están
  bloqueados (Opus perdió ~18k tokens de salida descubriéndolo).

- [x] **Corte a media respuesta** (`weave/cortar.py`): la marca de parada solo
  actúa en la siguiente herramienta, así que una respuesta larga seguía
  cobrándose hasta acabar. Ahora, además, Weave pide al gateway que interrumpa
  la vuelta:
  - `hermes gateway attach --json` da la URL y un tique de un solo uso;
  - un cliente WebSocket mínimo, con la librería estándar, manda
    `prompt.cancel {session_id, admission_id}` por cada admisión viva.

  Es la misma interfaz que usan los clientes de Hermes; no se toca su núcleo. Si
  falla, queda la marca de parada. Probado de verdad con DeepSeek Flash: un
  cuento de 4.000 palabras se cortó a las ~1.200, la admisión quedó
  `interrupted` 5 s después de pulsar parar (casi todo es lo que tarda
  `gateway attach`, unos 6 s).

Pendiente:
- Una llamada cortada no queda en el registro (el hook `post_api_request` no
  salta): su coste no entra en la estimación de la tarea.
- Evitar el candado en origen: `GIT_OPTIONAL_LOCKS=0` en el entorno del gateway,
  o `agent.coding_context: off` en el `config.yaml` de Hermes. Decide el usuario.
- La elección de modelo de los módulos (Opus · high por la palabra
  «arquitectura» en la especificación) y un tope de gasto por tarea: el usuario
  decidió no cambiarlos por ahora.

### 25-11-2026, Weave se reinicia solo tras una mejora del núcleo

- [x] Reinicio seguro: `POST /api/reiniciar`, `weave reiniciar`, `/reiniciar` y
  el botón «reiniciar weave» que sale al fusionar una mejora del núcleo.
  - **Nunca con tareas trabajando** (las cortaría): se niega y dice cuáles son.
  - El cliente viejo lanza el nuevo (`weave/reinicio.py`) y se apaga; el panel
    espera y se recarga solo.
  - En Windows, la tarea programada «Weave panel» pasa a modo cola (`Queue`):
    el cliente nuevo arranca cuando el viejo termina y sigue colgando del
    Programador de tareas.
  - En macOS se usa `launchctl kickstart -k`; sin LaunchAgent, un proceso suelto.
  - `weave panel --esperar S` reintenta el puerto hasta S segundos. Los
    lanzadores pasan `--esperar 20`.
- [x] Los instaladores comprueban que Weave sea un repo git (sin eso no hay
  «mejorar el núcleo») y avisan si `main` tiene cambios sin commit.

### 25-11-2026, ramas sin artefactos y commits que dicen qué cambió

- [x] Al guardar la rama, Weave ya no mete **intermedios de compilación**:
  - lo que no entra: el directorio de trabajo de PyInstaller (`build/**/*.toc`,
    `*.pyz`, `*.pkg`, `base_library.zip`, `xref-*.html`, `warn-*.txt`,
    `localpycs/`), `CMakeFiles/`, `.gradle/` y `*.o`, `*.ilk`, `*.idb`,
    `*.iobj`, `*.ipdb`, `*.tlog` y `*.pch`;
  - el ejecutable final (`dist/…`) sigue entrando;
  - `.obj`, `.pdb` y una carpeta `obj/` quedan fuera de la lista a propósito:
    pueden ser modelos 3D, proteínas o código.

  Caso real: la tarea 6 llevaba unas 9.900 líneas y 38 MB de eso. Lo que ya está
  en su rama hay que quitarlo a mano o pedírselo a la tarea.
- [x] El commit de cada vuelta lleva el resumen del agente: la primera línea es el
  asunto y el resto va en el cuerpo, con `Encargo: <título>` al final. Antes
  todos los commits repetían el título de la tarea.

### 25-11-2026, «weave»: la entrada a la automejora

- [x] En «nueva tarea», el selector trae siempre **◆ weave · automejora**,
  primero y elegido por defecto. El repo de Weave y el de módulos ya no salen
  sueltos: se llega a ellos desde aquí.
- [x] Con weave elegido, el inicio es un menú propio:
  - `[1]` mejora modular: entrevista y módulo nuevo;
  - `[2]` mejorar el núcleo: una tarea en el propio repo de Weave (`/api/weave/nucleo`
    lo da de alta solo, con `python -m unittest discover -s tests -t .`), con
    rama, tests y merge como cualquier tarea;
  - `[3]` módulos y `[4]` visor;
  - lo que está en obra.

  Lo que se escribe en el prompt crea un módulo o una mejora del núcleo; Tab
  cambia entre los dos.
- [x] **Arranque propio**, inspirado en el de la PS2 pero a nuestro estilo:
  - un vacío índigo con una rejilla de puntos;
  - torres de caracteres que crecen con una luz en la punta;
  - hilos de luz que tejen entre ellas y forman el logo;
  - un acorde sintetizado propio (`s` lo apaga).

  Se salta con un clic o una tecla. Sale completo al abrir Weave y al elegir
  weave en el selector; al volver con «nueva», va directo al menú. Respeta la
  preferencia de movimiento reducido.
- Tras fusionar una mejora del núcleo, Weave avisa: lo del panel se ve al
  recargar; lo del servidor (`.py`) necesita reiniciar Weave. El reinicio
  automático queda **pendiente**.
- Arreglado de paso: los atajos de una letra (`n`, `p`, `g`…) se escribían
  también en el prompt.

### 25-11-2026, módulos autoprogramables y visor de webs

- [x] **Módulos**: pestañas (dashboards, vistas, herramientas) que programan los
  agentes, sin reiniciar nada. Diseño elegido por el usuario:
  - Viven en un proyecto aparte, `Weave-modulos`, con una carpeta por módulo y un
    contrato (`README.md`, generado por `weave/modulos.py`) con sus tests.
  - Se piden con `[+ módulo]` o `/modulo`. Primero hay una entrevista por rondas
    con un modelo barato (DeepSeek Flash, o Claude Haiku si el proyecto es
    sensible, con `-t todo --ignore-rules`: sin terminal ni archivos). Devuelve un
    formulario de opciones, varias opciones y texto, y al final una
    especificación que el usuario edita y aprueba.
  - Después arranca una tarea normal: rama, tests y merge. Si al agente le falta
    algo clave, pregunta en el chat antes de programar.
  - Cada módulo corre en un iframe de **otro origen** (el puerto del cliente + 1).
    Por el puente `window.weave` puede leer la API (lista cerrada de rutas GET),
    sus datos y su backend.
  - El backend (`backend.py`) corre dentro del cliente **solo si el usuario
    aprobó ese contenido exacto** (sha256); cada cambio se vuelve a aprobar.
    Se recarga en caliente.
  - Las pestañas aparecen y se recargan solas al cambiar sus archivos (firma
    cada 4 s).
  - Hay vista previa de la rama antes de fusionar (`[W]` en la tarea).
- [x] **Visor de webs** (`w`): carga un html de un proyecto o de la rama de una
  tarea, a tamaño móvil, tablet o escritorio.
  - Su consola (`console.*`, errores y recursos que no cargan) sale en Weave.
  - Se recarga sola al guardar.
  - Saca capturas con Edge o Chrome sin ventana y las manda a una tarea como
    imagen (`hermes chat --image`).
- `GET /api/gasto?dias=N`: gasto estimado por día local, proyecto y modelo, para
  los dashboards.
- Probado de punta a punta en un servidor de desarrollo, con el navegador
  integrado. Una entrevista real con DeepSeek Flash dio 8 preguntas buenas y,
  tras las respuestas, una especificación completa. **Sin probar**: un módulo
  construido entero por un agente de verdad.
- Arreglado de paso: en PowerShell 5.1 `Invoke-RestMethod` entrega la lista
  JSON como un solo objeto. El instalador contaba mal las tareas trabajando y
  nunca reiniciaba el gateway.
- Primer módulo real (Laboratorio MT5, tarea 8), dos fallos al importar 210
  archivos, los dos del lado de Weave en parte:
  - el cuerpo de una llamada al backend estaba limitado a 1,2 MB y se cortaba
    sin leerlo («Failed to fetch»): ahora 8 MB, y el rechazo se puede leer;
  - el puente daba por perdida cualquier llamada a los 60 s («weave no
    contestó») aunque el backend siguiera: la importación (2,5 min) terminó
    bien y la pestaña nunca vio el resumen. Las llamadas a `weave.backend`
    esperan ahora 15 min; el resto, 60 s. El contrato (README de módulos) dice
    los tiempos y avisa de no escribir en SQLite al abrir en cada petición,
    que es lo que daba «database is locked» en el módulo.
- Medido en ese módulo: con una conexión por petición, WAL es mala idea en
  Windows (montar y desmontar el WAL: 330 ms de media y picos de 6 s, frente a
  4 ms con el diario clásico). Es lo mismo que resolvió el ancla en `registro`.

### 25-11-2026, Weave en su propia ventana

- [x] **`weave app`** abre el cliente en su propia ventana con **pywebview**
  6.2.1 (el usuario la eligió frente a Edge en modo app y Electron). Es la
  única dependencia fuera de la librería estándar, y es opcional: vive en un
  entorno virtual propio (`~/.weave/venv`) y, si falta, se abre el navegador.
  La ventana tiene el icono de Weave (`weave/vista/weave.ico`, generado con
  `instalar/icono.py`), un solo ejemplar (una segunda apertura trae la
  primera al frente) y recuerda tamaño y posición. Cerrarla no para el
  cliente ni las tareas. El acceso «Weave» del Escritorio la abre. Probado en
  este equipo: abre, se cierra limpia, recuerda la posición, no se duplica.
- macOS: el instalador también pone pywebview y `Weave.command` abre la
  ventana; **sin probar en un Mac**.
- Rareza del entorno: la app de Claude a veces deja de poder leer
  `instalar/windows/*.ps1` (acceso denegado solo para sus procesos y solo
  esas rutas; fuera se leen bien). Sus tests se saltan diciendo por qué; la
  verificación se hizo con una tarea programada, fuera de la app.

### 25-11-2026, tres secciones: CHAT, CODE y UPGRADES (tarea 15)

- [x] **Chat de solo texto** (`weave/chat.py`), la sección con la que arranca la app:
  - sin rama, worktree ni tests;
  - modelo barato: `deepseek-flash` · none, o `claude-haiku-5-5` · low si el
    proyecto es sensible; se puede escalar con `/escalar` (relevo con la
    conversación);
  - el proyecto es libre (uno interno, `data/weave-chat`, que no sale en la
    lista de proyectos) o se elige uno, para respetar la marca `sensible`.
- [x] **Sin herramientas de verdad:** la sesión se crea con
  `-t todo --ignore-rules`. Hermes congela esas banderas en el gateway y las
  mantiene al retomar, así que solo van al crear la sesión. El plugin además
  bloquea cualquier herramienta en la carpeta del chat. Medido con DeepSeek
  Flash: unos 3.000 tokens por mensaje, frente a 11.000–15.000 de una tarea
  con herramientas.
- [x] **CODE** son las tareas en ramas de siempre. **UPGRADES** hereda el menú de
  la automejora (módulo, núcleo, módulos y visor). Sus proyectos (núcleo y
  módulos) ya no salen en el selector de CODE.
- [x] Cada sección tiene su historial (`GET /api/tareas?seccion=chat|code|upgrades`).
  Las tareas viejas se reparten por proyecto: núcleo y módulos a UPGRADES, el resto a
  CODE.
- [x] Al abrir la app y al cambiar de pestaña se abre una tarea nueva, nunca la
  última (tampoco por el `#` de la URL).
- Probado en un servidor aparte con un chat real de DeepSeek Flash: dos mensajes
  en la misma sesión, el arranque, el cambio de pestaña y los selectores.
- Probado de verdad, también en un servidor aparte:
  - un chat sobre un proyecto `.weave-sensible` va a `claude-haiku-5-5` · low;
  - forzar DeepSeek en ese proyecto da 400;
  - el modelo dice que no tiene herramientas;
  - un chat libre escala de DeepSeek Flash a Haiku: el relevo conserva lo
    dicho («Dije el 7») y el mensaje siguiente retoma la sesión nueva.

  Registro: unos 3.100–3.200 tokens de entrada por llamada, contando la caché,
  y entre $0.00005 y $0.0005 por mensaje (estimación).
- **Integrado `c6d4bde`** (de `main`, «si el agente pregunta, se lee la pregunta
  entera»), adaptado a las secciones:
  - `[L]` y `[V]` ya no llaman a `setModo`, que ya no existe;
  - en un chat manda `LBL_CHAT` («LISTO»), no «ESPERA TU RESPUESTA».

  El merge sigue dando conflicto en `weave/vista/panel.html` porque las dos ramas
  tocaron las mismas líneas. La versión de la rama ya lleva las dos cosas, así
  que se resuelve quedándose con ella.
- **Pendiente:** `AGENTS.md` todavía menciona «◆ weave» como entrada a la
  automejora. Ahora la entrada es la pestaña UPGRADES. Hay que corregirlo a mano:
  el agente no tiene permiso para editar ese archivo.
- **Recargar:** el cambio toca el servidor (`.py`), así que hace falta
  `weave reiniciar` tras el merge. El plugin (`barrera.py`, `proyecto.py`)
  necesita además `hermes gateway restart`.

## Fase 2 — Una semana en modo sombra

Objetivo: tener una línea base antes de cambiar nada.

- [x] Clasificador por reglas que asigna `clase_tarea`. La tabla y las
      palabras clave están en `Instructions/enrutado.md`; el código en
      `weave/enrutado.py`.
- [x] El enrutador **solo anota** en `eleccion_sombra` lo que habría elegido,
      y en `coste_sombra` cuánto habría costado. El trabajo se sigue haciendo
      como siempre.
- [ ] Usarlo una semana en trabajo real. **Empieza el 24-11-2026.** Hay que
      trabajar con Hermes, que es lo único que registra Weave.
- [x] Informe: gasto real contra gasto que habría tenido la elección sombra:
      `python -m weave sombra` (por defecto, los últimos 7 días).

Hecho cuando: hay un número de "cuánto habría ahorrado" con al menos unas
decenas de tareas registradas. Si el número es pequeño, repensar antes de seguir.

## Fase 3 — Enrutado real con escalada por tests

- [x] Activar el enrutado por reglas en la frontera de cada tarea (nunca a
      mitad de una conversación: se pierde la caché). El cliente enruta al
      crear la tarea (`ejecutor.elegir_modelo`); un mensaje posterior sigue con
      su modelo y su sesión.
- [x] Escalada: si los tests fallan, se pasa el mismo plan y el registro del
      fallo al modelo siguiente. Se anota en `escalada_de` (tabla `intentos` y
      `runs`). `ejecutor._escalar_por_tests`; se apaga en ajustes.
- [x] Regla de dos ejes: si el modelo no se esforzó (saltó archivos, no corrió
      tests), sube el esfuerzo; si no sabía, cambia de modelo.
      `enrutado.eje_de_escalada` y `enrutado.escalada_por_tests`.
- [x] En DeepSeek, fijar siempre `thinking` y `reasoning_effort` de forma
      explícita: por defecto razona en alto hasta para tareas triviales. Toda
      llamada de Weave a Hermes lleva `--reasoning` (`enrutado.razonamiento`);
      sin esfuerzo válido, no se lanza. Las auxiliares de Hermes no pasan por
      Weave (ver la nota del 20-12-2026).
- [x] Respetar la marca `sensible`: esas tareas no salen a DeepSeek. La tabla,
      la elección a mano, el orquestador y la escalada pasan por
      `proveedores.permitido`.
- [x] Tasa de éxito por (clase, modelo, esfuerzo) con conteo suavizado:
      (éxitos + 1) / (intentos + 2). `weave/exito.py`, `python -m weave exito`
      y `GET /api/exito`.

Hecho cuando: el gasto semanal baja respecto a la fase 2 sin que suban los
reintentos.

### Tabla de enrutado de partida

| Clase de tarea | Modelo | Esfuerzo |
|---|---|---|
| Clasificar, extraer, titular, mensajes de commit | Haiku 5.5, o DeepSeek Flash sin razonamiento | `low` |
| Exploración y búsqueda | Haiku 5.5 o DeepSeek Flash | `low` a `medium` |
| Ediciones mecánicas, código desde un plan, arreglos con tests | DeepSeek V4-Pro o Sonnet 5.5 | `medium` |
| Bucle principal de trabajo | Sonnet 5.5 u Opus 5.5 | `medium` |
| Depuración difícil, arquitectura | Opus 5.5 | `high` |

Haiku 5.5 se usa solo con prompts de hasta 100k tokens; por encima, DeepSeek
Flash. Es una tabla inicial: los conteos de la fase 3 la corrigen.

## Fase 4 — Cola, presupuestos y horarios

- [x] Presupuesto por tarjeta: tope en dólares y tope de turnos. Al llegar, el
      agente para y pregunta. `weave/presupuesto.py`; `/presupuesto` en el
      cliente y de fábrica en ajustes.
- [x] Cola ordenada por afinidad de caché: las tareas del mismo proyecto y
      mismas herramientas van seguidas. `weave/cola.py` (`ordenar`,
      `Despachador`); `/cola` en el cliente.
- [x] La cola conoce la hora UTC y no suelta trabajo de DeepSeek en hora pico.
      `cola.retenida`; se apaga en ajustes y `[Y]` lanza una tarea ya.
- [x] `Instructions/horarios.yaml` (tarea, modelo, cron, prompt) compilado a
      jobs de cron de Hermes. Es convención propia, no un estándar.
      `python -m weave horarios [--aplicar]`. **Sin probar contra un Hermes
      real** (ver la nota del 20-12-2026).
- [x] Usar el kanban que Hermes ya trae en vez de construir uno.
      `weave/kanban.py` y `/tablero`: se lee y se apuntan tarjetas. **Sin
      probar contra un Hermes real.**
- [x] Estimación previa de una cola: rango bajo, típico y alto, nunca una cifra.
      `cola.estimar` (percentiles 25, 50 y 90 de tus tareas ya hechas).

Horas pico de DeepSeek en UTC-5 (tarifa doble): domingo a jueves de
20:00 a 23:00, y lunes a viernes de 01:00 a 05:00. El día laboral es valle.

## Fase 5 — Banco de pruebas y ponytail

- [ ] Reunir en `bench/` entre 20 y 30 tareas reales ya resueltas, con sus tests.
      **Del usuario.** Está el formato (`bench/README.md`), dos tareas de
      ejemplo que no cuentan y `python -m weave banco importar N`, que
      convierte una tarea ya resuelta del cliente en una del banco.
- [x] Corredor que ejecuta el banco con una configuración y guarda los resultados.
      `weave/banco.py`: `python -m weave banco correr` y `banco informe`.
      Probado con el Hermes falso; ninguna corrida con modelos de verdad.
- [ ] Probar ponytail en tres brazos: sin reglas, con reglas en Claude, con
      reglas en DeepSeek. Varias ejecuciones por brazo. **Del usuario:** los
      brazos están en `bench/brazos.yaml`; falta poner las reglas en
      `bench/reglas/ponytail.md` y gastar las ejecuciones.
- [ ] Decidir por ruta dónde queda activo. Con el informe por pares y por
      clase delante.

Hasta terminar esta prueba, **no copiar reglas de ponytail en `AGENTS.md`**:
contaminaría el brazo de control. No existe ninguna medición publicada de
ponytail en DeepSeek ni en Hermes; esta sería la primera.

## Fase 6 — Panel web y tutorial

- [x] Panel local que lee `data/weave.db`: gasto en vivo, proyectos, progreso,
      cola y tablero. El tablero es el kanban de Hermes, sin probar contra un
      Hermes real.
- [x] Fondo de caracteres en canvas que reacciona al mouse. Hecho con el diseño
      del usuario («WEAVE ASCII TUI»), ya conectado al cliente: océano ASCII que
      cambia de color y oleaje según el estado de la tarea.
- [x] Progreso calculado sobre tareas verificadas por tests, no sobre lo que
      el agente dice haber terminado (`weave/progreso.py`).
- [x] Tutorial guiado de "crea tu primer proyecto" con el coste visible
      (`weave/tutorial.py`, `/tutorial`).

## Fase 7 — Ejecutables por GitHub Actions

Pedida por el usuario el 20-12-2026: un ejecutable por sistema (Windows, macOS
y Linux en Debian y Arch), armado por GitHub Actions.

- [x] Generador de instaladores nativos a partir del paquete para compartir
      (`instalar/instaladores.py`): `.exe` de Windows (Inno Setup), `.dmg` de
      macOS, `.deb` y paquete de Arch (`weave-cli`).
- [x] Flujo `Instaladores` (`.github/workflows/instaladores.yml`) en verde:
      arma los cuatro, cada uno en su sistema, y simula la instalación.
- [x] Del usuario: una release de verdad (`instalar/publicar.py X.Y.Z`) con
      los cuatro instaladores adjuntos por el flujo. Hecha el 20-12-2026:
      `v0.4.0`, con `.exe`, `.dmg`, `.deb`, paquete de Arch, `SHA256SUMS.txt`
      y el ZIP (comprobado por la API de GitHub; el flujo de la release, en verde).
- [ ] Del usuario: instalar de verdad con cada uno en una máquina real.

## Fase 8 — Términos de Nous Research e independencia de Hermes

Pedida por el usuario el 20-12-2026, como última fase: comprobar si Weave choca
con alguna política de Nous Research (los creadores de Hermes) e intentar que
Weave no dependa de Hermes.

- [x] Leer la licencia de Hermes Agent y los términos y la privacidad de Nous
      Research, y contrastarlos con lo que hace Weave
      (`docs/hermes-terminos.md`). No es asesoría legal.
- [x] Primer paso de independencia: el chat de solo texto sin Hermes
      (`weave/directo.py`, ajuste `motor_chat`), con tests contra un proveedor
      de mentira.
- [ ] Del usuario: probar el motor directo con claves de verdad (Anthropic,
      DeepSeek, OpenRouter y Gemini) y comparar el coste registrado con la factura.
- [ ] Del usuario: elegir la licencia de Weave antes de hacer público el repo.
- [ ] Llevar al motor directo lo que no usa herramientas: los títulos de las
      películas y la entrevista de módulos.
- [ ] Decidir, con el chat directo ya probado, si se escribe un agente propio
      para CODE (bucle de herramientas con la barrera dentro, sesiones y
      compresión) o se sigue sobre Hermes. Ver la recomendación en el informe.

## Aparcado a propósito

No se empieza nada de esto hasta que las fases 1 a 3 demuestren ahorro:

- **Tarjetas de acceso exclusivo.** No resuelven nada mientras no haya dos
  agentes a la vez sobre el mismo repositorio.
- **Worktree por agente y cola de integración.**
- **Evaluador de QA con modelo.** Antes van las puertas fijas (tests, linter).
- **Debate entre modelos.**
- **Animación en terminal.**

---

## Datos de partida: precios

Leídos de la documentación oficial el 24 de noviembre de 2026. USD por millón
de tokens. Verificar antes de usar.

| Modelo | Entrada | Lectura de caché | Salida |
|---|---|---|---|
| Claude Fable 5.2 | 8.00 | 0.20 | 40.00 |
| Claude Opus 5.5 | 4.00 | 0.20 | 20.00 |
| Claude Sonnet 5.5 | 2.00 | 0.10 | 10.00 |
| Claude Haiku 5.5, prompt hasta 100k | 0.10 | 0.01 | 0.50 |
| Claude Haiku 5.5, prompt sobre 100k | 0.50 | 0.05 | 2.50 |
| `deepseek-v4-pro`, valle | 0.66 | 0.022 | 1.98 |
| `deepseek-v4-pro`, pico | 1.32 | 0.044 | 3.96 |
| `deepseek-flash`, valle | 0.15 | 0.003 | 0.60 |
| `deepseek-flash`, pico | 0.30 | 0.006 | 1.20 |

- Escritura de caché en Claude: 1.25 veces la entrada (5 minutos) o 2 veces (1 hora).
- Pico de DeepSeek: 01:00–04:00 y 06:00–10:00 UTC, lunes a viernes.
- Páginas: https://platform.claude.com/en/docs/about-claude/pricing y
  https://api-docs.deepseek.com/quick_start/pricing

## Pendientes por verificar

- ~~Si Hermes corre en Windows nativo o necesita WSL.~~ Nativo, según la doc.
- ~~Qué hooks ofrece la API de plugins para capturar el uso.~~ `post_api_request`,
  con `usage` ya normalizado (ver "Notas").
- ~~Si el kanban de Hermes guarda tokens o coste por tarea.~~ No, según la doc.
- Si `post_api_request` se dispara dentro de subagentes y de jobs de cron.
- ~~Cómo pasa Hermes `thinking` a DeepSeek.~~ `--reasoning none` dio 0 tokens
  de razonamiento. No se vio la petición enviada: el hook no trae `request`.
- ~~Los `id_api` de Claude.~~ Rellenados; solo Haiku confirmado con respuesta.
- La sintaxis del cambio de esfuerzo por mensaje en Claude.
- Si Antigravity puede bloquear ediciones con sus hooks.

## Primera sesión sugerida

Abrir esta carpeta con Claude Code y pedir:

> Lee PLAN.md. Trabaja la fase 0: averigua en la documentación oficial cómo
> instalar Hermes Agent en esta máquina y dame los pasos antes de ejecutar nada.

## Notas

El historial detallado de fases anteriores y sesiones cerradas está en `docs/historial.md` (abrir solo bajo demanda).

### 20-12-2026, auditoría, seguridad, Gemini API y limpieza

- **Motor directo con Google Gemini** (`weave/directo.py`, `Instructions/proveedores.yaml`): protocolo nativo `streamGenerateContent?alt=sse`, clave en cabecera `x-goog-api-key`, `thinkingConfig.thinkingLevel` (Gemini 3/4), `thoughtSignature` multiturno y normalización de `usageMetadata`.
- **Endurecimiento de seguridad** (`tests/test_seguridad.py`): aislamiento de datos de módulos en `data/modulos/datos/` + `IDS_RESERVADOS`, aislamiento de iframe único en `panel.html`, corrección de carrera `None` en `weave/hermes_plugin`, protección retroactiva de `.weave-sensible` en `marca_de_tarea`, symlinks de `index.html`, `_SECRETO`, `barrera.py`, `guardian.py` y redirecciones HTTP bloqueadas.
- **Limpieza (Issue #1):** eliminados `weave.png`, archivos históricos de `bugs/`, `docs/comparativa-almagre.md`, `.claude/launch.json` y la vista obsoleta «comparativa» (`/peli/`); `bugs/` añadido a `.gitignore`; notas históricas movidas a `docs/historial.md`.

### 20-12-2026, verificación completa tras la 0.4.0 (pedido del usuario)

- **Tests:** 624 en verde antes de tocar nada, y cada uno de los 52 archivos también por
  separado. Los 12 saltados son todos de PowerShell: solo corren en Windows. La integración
  continua solo corre tres módulos de tests y en Linux, así que ni la suite entera ni esos 12
  corren nunca en GitHub.
- **Regresión encontrada y arreglada:** `instalar/windows/paquete/instalar-paquete.ps1` perdió
  su BOM en el commit de Gemini. PowerShell 5.1 lo lee entonces como ANSI: el instalador
  funciona, pero sus mensajes con acentos salen rotos. **La 0.4.0 publicada lo lleva así.**
  Test nuevo que corre en cualquier sistema (`TestCodificacionDeLosScripts`).
- **Gemini en el motor directo**, contrastado con la documentación de Google
  (`streamGenerateContent`, `x-goog-api-key`, `usageMetadata`, `thoughtSignature`): bien.
  Arreglado el esfuerzo: con «none» no se mandaba nada y Gemini razonaba con su nivel por
  defecto (`high` en Neon, Helium e Hydrogen), al revés de lo que hace Weave en todo lo demás;
  y había niveles que el modelo no admite (`minimal` en 3.8 Flash o 3.1 Pro). Ahora sale de la
  tabla de niveles por modelo (`directo._NIVELES_GEMINI`, con su fuente y fecha).
- **Sin conflicto entre proveedores:** una conversación que empieza en Gemini y sigue en
  Anthropic o DeepSeek no les manda la firma de Gemini ni su cabecera (test nuevo).
- **Sin comprobar:** ninguna llamada con claves de verdad a ningún proveedor (Gemini incluido);
  Gemma por la API de Gemini; el instalador en un Windows real.
- **Queda para decidir:** Google trata `generateContent` como API heredada (sigue soportada;
  la nueva es «Interactions»). El tope de salida del motor directo (16 000 tokens) incluye el
  razonamiento en Gemini y en Claude: una respuesta larga con esfuerzo alto puede cortarse.
  DeepSeek por el motor directo sigue sin recibir el esfuerzo (ya se avisa en pantalla).

### 20-12-2026, Gemini entre los permitidos para proyectos sensibles (decisión del usuario)

- `registro.PROVEEDORES_SENSIBLES` pasa a `("anthropic", "gemini")`: un proyecto
  `.weave-sensible` puede usar Gemini por la API de Google con clave sin autorizarlo a mano.
  Solo ese proveedor: Vertex, Google AI Ultra y los Gemini que sirve OpenRouter siguen fuera.
- Los mensajes ya no dicen «solo Claude»: salen de la lista (`proveedores.nombres_sensibles`,
  `nombresSensibles` en el cliente). El enrutado automático no cambia: la tabla no tiene
  modelos de Gemini, así que solo llega a él quien lo elige a mano o lo pone en el equipo.
- **Riesgo que queda a cargo del usuario:** con la cuota gratuita de la API de Gemini, Google
  usa lo que recibe para mejorar sus productos y puede leerlo una persona; sus términos piden
  no mandar ahí nada sensible (https://aistudio.google.com/docs/terms, leídos el 20-12-2026).
  Con facturación activa en el proyecto de Google Cloud, no lo usa. Weave no sabe qué cuota
  tiene la clave. Para volver atrás: quitar `"gemini"` de esa tupla.

### 20-12-2026, desinstalador completo (pedido del usuario)

- `instalar\windows\desinstalar.ps1` y `instalar/macos/desinstalar.sh` ya existían, pero se
  quedaron en lo que instalaba la primera versión. Ahora: se niegan con tareas trabajando
  (`-Forzar`), preguntan antes (`-Si`), cierran guardián, cliente y ventana (el guardián primero:
  si no, levanta el cliente otra vez), y quitan tarea programada o LaunchAgent, accesos, comando
  y PATH, lanzadores, entorno de la ventana, copias de rescate, plugin y los jobs `weave-*` de
  `hermes cron` (los corre Hermes: seguirían gastando con Weave quitado).
- **Lo enlazado no se toca:** la copia de rescate enlaza su `data` con la de verdad y el plugin
  es un enlace al código. Los enlaces se quitan sin entrar en ellos; hay un test con uniones de
  verdad en cada sistema.
- `-Todo` / `--todo` borra además `data/`, los registros y `skills/workshop` de Hermes. Nunca
  Hermes, el `.env`, los proyectos, sus `.weave-ramas`, `Weave-modulos`, `Weave-peliculas` ni la
  carpeta del código: al terminar dice dónde queda cada cosa.
- **Sin comprobar:** una desinstalación de verdad en un equipo (solo simulada en este, y de
  verdad en carpetas temporales); nada en un Mac ni en Linux reales; `hermes cron remove` y
  `hermes gateway uninstall` contra un Hermes real.
- **Queda:** el instalador de Inno Setup no registra desinstalador (`Uninstallable=no`), así que
  Weave no sale en «Aplicaciones instaladas» de Windows: se desinstala con `desinstalar.cmd`.

### 21-12-2026, módulos desinstalables y Cine como módulo (pedido del usuario)

- **Vitales:** Chat, Code, Upgrades y Ajustes (`modulos.VITALES`) no se pueden desinstalar; el
  servidor lo rechaza y la vista de módulos no les pone botón. Todo lo demás, sí.
- **Cine sale de la barra fija.** Es un módulo integrado (`modulos.INTEGRADOS`): viene instalado,
  su pestaña está con las de los módulos y se desinstala y reinstala desde `[≡ módulos]`.
  Desinstalado: sin pestaña, `/api/cine/*` contesta 404, las tareas de películas se ven en CODE
  y no cargan la skill. No se borra nada (`Weave-peliculas`, ramas, `data/cine`). El estado vive
  en `data/modulos/desinstalados.json`.
- **Por qué integrado y no una carpeta de `Weave-modulos`:** Cine lanza tareas y carga una skill
  en Hermes, y el contrato de los módulos no deja lanzar tareas ni gastar. Moverlo allí pedía
  abrir ese contrato; queda como decisión aparte.
- **Módulos del proyecto:** `POST /api/modulos/<id>/desinstalar` los quita de `main` con un
  commit; antes guarda lo que hubiera sin guardar, así que el código se recupera del historial.
  Retira la aprobación del backend y lo saca de `.workshop-instalados`; sus datos no se tocan.
  Se niega con tareas trabajando en el proyecto de módulos.
- Los ids de las secciones (`chat`, `code`, `upgrades`, `ajustes`, `cine`) quedan reservados:
  ninguna carpeta de módulos puede llamarse así.
- **Rama `claude/sweet-cori-x78klc` (un origen por módulo):** ya chocaba con `main` en
  `servidor.py`, `panel.html`, `tests/test_modulos_api.py` y `PLAN.md` antes de este cambio (sale
  de la 0.3.0). Este cambio toca otras zonas de esos archivos, pero hay que rebasarla igual.
- **Sin comprobar:** el flujo en la instalación de verdad (solo en un cliente de prueba con datos
  temporales y en los tests); desinstalar un módulo instalado desde el Workshop real.
- **Queda:** borrar los datos de un módulo desinstalado es a mano (`data/modulos/`).

### 21-12-2026, probar los modelos gratuitos desde Ajustes (pedido del usuario)

- **Qué:** en AJUSTES → «gratuitos de openrouter hoy», el botón «probar los N modelos» manda un
  «hola» a cada gratuito del catálogo y pone al lado de cada uno si responde (y en cuánto) o el
  motivo del fallo. Avisa de lo que tarda, enseña el avance y se puede parar.
- **Cómo:** `weave/prueba_modelos.py`, un hilo del servidor que usa el motor directo
  (`directo.llamar`, con `espera` de 60 s): sin Hermes, sin sesión, sin tarea y sin proyecto.
  Nunca dos a la vez y 30 s entre uno y otro, como pidió el usuario, para no chocar con los
  límites de OpenRouter. Lo último queda en `data/prueba_modelos.json`.
- **Decisiones:** solo se prueban los gratuitos de OpenRouter (es la lista donde lo pidió); no se
  apunta en `runs` (cuestan 0 y no son trabajo de ningún proyecto); una clave rechazada corta la
  prueba en el primer modelo; el cliente solo pregunta el estado cada 5 s (12 s en ahorro) y
  solo mientras hay prueba en marcha.
- **Sin comprobar:** contra OpenRouter de verdad (los tests y la prueba visual usan respuestas
  falsas; lanzarla gasta los límites del usuario y lo decide él). Que un modelo conteste aquí no
  prueba que funcione por Hermes en CODE: esto va directo a la API.
- **Queda:** probar también favoritos o modelos de pago sería otro botón; hoy no.

### 21-12-2026, fondo de CODE: las ramas ya no se despegan con el viento (pedido del usuario)

El viento se calculaba por rama según su profundidad, así que cada rama se apartaba distinto que su madre y se veía un hueco en la unión. Ahora va por nudo (`cfMece`, `cfTramo` en `panel.html`): una rama empieza donde acaba su madre y el pie no se mueve. Test: `tests/test_fondo_code.py` (`test_con_viento_cada_rama_sigue_pegada_a_su_madre`).

### 22-12-2026, revisión general de errores y README (pedido del usuario)

- **Ejecutor:** con los tests corriendo, la tarea ya salía «lista» y aceptaba otra orden: dos agentes en
  la misma carpeta. Ahora se rechaza hasta que acaban, y una tarea se toma con un cambio de estado
  atómico (`tareas.pasar`), también en la cola. Si la primera vuelta muere sin abrir sesión, la
  siguiente lleva el encargo entero (relevo) y no solo «continúa».
- **Tests colgados:** al pasar del tiempo se mata el árbol de procesos, no solo la shell. En Windows va
  con `taskkill /T`.
- **Otros:** plan del orquestador con código dentro; `/escalar` desde Fable; un ajuste no válido ya no
  devuelve los demás a fábrica; repetir el alta no pisa el comando de tests; avisos del motor directo.
- **Rendimiento:** medido con 400 tareas y 100.000 llamadas, la lista del cliente tarda unos 90 ms y lo
  demás menos de 65 ms. No se cambió nada.
- **README.md:** `tests/test_readme.py` comprueba que sus comandos y enlaces existen.
- **Sin comprobar:** Windows y macOS de verdad (se probó en Linux) y un Hermes real.
