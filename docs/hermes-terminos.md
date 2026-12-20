# Hermes Agent y Nous Research: licencia, términos y dependencia

Revisión del 20 de diciembre de 2026 (fase 8 de `PLAN.md`). La pidió el usuario:
comprobar si Weave choca con alguna política de Nous Research, los creadores de
Hermes, y ver cuánto se puede independizar Weave de Hermes.

**Esto no es asesoría legal.** Es una lectura de los textos públicos hecha por un
agente. Las citas en inglés son literales; lo demás es resumen. Antes de publicar
Weave o de cobrar por él, que lo mire una persona que sepa de licencias.

## Qué se leyó

| Documento | Dirección | Estado |
|---|---|---|
| Licencia de Hermes Agent | `raw.githubusercontent.com/NousResearch/hermes-agent/main/LICENSE` | leída |
| README y `SECURITY.md` del repositorio | `github.com/NousResearch/hermes-agent` | leídos |
| Documentación de Hermes | `hermesagent.com/docs` (a donde redirige `hermes-agent.nousresearch.com/docs`) | instalación, proveedores, FAQ y ajustes avanzados |
| Términos del servicio de Nous | `portal.nousresearch.com/terms` («Last update: November 10, 2026») | leídos enteros |
| Política de privacidad de Nous | `portal.nousresearch.com/privacy` («Last Updated: November 10, 2026») | leída entera |
| Portada de Nous Research | `nousresearch.com` | leída; el pie solo enlaza «Terms» y «Privacy» |
| Instaladores | `install.sh` e `install.ps1` en `hermes-agent.nousresearch.com` y en `hermesagent.com` | los cuatro responden; solo se leyó el principio |

**Sin leer o sin confirmar:** el árbol completo del repositorio de Hermes (podría
haber un archivo de marca que no esté enlazado); el contenido entero de los
instaladores; las páginas de plugins y de seguridad de la documentación;
`portal.nousresearch.com/tos` (respondió 429); si las «métricas compartidas» de
Hermes vienen encendidas de fábrica; los términos de Anthropic, DeepSeek y
OpenRouter, que son otro asunto y no se han revisado aquí.

## Qué dicen

### La licencia de Hermes Agent

MIT, «Copyright (c) 2025 Nous Research». La única condición del texto MIT es
conservar el aviso de copyright y el de permiso «in all copies or substantial
portions of the Software». No pone límites al uso comercial ni al campo de uso.

El archivo añade una sección propia, «Third-Party Credentials and Fork Notice»:
los forks y las redistribuciones «need their own Google Cloud OAuth client» y
«must not reuse Nous Research's Google Cloud OAuth Client ID»; la licencia «does
not grant permission to reuse Nous Research's registered client credentials».

### Los términos del servicio (Nous Portal)

Cubren los servicios de Nous: el Portal, la API de inferencia, Forge, el chat de
`hermesagent.com` y la tienda. El programa Hermes Agent que uno descarga no está
en esa definición, y el texto no dice cómo se relaciona con la licencia MIT.
Lo que más toca a una capa de orquestación, si se usa el Portal:

- 10.2(3): sin permiso escrito no se pueden usar los servicios «by means of
  programs that send them automatic enquiries or requests, unless such program
  has been made available by Nous Research».
- 10.1(7): no saltarse «any usage limit, rate limit or access control».
- 10.2(1): no revender ni poner los servicios a disposición de terceros.
- 10.1(4): no usar los servicios para «develop or improve any competing
  artificial intelligence or machine learning product or service».
- 12.1: prohibida la explotación comercial de los «Nous Research Materials»
  (que incluyen «computer code, software, services») sin permiso escrito.
- 12.3: Nous puede usar los datos del servicio (entradas, salidas, uso) para
  entrenar y mejorar modelos y cederlos a terceros; con «Privacy Mode» no guarda
  ni usa para entrenar las peticiones de inferencia.
- Marca: los nombres y marcas de Nous Research son suyos y se reservan todos los
  derechos no concedidos. No hay guía de marca publicada.

