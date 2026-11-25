# Antigravity y Gemini 4 Hydrogen en Weave

Investigación del 25 de noviembre de 2026. Pregunta: ¿puede Weave conectarse por
MCP a Antigravity para mandar tareas ligeras a Gemini 4 Hydrogen y gastar de la
suscripción (Google AI Pro/Ultra) en vez de pagar por token?

## Respuesta corta

**Con la suscripción, no.** Los términos de Antigravity lo prohíben y la cuenta
puede acabar suspendida. **Con una clave de la Gemini API, sí**, y sin escribir
casi nada: Hermes ya trae Gemini (`--provider gemini -m gemini-4-hydrogen`).
Pero por API de pago Hydrogen sale unas diez veces más caro que lo que Weave usa
hoy para tareas ligeras. Su punto fuerte es **investigar en la web con Google**,
que es lo que quieres priorizar. Eso solo funciona en el nivel de pago:
incluye 5.000 búsquedas al mes y después cuesta 14 USD por cada 1.000. Además,
obliga a mostrarte los resultados con las sugerencias de búsqueda, y Hermes no
la trae: Weave tendría que llamar él mismo a la API (ver abajo).

## Tu plan: Google AI Pro gratis por tu operador

En Antigravity tienes Google AI Pro por una promoción de tu operador de
televisión e internet, y solo te aparece Hydrogen. Eso no cambia lo de los
términos: la sección 6 vale igual para planes pagados y de promoción.

Pero AI Pro trae algo que **sí se puede usar desde Weave**: créditos de Google
Cloud para la Gemini API (Google Developer Program, incluido en AI Pro desde
enero de 2026). Lo que dice Google:

| Punto | Texto oficial |
|---|---|
| Cantidad | «Google AI Pro: $10 USD per month in GenAI and Google Cloud developer credits» |
| Uso | Se pueden gastar en la Gemini API y en Google AI Studio |
| Requisitos | Perfil de Google Developer Program enlazado a la membresía de AI Pro, y una cuenta de facturación de Cloud |
| Prepago | «Using the Gemini API with Cloud billing requires a $5 minimum prepayment and balance in order to draw down promotional credits» |
| Clave | Al canjear se pueden adjuntar claves del nivel de pago |
| Caducidad | Cada crédito mensual dura 12 meses; se acumulan |
| Quién | Solo el titular del plan; no se comparte con la familia |

Sin confirmar:

- **Si un plan de operador da derecho a los créditos.** Las páginas no lo
  excluyen ni lo confirman. La condición es «an active Google AI Pro membership
  linked to your Google Developer profile». Se sabe intentando canjearlos en
  AI Studio, o preguntando a gdp-premium-support@google.com.
- **Si los créditos cubren la búsqueda con Google.** Hay una lista de exclusiones
  de créditos promocionales que no se leyó.

Con 10 USD al mes, a precio de Hydrogen, salen unos 6,6 millones de tokens de
entrada o 1,3 millones de salida. La búsqueda con Google va aparte: 5.000 al mes
incluidas en el nivel de pago.

## Lo que hay en este equipo

- **App de escritorio Antigravity 44.9.1** en `%LOCALAPPDATA%\Programs\antigravity`,
  con sesión iniciada. Datos en `~/.gemini/antigravity` y `~/.gemini/config`.
  `mcp_config.json` está vacío.
- **La CLI `agy` no está instalada.**
- La app expone `agentapi`, vía `language_server.exe agentapi`:
  - `new-conversation [--model=flash_lite|flash|pro|<id>] [--title=…] <prompt>`
  - `send-message <destinatario> <contenido>`
  - `get-conversation-metadata <id>`

  Lo usan sus propias automatizaciones (sidecars con cron).
- La app escucha en local, en `daemon/hub_*.json`: puertos HTTP/HTTPS y un
  `csrfToken`. Es la interfaz interna de la app, no una API pública.
- Hermes trae la skill opcional `antigravity-cli`, que documenta `agy -p`.
  Detalles útiles:
  - devuelve **texto plano**: no hay JSON, ni id de sesión, ni coste;
  - no tiene `--max-turns`, solo `--print-timeout`.

## Formas técnicas de conectarlo, y si están permitidas

