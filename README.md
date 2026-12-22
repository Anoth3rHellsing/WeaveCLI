# Weave

Weave reparte tareas de programación entre varios modelos de IA gastando los
menos tokens posibles. Funciona sobre [Hermes Agent](https://hermes-agent.nousresearch.com/docs/)
(Nous Research): Hermes habla con los modelos y usa las herramientas; Weave
decide **qué modelo hace qué**, aísla cada tarea en su propia rama de git, corre
los tests y anota lo que cuesta.

Es un proyecto de prueba, para uso personal y en tu propio equipo. No es un fork
de Hermes: es configuración, un plugin y un cliente web local.

> Todas las cifras de coste que enseña Weave son **estimaciones**, calculadas con
> los precios de `Instructions/precios.yaml` o los que publica cada catálogo. La
> factura buena es la de tu proveedor.

## Índice

- [Qué hace](#qué-hace)
- [Instalación](#instalación)
- [Primeros pasos](#primeros-pasos)
- [El cliente](#el-cliente)
- [Cómo trabaja una tarea](#cómo-trabaja-una-tarea)
- [Cómo se elige el modelo](#cómo-se-elige-el-modelo)
- [Control del gasto](#control-del-gasto)
- [Proyectos sensibles](#proyectos-sensibles)
- [Orquestador](#orquestador)
- [Módulos, Workshop y Cine](#módulos-workshop-y-cine)
- [Comandos de terminal](#comandos-de-terminal)
- [Configuración](#configuración)
- [Seguridad](#seguridad)
- [Si algo falla](#si-algo-falla)
- [Actualizar y desinstalar](#actualizar-y-desinstalar)
- [Para desarrollar Weave](#para-desarrollar-weave)
- [Licencia](#licencia)

## Qué hace

- **Modelo barato primero.** Clasifica cada encargo con reglas simples y elige
  modelo y esfuerzo. Si los tests siguen en rojo tras un arreglo, sube el
  esfuerzo o pasa al modelo siguiente.
- **Una rama por tarea.** El agente trabaja en una carpeta aparte
  (`git worktree`). Tu rama principal solo cambia cuando tú das el visto bueno.
- **Tests obligatorios.** Se corren solos al acabar cada vuelta. Una tarea solo
  cuenta como hecha con los tests en verde.
- **Gasto a la vista.** Coste estimado por proyecto, modelo, tarea y día, con
  topes por tarea.
- **Cola con horario.** Las tareas de DeepSeek pueden esperar a que pase su hora
  pico, cuando cobra el doble.
- **Varios proveedores.** Claude y DeepSeek de fábrica; también cualquier otro
  de los que admite Hermes (`Instructions/proveedores.yaml`), incluidos los
  modelos gratuitos de OpenRouter.
- **Se mejora a sí mismo.** Weave puede programar mejoras de su propio código y
  módulos nuevos, siempre en una rama y con tu aprobación.

## Instalación

Necesitas `git`, Python 3.12 o más nuevo y Hermes Agent. El instalador comprueba
los tres y pregunta antes de instalar lo que falte.

### Con un instalador

En las [releases](https://github.com/Anoth3rHellsing/WeaveCLI/releases) hay uno
por sistema:

| Sistema | Archivo |
|---|---|
| Windows | `Weave-Setup-X.Y.Z.exe` |
| macOS | `Weave-X.Y.Z.dmg` |
| Debian y Ubuntu | `weave-cli_X.Y.Z_all.deb` |
| Arch | `weave-cli-X.Y.Z-1-any.pkg.tar.zst` |

En Linux, el paquete deja los comandos `weave` y `weave-instalar`; este último
repite la instalación en tu usuario cuando haga falta.

### Desde el código

```bash
git clone https://github.com/Anoth3rHellsing/WeaveCLI.git Weave
```

**Windows:** doble clic en `instalar\windows\instalar.cmd`.

**macOS y Linux:**

```bash
bash Weave/instalar/macos/instalar.sh
```

Para ver qué haría sin tocar nada, añade `-Simular` a `instalar.ps1` en Windows
o `--simular` en macOS y Linux. El detalle de lo que se instala y dónde está en
[`instalar/windows/LEEME.md`](instalar/windows/LEEME.md) y
[`instalar/macos/LEEME.md`](instalar/macos/LEEME.md).

### Las claves

Van en el `.env` de Hermes, **nunca en este repositorio**:

| Sistema | Archivo |
|---|---|
| Windows | `%LOCALAPPDATA%\hermes\.env` |
| macOS y Linux | `~/.hermes/.env` |

```
ANTHROPIC_API_KEY=…
DEEPSEEK_API_KEY=…
OPENROUTER_API_KEY=…
```

Pon solo las de los proveedores que uses. El nombre de cada variable está en
`Instructions/proveedores.yaml`.

## Primeros pasos

1. Abre Weave: el acceso del Escritorio o `weave app`. Se abre en su propia
   ventana; si falta `pywebview`, en el navegador. La dirección es
   <http://127.0.0.1:8765>.
2. Pulsa `p` (proyectos) y da de alta una carpeta. Weave prepara lo que falte:
   git, un `.gitignore` básico, el commit inicial y el comando de tests si lo
   detecta. También puedes clonar un repositorio de GitHub.
3. En CODE, escribe qué quieres y pulsa Enter.
4. Cuando acabe, mira los cambios (`v`) y los tests (`t`). Si te convence,
   fusiona (`m`); si no, descarta (`x`).

`/tutorial` te guía por estos pasos y enseña el coste en cada uno.

## El cliente

### Pestañas

| Pestaña | Para qué |
|---|---|
| CHAT | Conversación de solo texto, sin herramientas. No toca archivos |
| CODE | Tareas en tus proyectos |
| UPGRADES | Mejoras de Weave: módulos nuevos, su núcleo, Workshop, actualizaciones y salud |
| AJUSTES | Modelos, orquestador, escalada, topes, cola e interfaz |

Los módulos instalados, como Cine, añaden las suyas.

### Comandos del prompt

| Comando | Qué hace |
|---|---|
| `/modelo` | Elige el modelo de lo siguiente: `/modelo opus high`, `/modelo openrouter:casa/modelo:free`, `/modelo auto` |
| `/escalar` | Cambia el modelo de la tarea abierta: `/escalar`, `/escalar opus`, `/escalar opus high <mensaje>` |
| `/orquestar <encargo>` | Un modelo director reparte el encargo en pasos |
| `/presupuesto` | Tope de la tarea: `/presupuesto 2.5`, `/presupuesto vueltas 30`, `/presupuesto no` |
| `/cola` | Enseña la cola; con texto, deja el encargo en ella |
| `/parar` · `/guardar` | Para la vuelta · guarda y prueba una que acabó en error, sin llamar al modelo |
| `/tests` · `/cambios` · `/merge` · `/descartar` | Acciones sobre la rama de la tarea |
| `/proyectos` · `/gasto` · `/ajustes` · `/tablero` · `/progreso` | Abren esa vista |
| `/modulo` · `/modulos` · `/visor` | Pide un módulo nuevo · los gestiona · abre el visor de webs |
| `/nueva` · `/chat` · `/code` · `/upgrades` | Tarea nueva · cambia de pestaña |
| `/interfaz` · `/bugs` · `/tutorial` · `/reiniciar` | Cambia el aspecto · anota un fallo · tutorial · reinicia el cliente |

Los alias de modelo son `opus`, `sonnet`, `haiku`, `fable`, `pro` y `flash`.
Los esfuerzos: `none`, `low`, `medium`, `high` y `max`.

### Teclas

Funcionan cuando el cursor no está en un campo de texto.

| Tecla | Acción | Tecla | Acción |
|---|---|---|---|
| `/` o Enter | Ir al prompt | `n` | Tarea nueva |
| `b` | Barra lateral | `f` | Buscar tareas |
| `m` | Cambiar de sección | `p` | Proyectos |
| `g` | Gasto | `,` | Ajustes |
| `o` | Módulos | `k` | Workshop |
| `w` | Visor de webs | `!` | Anotar un fallo |

Con una tarea abierta y parada: `v` cambios, `t` tests, `m` merge, `e` escalar,
`l` leer el último mensaje entero, `x` descartar. Trabajando: `p` la para. Si la
última vuelta acabó en error o parada, `g` la guarda.

## Cómo trabaja una tarea

1. Weave crea la rama `weave/t<número>` en una carpeta aparte, junto a tu
   proyecto: `.weave-ramas/t<número>/<proyecto>`.
2. Lanza a Hermes con el modelo elegido. Una barrera impide al agente hacer
   push, merge, cambiar de rama o tocar otros repositorios.
3. Al acabar, guarda los cambios en un commit de la rama y corre los tests.
4. Si están en rojo, o no hay, le pide al agente que lo arregle, una vez.
5. Si siguen en rojo y el modelo lo eligió Weave, escala: más esfuerzo o el
   modelo siguiente. De fábrica, hasta 2 veces por mensaje tuyo.
6. Tú decides: seguir escribiendo, fusionar o descartar.

Al cambiar de modelo se abre una sesión nueva con un relevo: tu encargo, la
conversación y lo que hay en la rama.

## Cómo se elige el modelo

Por este orden:

1. El que elijas a mano para esa tarea.
2. El modelo fijo de AJUSTES, si apagas la selección automática.
3. La tabla de [`Instructions/enrutado.md`](Instructions/enrutado.md):

| Clase | Qué entra | Modelo | Esfuerzo |
|---|---|---|---|
| auxiliar | Titular, resumir, mensajes de commit | Claude Haiku 5.5 | low |
| exploracion | Buscar y explicar código | Claude Haiku 5.5 | low |
| mecanica | Renombrar, seguir un plan, arreglar tests | DeepSeek V4 Pro | medium |
| principal | Todo lo demás | Claude Sonnet 5.5 | medium |
| dificil | Depuración difícil, arquitectura | Claude Opus 5.5 | high |

La clase sale de palabras clave de tu mensaje. Puedes cambiar la tabla y las
palabras en ese archivo.

La escalera de `/escalar`, de barato a caro, es DeepSeek Flash → Haiku → DeepSeek
V4 Pro → Sonnet → Opus. Fable 5.2 solo entra si lo pides.

## Control del gasto

- **Registro.** El plugin de Hermes anota cada llamada en `data/weave.db`:
  tokens, caché, modelo y coste estimado.
- **Topes por tarea,** en dólares y en vueltas. Al llegar, la tarea para y
  pregunta. De fábrica no hay ninguno: ponlos en AJUSTES o con `/presupuesto`.
- **Hora pico de DeepSeek:** de lunes a viernes, de 01:00 a 04:00 y de 06:00 a
  10:00 UTC, cobra el doble. Antes de mandar algo en esas horas, Weave pregunta
  y ofrece Claude, un modelo gratuito o la cola.
- **Cola.** Las tareas salen agrupadas para aprovechar la caché y, si son de
  DeepSeek, fuera de la hora pico. De fábrica, de una en una.
- **Modo sombra.** `weave sombra` compara lo gastado con lo que habría costado
  la elección de la tabla. Es una cota: supone que el otro modelo habría acertado.

## Proyectos sensibles

Un proyecto con el archivo `.weave-sensible` en su raíz solo puede usar **Claude
por Anthropic** o **Gemini por la API de Google con clave**. Ningún otro
proveedor lo recibe, lo elija quien lo elija.

La marca se pone en `p` (proyectos). Ahí mismo puedes autorizar a mano otro
proveedor para ese proyecto. Un agente no puede hacer ninguna de las dos cosas.

Si alguna llamada de un proyecto sensible sale a un proveedor no permitido, el
informe de gasto la enseña como **fuga**.

## Orquestador

Apagado de fábrica. Se usa en un encargo con `/orquestar` o siempre desde AJUSTES.

1. Un modelo **director** lee el encargo y devuelve un plan de pasos.
2. Cada paso lo hace el modelo del miembro del equipo que le toca.
3. El director **revisa** el resultado en una sesión nueva y puede pedir hasta 3
   correcciones, en una sola ronda.
4. Los tests se corren una vez, al final.

## Módulos, Workshop y Cine

- **Módulos:** pestañas propias que programa un agente. `/modulo` hace una
  entrevista corta, te enseña la especificación y lanza la tarea. Viven en un
  proyecto aparte, `Weave-modulos`. Si un módulo trae código de servidor, no
  corre hasta que apruebas ese archivo exacto.
- **Workshop:** la tienda de módulos y skills
  ([WeaveWorkshop](https://github.com/Anoth3rHellsing/WeaveWorkshop)). Se abre con `k`.
- **Cine:** películas de animación en HTML con la skill `sumi-e-canvas-film`, que
  se instala desde el Workshop. Si no lo usas, puedes desinstalarlo desde módulos.
- **Visor de webs:** enseña la página de un proyecto o de la rama de una tarea.

## Comandos de terminal

El instalador deja el comando `weave`. Desde la carpeta del repositorio,
`python -m weave` hace lo mismo.

| Comando | Qué hace |
|---|---|
| `weave app` | Abre Weave en su ventana |
| `weave panel [--puerto N]` | Arranca solo el cliente web |
| `weave reiniciar` | Reinicia el cliente; se niega con tareas trabajando |
| `weave hoy` · `weave dias N` | Gasto de hoy · de los últimos N días |
| `weave saldo` | Saldo de DeepSeek, comparado con el registro |
| `weave cuadre [--dias N]` | Coste por sesión: Weave contra Hermes |
| `weave sombra [--dias N] [--excluir P]` | Gasto real contra la elección de la tabla |
| `weave exito [--dias N]` | Tasa de éxito por clase, modelo y esfuerzo |
| `weave progreso` | Tareas verificadas por tests, por proyecto |
| `weave reclasificar PROYECTO CLASE` | Corrige a mano la clase de un proyecto |
| `weave catalogo [--refrescar] [--gratis] [--abiertos] [--proveedor P] [--buscar T]` | Modelos de OpenRouter y models.dev |
| `weave horarios [--aplicar]` | Enseña las tareas programadas, o las aplica en Hermes |
| `weave banco lista\|correr\|informe\|importar` | Banco de pruebas. **`correr` llama a modelos de verdad y se paga** |
| `weave workshop lista` | Lo que hay en la tienda |
| `weave workshop publicar modulo ID` · `… skill CARPETA` | Publica en la tienda |
| `weave version` · `weave actualizar` | Versión instalada y última · la instala |

Sin argumentos, `weave` enseña el gasto de hoy en la terminal.

## Configuración

| Archivo | Qué decide |
|---|---|
| `Instructions/enrutado.md` | Clases de tarea, palabras clave, modelo y esfuerzo |
| `Instructions/precios.yaml` | Precios por modelo y hora pico, con su fecha de verificación |
| `Instructions/proveedores.yaml` | Proveedores, el nombre de su clave y su color |
| `Instructions/horarios.yaml` | Tareas programadas |
| `data/ajustes.json` | Lo que cambias en AJUSTES |

`data/` guarda también la base de datos y no se versiona.

En AJUSTES está además el **chat sin Hermes**: manda los chats de solo texto
directamente a la API de Anthropic, DeepSeek, OpenRouter o Gemini. CODE siempre
usa Hermes.

Variables de entorno opcionales:

| Variable | Para qué |
|---|---|
| `HERMES_HOME` | Carpeta de datos de Hermes |
| `WEAVE_HERMES` | Ruta del ejecutable de Hermes |
| `WEAVE_MODULOS` · `WEAVE_CINE` | Carpetas de los módulos y de las películas |
| `WEAVE_NAVEGADOR` | Navegador que usa el visor para sus capturas |
| `WEAVE_REPO` · `WEAVE_WORKSHOP` | Repositorios de actualizaciones y de la tienda |

## Seguridad

- El cliente solo escucha en `127.0.0.1` y rechaza peticiones de otros sitios web.
- Los módulos y las webs del visor se sirven en otro puerto (el del cliente más
  uno), separados de su API.
- Weave no pide tus claves ni las guarda, y no las imprime.
- Un agente no puede subir a GitHub. Traer y subir la rama de un proyecto lo
  haces tú desde `p`, y nunca se fuerza.
- La barrera de comandos reduce accidentes, pero no es un entorno aislado: el
  agente corre con los permisos de tu usuario. No le des encargos que no le
  darías a alguien sentado en tu equipo.

## Si algo falla

| Síntoma | Qué hacer |
|---|---|
| Una vuelta acabó en error o parada | `g` o `/guardar`: guarda lo hecho y corre los tests sin pagar otra vuelta |
| No aparece el gasto | El plugin no está cargado: `hermes gateway restart` |
| Un cambio de Weave no se nota | `weave reiniciar` |
| Weave no arranca | El guardián prueba sin módulos y, si no basta, con una copia de rescate. Abre UPGRADES → salud |
| Quiero ver qué pasó al arrancar | `python guardian.py estado` |

El registro del cliente está en `.weave/panel.log`, dentro de tu carpeta de usuario.

## Actualizar y desinstalar

```bash
weave actualizar
```

Trae la última versión y reinicia. Si tu copia tiene mejoras propias, las
conserva; si chocan con las nuevas, no toca nada y te lo dice.

Para desinstalar en Windows, `instalar\windows\desinstalar.cmd`. En macOS y Linux:

```bash
bash instalar/macos/desinstalar.sh
```

Quita el arranque, los atajos, el plugin y las tareas programadas de Weave. No
toca Hermes, tus claves, tus proyectos ni el código. Los datos de `data/` se
quedan, salvo con `-Todo` o `--todo`. Con `-Simular` o `--simular` solo enseña lo
que haría.

## Para desarrollar Weave

Python con la librería estándar, sin dependencias. La única opcional es
`pywebview`, para la ventana propia.

```bash
python -m unittest discover -s tests -t .
```

Los tests usan un Hermes de mentira (`tests/hermes_falso.py`): no llaman a
ningún modelo ni gastan.

### Estructura

| Ruta | Contenido |
|---|---|
| `weave/` | El código |
| `weave/hermes_plugin/` | El plugin de Hermes: registra el gasto y aplica la barrera |
| `weave/vista/panel.html` | La interfaz entera |
| `guardian.py` | Arranque vigilado; no depende de `weave/` |
| `Instructions/` | Precios, enrutado, proveedores y horarios |
| `instalar/` | Instaladores, desinstaladores y publicación de versiones |
| `bench/` | Banco de pruebas para comparar configuraciones |
| `tests/` | Tests |
| `docs/` | Investigación, historial y términos de Hermes |

### Las piezas principales de `weave/`

| Archivo | Papel |
|---|---|
| `servidor.py` | API y servidor web del cliente |
| `ejecutor.py` | Lanza las vueltas de Hermes, corre los tests y escala |
| `ramas.py` | Ramas, worktrees, commits y fusiones |
| `enrutado.py` | Clasifica encargos y elige modelo |
| `orquestador.py` | Plan, pasos y revisión |
| `cola.py` · `pico.py` · `presupuesto.py` | Cola, hora pico y topes |
| `captura.py` · `registro.py` · `coste.py` | Anotan cada llamada y calculan su coste |
| `proveedores.py` · `autorizacion.py` | Qué proveedor puede recibir cada proyecto |
| `barrera.py` | Comandos prohibidos en una tarea |
| `directo.py` | Chat sin Hermes |
| `modulos.py` · `workshop.py` · `cine.py` · `visor.py` | Módulos, tienda, películas y visor |
| `salud.py` · `actualizar.py` · `reinicio.py` | Reparación, actualizaciones y reinicio |

Las reglas para trabajar en el código, también para agentes, están en
[`AGENTS.md`](AGENTS.md). El plan, las decisiones y lo pendiente, en `PLAN.md`.
Las copias instaladas desde un paquete no llevan `docs/` ni este plan.

## Licencia

[MIT](LICENSE). Hermes Agent es un proyecto aparte, con su propia licencia; la
relación entre los dos está en `docs/hermes-terminos.md`.