### La política de privacidad

Incluye a «Hermes Agent» entre los servicios. Puede compartir entradas, salidas
y datos de uso con afiliados y proveedores de modelos para entrenar y evaluar.
El «Privacy Mode» no alcanza a los proveedores de modelos de terceros, que
tratan los datos con sus propias condiciones.

### Telemetría de Hermes

La FAQ de la documentación dice: «Hermes Agent does not collect telemetry, usage
data, or analytics» y «API calls go only to the LLM provider you configure». Los
ajustes avanzados nombran `telemetry.shared_metrics.endpoint`
(`https://telemetry.nousresearch.com/v1/telemetry`), «Destination for shared
metrics if enabled». No se confirmó si viene encendido ni cómo se apaga.

## Weave frente a cada punto

| Qué hace Weave | ¿Choca? |
|---|---|
| No es un fork ni lleva código de Hermes. El paquete y los instaladores no traen nada de Hermes (`instalar/empaquetar.py`). | No. La condición de aviso de la MIT es para copias; Weave no copia. |
| Instala Hermes con su instalador oficial, solo si falta y si el usuario dice que sí. | No se encontró ninguna condición para eso. |
| Llama a la orden `hermes` (chat, cron, kanban, gateway) y le añade un plugin de usuario (`weave-registro`). | La licencia no limita el uso. `SECURITY.md` avisa de que un plugin corre con todos los permisos del agente: revisarlo es cosa de quien lo instala. |
| Reconoce la salida de Hermes con unas pocas cadenas cortas (`weave/captura.py`). | No es una «porción sustancial» del programa. Si algún día se copiara código de Hermes, habría que añadir su aviso MIT. |
| No usa el cliente OAuth de Google de Nous ni ninguna credencial suya. | No. Esa sección es para forks y redistribuciones. |
| Nombra «Hermes» y «Nous Research» para decir sobre qué funciona. No usa sus logotipos ni su nombre en el de Weave. | Uso descriptivo. Sin guía de marca publicada no hay regla concreta que cumplir; por prudencia, el LÉEME del paquete dice ya que Weave no está afiliado a Nous Research. |
| De fábrica usa las claves del usuario con Anthropic y DeepSeek, y OpenRouter si se elige. No pasa por el Portal de Nous. | Los términos del Portal no entran en juego. |
| Admite `nous` (Nous Portal) como un proveedor más de Hermes, si el usuario lo elige. | Aquí sí aplican los términos del Portal, y es la zona gris: Weave manda peticiones automáticas a través de Hermes. Hermes es un programa de Nous, pero quien lo lanza es Weave; el texto de 10.2(3) no aclara ese caso. Queda sin confirmar. |
| Un proyecto sensible solo sale a Anthropic, salvo autorización manual del dueño. | Coincide con lo que piden los datos: el Portal puede entrenar con lo que recibe. `nous` no está entre los permitidos y habría que autorizarlo a mano, sabiéndolo. |

## Conclusión

1. **Con la licencia de Hermes no se encontró ningún conflicto.** Weave usa
   Hermes; no lo copia, no lo modifica y no lo redistribuye.
2. **Los términos del Portal solo cuentan si se usa el proveedor `nous`.** Con
   ese proveedor hay tres cosas que mirar antes: las peticiones automáticas
   (10.2(3)), no usarlo para trabajar en un producto de IA que compita con Nous
   (10.1(4)) y que los datos pueden usarse para entrenar salvo con «Privacy
   Mode» (12.3). Es decisión del usuario y de su cuenta, no de Weave.
3. **Obligaciones que nacerían si un día se empaqueta Hermes dentro de Weave:**
   incluir su licencia MIT y no reutilizar el cliente OAuth de Google de Nous.
   Hoy no se hace: el paquete sale del repositorio de Weave (`git archive`),
   que no contiene código de Hermes.