| Vía | Cómo | ¿Usa la suscripción? | ¿Permitido? |
|---|---|---|---|
| MCP de la comunidad que envuelve `agy` (agycli-mcp, agy-agent-mcp, agy-headless-bridge…) | Hermes los carga como servidor MCP y lanzan `agy -p` | Sí | **No**: es software de terceros accediendo con el login de Antigravity |
| `agy -p` lanzado por Weave | Subproceso, como hace Weave con Hermes | Sí | **No para Weave**: la FAQ dice que meter `agy` dentro de apps o agentes de terceros no está soportado en planes de consumo |
| `agentapi new-conversation` de la app | Subproceso | Sí | **No**: mismo caso; además no devuelve la respuesta, solo crea la conversación |
| `agy acp` (protocolo ACP) | Cliente ACP | Sí | Discutido en el foro; un mensaje sin confirmar como oficial solo lo admite en un «cliente fino» sin orquestación |
| SDK de Python `google-antigravity` | Librería | Depende de la autenticación | Con login de consumo cae en el mismo caso; con clave de API, bien |
| **Gemini API con clave** (AI Studio o Vertex) | `hermes chat --provider gemini -m gemini-4-hydrogen` | No: paga por token, o nivel gratuito | **Sí**: es lo que recomienda Google |

### Lo que dicen las fuentes oficiales

- **Términos de Antigravity, sección 6.**
  - El incumplimiento: usar software, herramientas o servicios de terceros para
    acceder al servicio con OAuth de Antigravity es un incumplimiento («a breach
    of this Agreement»). El ejemplo que pone es OpenClaw.
  - El alcance: incluye usar el servicio «in connection with products not
    provided by us».
  - La consecuencia: puede llevar a la suspensión de las cuentas de Antigravity
    y Gemini CLI.
- **FAQ de Antigravity.**
  - Sobre la CLI: `agy -p` es «for direct scripting and CI workflows». Meter
    `agy` dentro de agentes o aplicaciones de terceros «is not supported under
    consumer plans».
  - Para agentes de terceros, recomienda una clave de Gemini Enterprise o de
    Google AI Studio.
- **Foro de desarrolladores de Google.** Hay respuestas de una cuenta que actúa
  como soporte, sin confirmar que sea de Google. Dicen que delegar en Antigravity
  desde un orquestador externo no está soportado con login de consumo, «even when
  sessions are visible or supervised». La alternativa que dan es una clave de la
  Gemini API.
- **Antecedente.** En febrero de 2026 Google cortó el acceso a quienes usaban
  OpenClaw con el login de Antigravity.

Weave es exactamente un orquestador externo, así que cualquier vía con tu login
de Antigravity arriesga la cuenta de Google con la que pagas la suscripción. No
lo recomiendo, ni siquiera «solo para tareas ligeras».

## Gemini 4 Hydrogen

- **Qué es.** El modelo rápido de Gemini 4, «built for rapid execution across
  diverse agentic workflows». Salió el 12 de noviembre de 2026.
- **Datos técnicos.**
  - Contexto: 1M de tokens.
  - Salida: hasta 64K tokens.
  - Niveles de razonamiento: low, medium (por defecto), high y xhigh.
  - Resultados según Google: 51 en el índice de Artificial Analysis y 57 % en
    Terminal-Bench 4.1.
- **En Antigravity.**
  - Es para suscriptores Pro y Ultra **de pago**. Las promociones a 0 USD cuentan
    como prueba y por ahora aparece «Unavailable»: hay hilos abiertos.
  - Antigravity también tiene un modo **Orchestrator** que junta Carbon (planifica)
    con Hydrogen (ejecuta), dentro de la propia app.
- **En la Gemini API:** id `gemini-4-hydrogen`.

| Nivel | Entrada /1M | Salida /1M | Caché /1M | ¿Google usa los datos para mejorar sus productos? |
|---|---|---|---|---|
| Gratuito | 0 | 0 | 0 | **Sí** |
| De pago (Standard) | 1,50 USD | 7,50 USD | 0,075 USD | No |
| Batch / Flex | 0,75 USD | 3,75 USD | | No |

  Los límites del nivel gratuito (peticiones por minuto y por día) no salen en
  las páginas de precios ni de modelos; habría que mirarlos en AI Studio con la
  clave.

### Comparado con lo que Weave usa hoy para tareas ligeras

Precios de `Instructions/precios.yaml`:

| Modelo | Entrada /1M | Salida /1M |
|---|---|---|
| claude-haiku-5-5 (auxiliar y exploracion; prompt hasta 100k) | 0,10 USD | 0,50 USD |
| deepseek-flash (prompt > 100k) | 0,15 USD | 0,60 USD |
| deepseek-v4-pro (mecanica) | 0,66 USD | 1,98 USD |
| **gemini-4-hydrogen, de pago** | **1,50 USD** | **7,50 USD** |

Para tareas ligeras, Hydrogen de pago no ahorra: cuesta unas diez veces más que
Haiku o Flash. Sí podría valer la pena:

1. **En el nivel gratuito**, solo para proyectos **no sensibles**: Google usa esos
   datos para entrenar. La regla de Weave ya manda lo sensible solo a Claude, y
   habría que mantenerlo así.
2. **Como opción de calidad** para la clase `mecanica` o como tercera opinión, si
   resulta mejor que deepseek-v4-pro. Eso lo diría el banco de tareas
   (fase 5), no la intuición.

## Prioridad del usuario: Hydrogen para investigar en la web

Pedido del usuario: usar Hydrogen sobre todo en tareas sencillas y en
**investigación en línea**, porque Gemini puede buscar con Google
(«Grounding with Google Search»).

### Lo que dice Google de esa búsqueda

| Punto | Qué dice |
|---|---|
| Nivel gratuito | **No disponible** para Hydrogen («Not available») |
| Nivel de pago | 5.000 búsquedas gratis al mes, compartidas entre Gemini 3 y posteriores; después, 14 USD por cada 1.000 |
| Unidad de cobro | Cada consulta que lanza el modelo, aunque no la cite. Una llamada puede hacer varias |
| Límite | 1.500 búsquedas al día por proyecto (ampliable en AI Studio) |
| Cómo se pide | Herramienta `{"type": "google_search"}` en el endpoint `v1beta/interactions` (cabecera `x-goog-api-key`) |
| Qué devuelve | El texto con citas (`url_citation`) y `search_suggestions`, un fragmento HTML |

### Condiciones de uso que afectan a Weave

Según la sección de grounding de los términos de la Gemini API:

- Solo en una aplicación «owned and operated by you». Weave lo es.
- Hay que **mostrar el resultado con sus sugerencias de búsqueda** (hasta 5) al
  usuario que hizo la pregunta.
- No se puede «cache, frame, syndicate, resell, analyze, train on, or otherwise
  learn from» los resultados. Sí se pueden guardar en el historial de chat del
  propio usuario, hasta dos años.
- Google guarda prompts y respuestas 30 días para generar los resultados.

Esto pesa en el diseño. Mostrar la investigación en el chat de la tarea, con sus
sugerencias, encaja. Usarla como memoria o índice de Weave, no. Pasar ese
resultado como contexto a otro modelo (Claude o DeepSeek, que siguen la tarea)
queda en zona gris: puede leerse como «analyze». Conviene que el informe vaya
al usuario y que sea él quien lo use, o leer esa cláusula con calma antes de
automatizarlo.

### Hermes no la trae

El adaptador de Gemini de Hermes no activa `google_search`: solo aparece en un
falso de sus tests. Con `--provider gemini`, Hydrogen buscaría con la
herramienta web propia de Hermes, no con Google. Para la búsqueda de Google de
verdad, Weave tendría que llamar él mismo a la Gemini API (librería estándar:
`urllib`), sin tocar Hermes.

### Diseño propuesto

- **Clase nueva `investigacion`** en `enrutado.md`. Palabras clave como
  «investiga», «busca en internet», «en línea», «última versión»,
  «documentación de»… Va a Hydrogen con búsqueda de Google si el proyecto
  **no es sensible**; si lo es, a Claude.
- **`weave/investigar.py`**: una llamada a `interactions` con `google_search`.
  - Devuelve el texto, las citas, las sugerencias y las consultas hechas.
  - Registra el coste como estimación: tokens a precio de Hydrogen, más las
    búsquedas por encima de las 5.000 del mes a 14 USD cada 1.000. Lleva la
    cuenta de las búsquedas del mes.