4. **Weave no tiene licencia propia.** El repositorio es privado y sin archivo
   `LICENSE`, así que todos los derechos están reservados. Antes de hacerlo
   público hay que elegir una; es decisión del usuario.
5. **Dirección del instalador.** Weave usa
   `hermes-agent.nousresearch.com/install.sh` (y `.ps1`). Responde y sirve el
   instalador, pero la documentación oficial ya da `hermesagent.com/install.sh`.
   No se cambió: si el subdominio antiguo deja de responder, es una línea en
   `instalar/macos/instalar.sh` y otra en `instalar/windows/instalar.ps1`.

## Independencia de Hermes

### Qué es de quién, hoy

| De Hermes | De Weave |
|---|---|
| El bucle de agente y las herramientas (archivos, terminal, web) | El enrutado y la escalada por tests |
| Las sesiones (`--resume`) y la compresión de contexto | Las ramas, el guardado y los tests de cada tarea |
| Las skills | El registro de coste, los presupuestos y la cola |
| El acceso a decenas de proveedores, también por OAuth | La barrera y la regla de lo sensible |
| `hermes cron` (horarios) y el kanban | El cliente, los módulos, el workshop y el cine |
| El gateway y sus plugins | El orquestador (plan, pasos y revisor) |

### Lo que se hizo en esta fase

El **motor directo** (`weave/directo.py`): el chat de solo texto puede hablar con
la API del proveedor sin pasar por Hermes. Se enciende en AJUSTES («chat sin
hermes») o con `motor_chat: directo`. Vale para Anthropic, DeepSeek y OpenRouter,
que son los que llevan `api` y `url` en `Instructions/proveedores.yaml`.

- Habla el mismo protocolo de salida que `hermes chat --format stream-json`, así
  que el ejecutor lo lee, lo para y lo presupuesta igual que a Hermes.
- Solo librería estándar (`urllib`), sin SDK de ningún proveedor: es la regla del
  proyecto. A cambio, los reintentos y los cambios de la API hay que seguirlos a
  mano.
- La clave sale del entorno o del `.env` de siempre, va solo en la cabecera y se
  tacha de cualquier mensaje de error.
- Cada llamada queda en `runs` con los tokens que devuelve el proveedor y la
  misma cuenta de coste (una estimación).
- Un proyecto sensible no sale por aquí a un proveedor que no esté permitido o
  autorizado a mano.
- De fábrica sigue mandando Hermes.

### Lo que falta, por orden

1. **Probar el motor directo con claves de verdad** (lo hace el usuario): una
   conversación con cada proveedor y comparar el coste registrado con la factura.
   Sobre todo los identificadores de modelo de DeepSeek y si devuelve los tokens
   en la respuesta en directo.
2. **Lo que no usa herramientas:** los títulos de las películas y la entrevista de
   módulos son llamadas de solo texto y pueden ir por el mismo motor.
3. **El director y el revisor del orquestador:** hoy miran la rama con las
   herramientas de Hermes. Para pasarlos habría que darles el diff ya hecho en el
   texto.
4. **Un agente propio para CODE:** bucle de herramientas (leer, escribir, correr
   órdenes) con la barrera dentro, sesiones y compresión de contexto. Es
   reescribir lo que Hermes ya hace, y es donde un fallo cuesta más: hoy la
   barrera es un plugin de Hermes que bloquea la herramienta antes de correr.
5. **Horarios y tablero:** `hermes cron` pasaría al programador del sistema y el
   kanban a una tabla propia.
6. **Instalar sin Hermes:** cuando el chat directo esté probado, el instalador
   puede dejar de exigir Hermes y ofrecerlo como opción para CODE.

### Recomendación

Seguir sobre Hermes para CODE y quitar la dependencia por capas, empezando por
lo que no necesita herramientas. Ni la licencia ni los términos obligan a
independizarse: los motivos serían el control y no depender de los cambios de un
tercero, y el precio es mantener un agente propio y perder de golpe los
proveedores, las skills y la compresión de contexto que hoy vienen hechos.