- **En el panel**: el informe sale en el chat de la tarea, con citas y con las
  sugerencias de búsqueda tal como manda Google. Botón «seguir con el agente»,
  que lo pasa a la tarea si el usuario quiere (ver la zona gris de arriba).
- **Tareas sencillas**: Hydrogen por Hermes (`--provider gemini`) como opción
  de las clases `auxiliar` y `exploracion` en proyectos no sensibles. Empezaría
  en sombra, porque cuesta unas diez veces más que Haiku y hay que ver si
  compensa.

## Qué haría

1. **No conectar Antigravity por MCP ni por `agy`** con tu login.
2. Para Hydrogen en Weave:
   1. En Google AI Studio, intenta canjear los créditos de AI Pro. Así se sabe
      si tu plan de operador los da: crea el perfil de Developer Program y la
      cuenta de facturación, haz el prepago de 5 USD y genera la clave de
      pago. Ponla como `GEMINI_API_KEY` en `%LOCALAPPDATA%\hermes\.env`. Sin
      facturación no hay búsqueda de Google. Ese paso lo haces tú; Weave
      nunca lee ni escribe claves en el repo.
   2. Añade Hydrogen y el precio de la búsqueda a `precios.yaml`, con su fuente.
   3. Implementa la clase `investigacion` y `weave/investigar.py` como arriba,
      con tests y con un falso de la API.
   4. Comprueba una búsqueda real y compara el coste estimado con el de
      AI Studio, como se hizo con DeepSeek.
   5. Más tarde, Hydrogen para `auxiliar` y `exploracion` en sombra.
3. Para usar la suscripción **dentro de las reglas**, abre los proyectos
   directamente en Antigravity, con su modo Orchestrator o Swarm. Ya leen
   `AGENTS.md`, así que siguen las mismas reglas que en Weave. Lo que no se
   puede es que Weave los dirija.

## Fuentes

- Términos de Antigravity: https://antigravity.google/terms
- FAQ de Antigravity: https://antigravity.google/docs/faq
- Hydrogen en Antigravity: https://antigravity.google/blog/gemini-4-hydrogen-in-google-antigravity/
- Anuncio de Hydrogen: https://blog.google/innovation-and-ai/models-and-research/gemini-models/introducing-gemini-4-hydrogen/
- Precios y modelos de la Gemini API: https://aistudio.google.com/docs/pricing · https://aistudio.google.com/docs/models
- Búsqueda con Google (grounding): https://aistudio.google.com/docs/google-search · términos: https://aistudio.google.com/docs/terms
- Créditos de AI Pro para la API: https://blog.google/innovation-and-ai/technology/developers-tools/google-cloud-credits-gdp-ai-studio/ · https://blog.google/innovation-and-ai/technology/developers-tools/gdp-premium-ai-pro-ultra/ · https://developers.google.com/profile/help/benefits · https://support.google.com/googleone/answer/14534406
- Foro, orquestadores: https://discuss.ai.google.dev/t/using-antigravity-in-so-called-software-factories-orchestrators/203556
- Foro, `agy acp`: https://discuss.ai.google.dev/t/tos-clarification-is-opencode-antigravity-acp-official-agy-acp-in-opencode-permitted-under-the-antigravity-terms-of-service/202970
- Foro, `agy --print` desde otra herramienta: https://discuss.ai.google.dev/t/is-invoking-the-official-antigravity-cli-agy-print-from-a-third-party-developer-tool-an-acceptable-use/175462
- Foro, Hydrogen «Unavailable» en Pro: https://discuss.ai.google.dev/t/gemini-4-hydrogen-unavailable-on-an-active-google-ai-pro-plan-antigravity/200664
- MCP de la comunidad (no usar con login de consumo): https://github.com/bangya96/agycli-mcp · https://github.com/a4amk/agy-agent-mcp · https://github.com/rhishi99/agy-headless-bridge
- Local: `~/.gemini/antigravity/builtin/skills/` (guía de la CLI, el SDK y la automatización) y la skill `antigravity-cli` de Hermes.
