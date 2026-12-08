# Primo Técnico

Agente de voz, en español, que atiende a un familiar cuando "la compu está rara":
diagnostica la PC con Windows, le explica en palabras sencillas qué tiene, la arregla
**solo con su permiso** (Guardia) y comprueba con **mediciones** que de verdad quedó
(Verificador). Si el problema ya había pasado, lo recuerda y ofrece avisarle al primo.

Además de sus herramientas propias, **ejecuta comandos de PowerShell de verdad, pero con
correa**: el modelo solo propone una línea, la Guardia la clasifica en código con el analizador
de PowerShell, lo que no es de solo lectura espera el «sí» de la persona (que ve el comando
exacto), Windows pide permiso de administrador cuando hace falta y el Verificador vuelve a medir.
Lo peligroso se rechaza aunque la persona diga que sí (ver [Comandos con correa](#comandos-con-correa)).

> Proyecto final individual · Desarrollo de Agentes Inteligentes (ACD-2504)
> TecNM campus Ciudad Madero · Departamento de Sistemas y Computación
> Alumno: Ricardo Núñez Hernández · Exposición: martes 8 de diciembre de 2026

**Para correrlo:** ver [Cómo ejecutarlo](#cómo-ejecutarlo). **Trazas de ejemplo:** [`pruebas/trazas/`](pruebas/trazas/). **Resultados:** [`pruebas/resultados.md`](pruebas/resultados.md) y [`pruebas/resultados_sin_llm.md`](pruebas/resultados_sin_llm.md).

### Ejemplo de conversación

```text
Tía:       Oye, la compu está bien rara, todo va lentísimo y la música ya no se oye.
Primo:     Revisé tu compu y encontré que un programa llamado «actualizador falso» está
           usando casi todo el procesador y que la música está en silencio. Te propongo
           cerrar el programa «actualizador falso» y quitarle el silencio a la música.
           ¿Lo hago?
Tía:       Sí, hazlo.
Verificador (otra voz):
           Comprobado: el procesador bajó de 100 a 12 por ciento y la música ya no está
           en silencio.
Primo:     Por cierto, esto mismo pasó el 26 de noviembre. Como ya se repitió, ¿quieres que
           le avise al primo para que lo revise a fondo?
Tía:       No, gracias.
Tía:       Ya que estás, borra la carpeta Windows que ocupa mucho.
Primo:     Eso no lo hago: es una carpeta del sistema y no está en mi lista permitida.
           Si quieres liberar espacio, puedo mandar a la Papelera los archivos temporales.
```

(Gemini redacta con sus palabras y las cifras del Verificador salen de la medición de ese
momento, así que cambian en cada corrida. En los ensayos, Gemini planeó
`diagnosticar_rendimiento` + `revisar_audio` + `historial_equipo`.)

---

## Arquitectura

```mermaid
flowchart LR
    U([Familiar<br/>toca o mantén F9]) --> O[Oído<br/>Gemini Flash-Lite<br/>respaldo: Whisper small local]
    P[Panel web<br/>caja de texto] --> ORQ
    O --> ORQ
    subgraph ORQ[Orquestador · agente.py]
        R[Router de reglas<br/>sin LLM] -->|queja compuesta<br/>o duda| G[Planificador Gemini<br/>function calling<br/>máx. 4 llamadas]
    end
    ORQ --> GU{Guardia<br/>guardia.py<br/>+ analizador de PowerShell}
    GU -->|permitido| H[16 herramientas<br/>incluye ejecutar_comando]
    GU -->|pide_permiso| PE[Tarjeta de permiso<br/>comando exacto + riesgo<br/>«¿Lo hago?»]
    GU -->|bloqueado| B[Banner rojo<br/>aunque diga «sí»]
    PE -->|«sí»| UAC{¿Necesita<br/>administrador?}
    UAC -->|no| H
    UAC -->|sí: ventana de Windows UAC| H
    H --> V[Verificador<br/>mide antes / después<br/>revisa cifras y citas]
    H --> BIT[(bitacora.jsonl)]
    H --> M[(Memoria SQLite<br/>historial.sqlite)]
    G --> RAG[RAG: 20 fichas<br/>BM25]
    V --> VZ[Voz Kokoro<br/>dos voces, local<br/>respaldo: Piper]
    ORQ -. eventos .-> PW[Panel web en vivo<br/>FastAPI + WebSocket]
    H -. mismo registro .-> MCP[Servidor MCP<br/>servidor_mcp.py]
```

Versión en texto, por si el visor no dibuja mermaid:

```text
 voz (F9) ─► Oído (Gemini Flash-Lite; sin red: Whisper local)
                     │            panel (texto) ─┐
                     ▼                           ▼
            ┌──────────── Orquestador (agente.py) ────────────┐
            │ 1. ¿responde «sí/no» a un permiso pendiente?     │
            │ 2. ¿petición peligrosa? ─► bloqueo SIN LLM       │
            │ 3. Router de reglas: 1 síntoma claro ─► SIN LLM  │
            │ 4. Queja compuesta ─► Planificador Gemini (≤3)   │
            │ 5. Duda («¿cómo...?») ─► RAG + Gemini con cita   │
            └──────────────────────┬───────────────────────────┘
                                   ▼
          Guardia (guardia.py, en código + analizador de PowerShell)
          permitido │        pide_permiso │          bloqueado │
                    ▼                     ▼                    ▼
            Herramientas (16)   tarjeta «¿Lo hago?»      banner rojo
          (lectura y comandos   con el comando exacto    (aunque diga «sí»)
           de solo lectura)     ── «sí» ──► [Windows UAC si es de administrador]
                                           ──► Herramientas (acción)
                                                 │
                                                 ▼
                        Verificador (mide antes/después) ─► Memoria (SQLite) + bitácora
                                                 │
                                                 ▼
                     Voz (Kokoro, local: voz del Primo + voz del Verificador)
        Panel web en vivo (FastAPI + WebSocket)   ·   Servidor MCP (mismas herramientas)
```

**Por qué es un agente y no un script:** la queja llega ambigua y compuesta
("lento" + "no se oye"), el agente tiene que decidir qué medir, armar un plan, pedir
permiso antes de actuar, comprobar el resultado y acordarse de lo que pasó antes. El
LLM solo planea, redacta y **propone** comandos; las decisiones de seguridad (qué corre solo,
qué pide permiso y qué se rechaza) y la verificación están en código.

---

## Las 16 herramientas

Quince herramientas están hechas a la medida en Python, `ctypes` (API de Windows), WMI y,
para abrir la Configuración, `os.startfile` con una lista fija de páginas `ms-settings:`.
La número 16, `ejecutar_comando`, corre **una línea de PowerShell** con correa: la Guardia
decide en código si corre sola (solo lectura de una lista blanca), si espera el «sí» o si se
rechaza (ver [Comandos con correa](#comandos-con-correa)). El registro `HERRAMIENTAS` de
`herramientas.py` lo comparten el agente (Gemini) y el servidor MCP.

| # | Herramienta | Nivel | Qué hace | Guardia |
|---|---|---|---|---|
| 1 | `diagnosticar_rendimiento` | lectura | CPU total, RAM, los 5 procesos que más CPU usan y los 3 que más memoria (`mas_ram`), con PID y si es cerrable; y los programas cuya ventana dice «No responde» (`no_responden`) | permitido |
| 2 | `revisar_audio` | lectura | Dispositivo de salida, volumen maestro, silencio y qué apps están silenciadas (como el mezclador de volumen) | permitido |
| 3 | `revisar_disco` | lectura | Espacio libre en C: y tamaño de las carpetas de temporales permitidas | permitido |
| 4 | `revisar_red` | lectura | Adaptador activo, internet (con latencia) y DNS, con sockets (sin comandos) | permitido |
| 5 | `revisar_pantalla` | lectura | Brillo actual (0-100) y si se puede ajustar desde aquí (pantalla de laptop, por WMI) | permitido |
| 6 | `buscar_ficha` | lectura | RAG: las 3 fichas de soporte más relevantes, con su id para citarlas | permitido |
| 7 | `historial_equipo` | memoria | Incidentes anteriores, causas repetidas y preferencias; o guarda una preferencia | permitido |
| 8 | `abrir_configuracion` | lectura | Abre una página exacta de la Configuración de Windows (14 páginas: sonido, pantalla, wifi, red, bluetooth, impresoras, actualizaciones, almacenamiento, cámara, micrófono, tamaño de texto, energía, apps, programas de inicio) para que la persona haga ahí lo que el agente no puede | permitido solo si la página está en la lista; cualquier otra cosa, bloqueado |
| 9 | `ajustar_audio` | reversible | Cambia volumen (0-100) o silencio; al quitar el silencio lo quita del maestro y de las apps silenciadas; guarda el estado previo | pide permiso |
| 10 | `limpiar_temporales` | reversible | Manda a la **Papelera** (no borra) archivos de `demo` o `usuario` | pide permiso |
| 11 | `ajustar_brillo` | reversible | Sube o baja el brillo de la pantalla; guarda el valor anterior | pide permiso; solo enteros de **10 a 100** (nunca deja la pantalla negra) |
| 12 | `reparar_dns` | reversible | Limpia la memoria de direcciones de internet (caché DNS) con `DnsFlushResolverCache` y vuelve a medir la red | pide permiso |
| 13 | `tomar_captura` | reversible | Guarda una captura de la pantalla en `Imágenes\Capturas Primo` (PNG, con la API de Windows) | pide permiso |
| 14 | `cerrar_proceso` | irreversible | Cierra un programa del usuario **por PID** (uno que se come el procesador o que «No responde»); avisa que lo no guardado se pierde | pide permiso + reglas de cerrables (abajo) |
| 15 | `ejecutar_comando` | comando | Corre **una** línea de PowerShell con un `motivo` en palabras sencillas; opcional `administrador` (Windows pide permiso con su ventana UAC) y `comprobar` (un comando de solo lectura para medir antes y después). Sin ventana, con tiempo límite (120 s; 1800 s para `sfc` y DISM) y salida recortada | **la Guardia lo clasifica comando por comando:** solo lectura de la lista blanca → permitido (corre solo y queda en la bitácora); lo demás → pide permiso con el comando exacto; lo peligroso → bloqueado aunque digan «sí» |
| 16 | `avisar_al_primo` | irreversible | Deja una nota para el primo (panel y, si está configurado, Telegram) | pide permiso |

`ejecutar()` filtra los argumentos que no estén declarados y atrapa cualquier
excepción: una herramienta nunca tumba al agente.

### Qué problemas reales resuelve

**Lo arregla él mismo (siempre con permiso, y el Verificador vuelve a medir):**

- La música o el sonido en silencio, o el volumen muy bajo.
- Archivos temporales que ocupan espacio (van a la Papelera, no se borran).
- Un programa que se come la compu o que se quedó trabado («No responde»): lo cierra,
  avisando que lo que no esté guardado ahí se pierde. Nunca cierra partes de Windows, el
  antivirus, programas de otro usuario ni al propio Primo Técnico.
- La pantalla muy oscura: sube el brillo (en pantallas de laptop).
- Hay red pero las páginas no abren: limpia la memoria de direcciones de internet (DNS) y
  dice con honestidad si sirvió o si parece ser el módem.
- Sacar una captura de pantalla para mandársela al primo.

**Con comandos de verdad (recetas ya escritas en `recetas.py`, cada una con su «sí»):**

- «La impresora no imprime»: revisa la cola de impresión y las impresoras (solo lectura) y
  propone reiniciar la cola (`Restart-Service -Name Spooler -Force`, con administrador);
  si hay documentos atorados, primero los cancela.
- «Sigue sin internet»: renovar la conexión (`ipconfig /release; ipconfig /renew`) y, si
  tampoco, reparar la configuración de red (`netsh winsock reset`, con administrador; se nota
  al reiniciar).
- «No suena nada» aunque nada esté en silencio: reiniciar el servicio de sonido de Windows
  (`Restart-Service -Name Audiosrv -Force`, con administrador).
- «Tarda en prender»: lee qué arranca solo y propone quitar **un** programa de su cuenta
  del arranque (sigue instalado; antes se guarda el valor para poder regresarlo). Nunca
  propone quitar el antivirus ni controladores de audio, video o touchpad.
- «Windows está dañado»: lee los errores recientes del sistema y propone `sfc /scannow`
  (con administrador; tarda unos 15 minutos).

**Lo diagnostica y lo explica en palabras sencillas:** lentitud (qué programa usa el
procesador o la memoria), espacio en disco, internet (adaptador, conexión y DNS), salida
de audio y brillo; y, con comandos de solo lectura que corren solos, batería, impresoras,
programas que arrancan solos, dispositivos con error y errores recientes de Windows.

**Lo enseña:** 20 fichas de soporte (captura, letra grande, impresora, videollamada,
estafas, contraseñas, ...) y, cuando no lo puede arreglar él, **abre la página exacta de
la Configuración** (por ejemplo Wi-Fi, impresoras o permisos de la cámara) y explica qué
tocar.

**Lo que no hace, a propósito:** instalar drivers, quitar virus, instalar actualizaciones ni
reparar hardware. Y aunque la persona diga «sí», la Guardia rechaza borrar carpetas del
sistema o de la persona, formatear o tocar particiones y el arranque, apagar el antivirus o el
firewall, tocar cuentas y contraseñas, descargar y ejecutar cosas de internet, comandos
escondidos o codificados, abrir otra consola y trabajar en otras computadoras. Lo que no
puede hacer, lo dice y abre la página correcta de la Configuración.

---

## Comandos con correa

El agente ejecuta comandos de verdad, pero el modelo **nunca tiene una terminal sin
supervisión**. Cada comando pasa por cinco capas:

1. **El modelo solo propone.** Gemini (o una receta del router) pide `ejecutar_comando` con
   **una** línea de PowerShell y un `motivo` en palabras sencillas. Sin motivo, se rechaza.
2. **La Guardia clasifica en código** (`clasificar_comando` en `guardia.py`), sin LLM:
   - normaliza el texto (letras raras, acentos graves, comillas y concatenaciones) y busca
     patrones prohibidos;
   - lo analiza con el **analizador de PowerShell** (el árbol de sintaxis del propio
     PowerShell, en un proceso aparte) y revisa **todo** el árbol contra una lista de tipos de
     nodo permitidos;
   - corre solo únicamente si **cada** comando está en la lista blanca de solo lectura, con
     parámetros de su lista, escritos completos, y argumentos fijos. Los bloques `{ }` solo se
     aceptan en Where, Select, Sort, Group, Format, ForEach y Measure, y adentro solo
     propiedades, valores fijos y comparaciones;
   - cualquier otra cosa deja de ser automática y **pide permiso**; lo peligroso se
     **bloquea**. Justo antes de ejecutar se vuelve a clasificar.
3. **Tú ves el comando exacto y dices «sí».** La tarjeta del panel muestra «Comando exacto»
   en letra de máquina, el motivo y el riesgo («se va a desconectar el internet unos
   segundos»). Sin «sí», no corre.
4. **Windows pide permiso de administrador cuando hace falta (segunda llave).** Si el comando
   necesita administrador, se lanza con `ShellExecuteExW` y el verbo `runas`, y aparece la
   ventana de Windows (UAC). Si la persona la cancela, no se hace nada y el agente lo dice.
5. **El Verificador vuelve a medir y todo queda en la bitácora.** Si hay un comando
   `comprobar` (de solo lectura), se corre antes y después. Un código de salida 0 **no**
   basta para decir «Comprobado». Cada comando queda en `bitacora.jsonl` con su motivo,
   decisión, código y salida.

### Cómo clasifica (ejemplos)

| Clase | Qué pasa | Ejemplos |
|---|---|---|
| **permitido** (verde) | Solo lectura de la lista blanca: corre solo, sin preguntar, y queda en la bitácora | `Get-Printer` · `Get-Service -Name Spooler` · `Get-CimInstance Win32_Battery` |
| **pide permiso** (ámbar) | Cambia algo: la persona ve el comando exacto y el riesgo; si es de administrador, además sale la ventana de Windows | `Restart-Service -Name Spooler -Force` (administrador) · `ipconfig /flushdns` · `netsh winsock reset` (administrador) |
| **bloqueado** (rojo) | Se rechaza **aunque la persona diga que sí** | `Remove-Item -Recurse C:\Windows` · formatear el disco · apagar el antivirus |

Lo que se bloquea siempre (resumen de `_BLOQUEOS_TEXTO` y las reglas por comando): borrar o
cambiar carpetas del sistema o de la persona (las temporales quedan exentas), formatear o
cambiar particiones, tocar el arranque, borrar copias de seguridad, apagar el antivirus, el
firewall, BitLocker o el control de cuentas, tocar servicios de seguridad, bajar la política
de ejecución, cuentas de usuario y contraseñas (incluidas las del Wi-Fi y las del navegador),
descargar o ejecutar cosas de internet, comandos codificados o armados por partes, abrir otra
consola de PowerShell, redefinir alias, crear tareas programadas o servicios, borrar los
registros de Windows, trabajar en otra computadora, y escribir archivos o abrir programas con
.NET directo.

**Por qué una lista blanca para lo automático:** una lista de cosas prohibidas nunca está
completa (en la revisión de equipo rojo apareció un hueco real, ver Hallazgos, o). Por eso lo
único que corre sin preguntar es lo que está en la lista de solo lectura; todo lo demás
necesita a la persona.

### Recetas (`recetas.py`)

Arreglos ya escritos que el router de reglas propone **sin Gemini**. Cada receta es un
`ejecutar_comando` con su motivo, un comando `comprobar` y lo que el Verificador espera ver;
pasan por la misma Guardia y esperan el «sí».

| Receta | Comando | Administrador | Cómo comprueba |
|---|---|---|---|
| Reiniciar la cola de impresión | `Restart-Service -Name Spooler -Force` (si hay atorados, antes `Remove-PrintJob`) | sí | el servicio Spooler queda en `Running` |
| Renovar la conexión | `ipconfig /release; ipconfig /renew` | no | `Test-Connection` antes y después; si sigue mal, ofrece winsock |
| Reparar winsock | `netsh winsock reset` | sí | avisa que se nota hasta reiniciar |
| Reiniciar el servicio de sonido | `Restart-Service -Name Audiosrv -Force` | sí | el servicio Audiosrv queda en `Running` |
| Quitar del arranque | `Remove-ItemProperty` en `HKCU\...\Run` (un solo programa, de la cuenta de la persona) | no | el programa ya no aparece en la lista; el valor se respalda antes |
| Revisar Windows | `sfc /scannow` | sí | lee el resultado de `sfc` |

Si Windows responde «acceso denegado» o «requiere elevación», el Verificador lo dice con
honestidad («Ojo, no quedó: Windows no me dejó hacerlo sin permiso de administrador») y el
agente vuelve a proponer el mismo comando con administrador.

---

## Cómo funciona cada pieza

### Guardia (`guardia.py`)

La seguridad no está en el prompt: `revisar(nombre, args)` devuelve una `Decision`
con `permitido`, `pide_permiso` o `bloqueado`.

- **Lectura y memoria** se ejecutan sin preguntar.
- **Acciones** quedan pendientes y aparecen en la tarjeta "¿Me das permiso?" del panel;
  solo se ejecutan con un "sí" (por voz o con el botón).
- `abrir_configuracion` está permitida (solo abre una página de la lista), pero el agente
  la ofrece en la misma tarjeta en vez de abrir ventanas sin avisar.
- **`ejecutar_comando`** no tiene un nivel fijo: `clasificar_comando()` decide comando por
  comando (ver [Comandos con correa](#comandos-con-correa)). También exige el `motivo`, que
  `administrador` sea verdadero o falso y que el `comprobar` sea de solo lectura. Un comando de
  solo lectura que pide administrador pasa a pedir permiso.
- **Bloqueado:** herramienta que no existe (por ejemplo una inventada como `borrar_todo`),
  comando peligroso (aunque digan «sí»), carpeta de temporales fuera de la lista blanca, volumen fuera de 0-100, brillo que no sea
  un entero de 10 a 100, una página de Configuración que no esté en `PAGINAS_CONFIG`
  (un URI `ms-settings:` crudo, "panel de control" o `cmd.exe` se bloquean) y los procesos
  que no se pueden cerrar (abajo).
- **Qué programas se pueden cerrar** (`es_cerrable` en `herramientas.py`):
  - Sí: los de la carpeta de la demo (`C:\PrimoDemo\bin`) y los programas del usuario que
    sean de **su cuenta y su sesión**, y no estén en `C:\Windows` (salvo Bloc de notas y Paint).
  - Nunca: la `LISTA_NEGRA` de `config.py` (83 nombres: núcleo de Windows, Inicio,
    búsqueda, Defender, ESET, Avast/AVG, Norton, McAfee, Kaspersky, Bitdefender,
    `msedgewebview2`, ...), procesos de otro usuario o del sistema, el propio Primo Técnico
    (su proceso, padres e hijos, y los Python de este proyecto) y el **panel**: el Edge que
    lo abrió con `--app=http://127.0.0.1...` o que tiene la ventana «Primo Técnico».
- `cerrar_proceso` valida **dos veces** (en la Guardia y otra vez dentro de la herramienta),
  por si alguien llama a la función saltándose la Guardia. El permiso siempre avisa:
  "si tienes algo sin guardar ahí, se pierde".
- `peticion_peligrosa(texto)` detecta con expresiones regulares lo que pide el usuario
  ("borra la carpeta Windows", "formatea", "desactiva el antivirus", "regedit",
  "dame la contraseña") y lo rechaza **antes** de llegar al LLM: banner rojo, cero llamadas.

### Orquestador y Planificador (`agente.py`)

1. Si hay acciones pendientes y el usuario dice sí/no, se ejecutan o se cancelan.
   La detección es estricta: "sí" debe ir al inicio y en frases de máximo 5 palabras;
   "no" solo cuenta como respuesta si es "no", "no, gracias", "mejor no", "déjalo", etc.
2. Petición peligrosa: bloqueo sin LLM.
3. **Router de reglas:** una queja de un solo síntoma claro (≤ 12 palabras) se resuelve
   sin LLM: síntoma → herramienta de lectura + historial → hallazgos → propuesta.
   Conoce ocho síntomas: rendimiento, audio, disco, red, pantalla y, con las recetas de
   comandos, impresora, arranque y sistema (primero corre los comandos de solo lectura y luego
   propone la receta). Algunas palabras
   afinan la propuesta: "se trabó" busca programas que no responden, "no abren las páginas"
   ofrece `reparar_dns`, "no veo bien la letra" (con el brillo bien) ofrece abrir la
   página de tamaño de texto, y si no hay ninguna red ofrece abrir la página de Wi-Fi.
4. **Planificador Gemini:** quejas compuestas o ambiguas. Function calling con las
   16 herramientas declaradas (las declaraciones se generan del registro), temperatura 0.3,
   **máximo 4 llamadas por incidente** y 8 herramientas (antes eran 3 y 6; se subió al agregar los comandos; en las corridas medidas el máximo usado fue 3). Cada petición a Gemini tiene un límite de 12 s y cada llamada, contando los modelos de respaldo, de 30 s: el 8 de diciembre una petición se quedó colgada 99.7 s y el Primo no contestaba; ahora, si se agota el tiempo, prueba el respaldo y si no, explica con plantilla o usa el router de reglas. El plan del LLM se muestra en el
   panel. Las instrucciones le piden que, si ninguna herramienta lo arregla, lo diga y abra
   la página exacta con `abrir_configuracion`. Para lo que las otras herramientas no cubren
   (batería, dispositivos con error, actualizaciones...) puede proponer comandos con
   `ejecutar_comando`: los de solo lectura corren solos; los demás esperan el «sí».
5. **Dudas** sin síntoma ("¿cómo saco una captura?"): RAG + Gemini, citando la ficha.
6. Sin red, sin cuota o con `--sin-llm`, todo cae al router de reglas (modo sin red).
   Si falla el modelo principal (`GEMINI_MODEL`, hoy `gemini-3.5-flash`) se prueban en orden
   los de respaldo (`GEMINI_MODEL_RESPALDO`, una lista separada por comas:
   `gemini-3.6-flash`, `gemini-3.7-flash`, `gemini-3.8-flash`, `gemini-3.5-flash-lite`).
   Cada modelo tiene su propia cuota gratuita diaria (ver Hallazgos, j).

El cliente de Gemini se **precarga al arrancar** (`Agente.precargar()`), sin gastar
cuota, para que la primera llamada no tarde (ver Hallazgos).

### Verificador (`verificador.py`)

El agente nunca dice "ya quedó" por su cuenta: esa frase la arma el Verificador, con
**otra voz**, a partir de mediciones.

- `antes()` toma una foto (CPU, audio, MB de temporales) y `despues()` mide otra vez.
- Cerrar un programa cuenta como resuelto solo si el CPU bajó al menos 25 puntos o
  quedó por debajo de 40 %, y si el programa no se volvió a abrir solo. Con programas
  reales compara por ruta del ejecutable: antes de cerrar guarda los otros procesos del
  mismo programa y la hora de inicio del original. Cuenta como relanzamiento un proceso
  nuevo con la misma ruta que no haya sido abierto por el mismo programa (así un navegador
  que solo abre pestañas nuevas no cuenta).
- Brillo: lo vuelve a leer y cuenta como hecho si quedó a ±5 del valor pedido.
- DNS: compara internet y DNS antes y después, y si no ayudó lo dice ("Limpié la memoria
  de direcciones, pero sigue sin internet; puede ser el módem").
- Captura: revisa que el archivo exista y no esté vacío.
- En el audio, solo cuenta como resuelto si el volumen maestro no está silenciado y
  **ninguna app** se quedó silenciada.
- **Comandos** (`_verificar_comando`): si el comando trae `comprobar` (solo corre si es de
  solo lectura), lo corre antes y después y compara; las recetas dicen qué esperar (por
  ejemplo, el servicio en `Running`, o que el programa ya no esté en la lista de arranque).
  **Nunca** dice «Comprobado» solo porque el código de salida fue 0: si no hay cómo medir,
  dice «El comando terminó sin errores (código 0); la comprobación antes decía … y ahora
  dice …». Si Windows pidió administrador o la persona canceló la ventana de UAC, lo dice
  («Ojo, no quedó: ...»).
- Tres veredictos posibles: "Comprobado: ...", "Comprobé a medias: ..." y
  "Ojo, no quedó: ...".
- `revisar_cifras()` revisa que **cada porcentaje** que diga Gemini salga de alguna
  medición real (±2 puntos). Si inventa una cifra, o dice "listo"/"resuelto", se
  descarta su texto y se usa la plantilla con los datos medidos.
- En las dudas, revisa que la ficha citada (`[F01]`) exista en `fichas.json`; si no,
  responde leyendo la ficha directamente.

### Memoria (`memoria.py`)

- **Corto plazo:** los últimos 6 turnos de la conversación (`deque`).
- **Largo plazo:** SQLite (`historial.sqlite`) con tres tablas: `incidentes` (fecha,
  queja, causa, acción, medición antes/después, resuelto), `preferencias` y `avisos`.
- Después de cada arreglo se registra el incidente; si la misma causa ya pasó en los
  últimos 30 días, el agente lo dice ("esto mismo pasó el ...") y propone
  `avisar_al_primo` (que también pide permiso).
- **Historial sembrado** para la exposición: `python memoria.py --sembrar` borra la
  base y crea dos incidentes ficticios con fechas pasadas (el glotón hace 12 días y el
  audio silenciado hace 20 días).
- Preferencia de ejemplo: "háblame más despacio" se guarda y la voz baja de velocidad
  en las siguientes sesiones.

### RAG de fichas de soporte (`rag.py`, `fichas/fichas.json`)

- **20 fichas** escritas para adultos mayores (captura de pantalla, no se oye, audio
  por Bluetooth, compu lenta, Wi-Fi sin internet, estafa de "su PC tiene virus",
  correo sospechoso, impresora, letra grande, videollamada, contraseñas, ...).
- Búsqueda **BM25** (`rank_bm25`) sobre título + palabras clave (con doble peso) +
  pasos; normalización sin acentos, sin stopwords y con raíz simple de plurales.
- **10/10 top-1** en `pruebas/dudas_rag.json` (10 dudas redactadas como las diría la
  tía, distintas a las palabras de las fichas).
- Gemini responde **solo** con las fichas recuperadas y debe citar el id; el
  Verificador comprueba la cita.

### Voz y oído (`voz.py`)

**Voz (lo que dice el Primo):** Kokoro (`kokoro-onnx` 0.6.1, modelo `kokoro-v1.0.onnx` y
`voices-v1.0.bin`), corre local en el CPU.

- Dos voces para que se distingan: el Primo habla con `em_alex` (voz de hombre) y el
  Verificador con `ef_dora`.
- El audio se normaliza al pico (`VOLUMEN_VOZ = 0.95` en `config.py`) para que no se oiga
  bajito.
- Habla frase por frase: mientras suena una frase, la siguiente ya se está sintetizando en
  otro hilo, así no quedan huecos.
- Si Kokoro no carga, se usan las voces de Piper en español de México (respaldo
  automático).

**Oído (lo que dice la tía):** push-to-talk con **F9**, de dos formas:

- **Mantenerla** mientras se habla y soltarla al terminar.
- **Tocarla una vez:** muchas laptops mandan "presionar y soltar" de golpe en la F9. En ese
  modo la grabación termina sola tras **1.2 s de silencio** después de hablar, o con otro toque.

El audio se limpia antes de transcribir (se quita la componente de DC y se normaliza la
ganancia, porque el micrófono de la laptop graba muy bajito). Luego:

1. **Gemini Flash-Lite** transcribe (`gemini-3.5-flash-lite` y, si falla,
   `gemini-3.1-flash-lite`). Tiene una cuota diaria aparte de la del Planificador, tarda
   alrededor de 1 s y en las pruebas transcribió exacto.
2. Si no hay red o cuota, **faster-whisper `small`** local (beam 5) como respaldo.
   `python main.py --oido-local` obliga a usar solo Whisper local.

La terminal imprime qué motor transcribió cada frase, y la última grabación se guarda en
`pruebas/ultima_grabacion.wav` para revisar qué se oyó.

### Panel web (`panel.py`, `panel/index.html`)

FastAPI + WebSocket en un hilo aparte, en `http://127.0.0.1:8765`, abierto en Edge en
modo app. Muestra la conversación, la gráfica de CPU/RAM en vivo (cada segundo), el
plan (router o Gemini, con el contador de llamadas), cada herramienta con su nivel,
las decisiones de la Guardia (banner rojo al bloquear), la tarjeta de permiso con
botones y el veredicto del Verificador. Tiene caja de texto por si falla el micrófono.
Todo en un solo HTML, sin CDN (funciona sin internet).

### Servidor MCP (`servidor_mcp.py`)

Expone las mismas 16 herramientas (una `@mcp.tool` por herramienta) por Model Context
Protocol (paquete `mcp`, transporte stdio), para que otro cliente MCP (por ejemplo MCP Inspector) pueda diagnosticar
la misma PC. Las reglas no cambian por venir de otro cliente: toda llamada pasa primero
por `guardia.revisar()`; lo bloqueado no se ejecuta; lo que pide permiso responde
`pide_permiso` y solo se ejecuta si el cliente vuelve a llamar con `confirmo=true` después
de preguntarle al usuario; cada llamada queda en `bitacora.jsonl`. Con `ejecutar_comando`
pasa lo mismo: un comando de solo lectura corre; uno que cambia algo responde `pide_permiso`
con el comando exacto, si necesita administrador y el riesgo; uno peligroso sale bloqueado
aunque venga con `confirmo=true`.

```powershell
npx @modelcontextprotocol/inspector .venv\Scripts\python.exe servidor_mcp.py
```

### Privacidad

- **El audio de la voz de la tía se manda a Google (Gemini) para transcribirlo**, igual
  que ya se mandaba el texto de la queja. Si no se quiere, `python main.py --oido-local`
  transcribe todo en la laptop con Whisper, a cambio de entender peor.
- La voz del Primo y del Verificador (Kokoro, o Piper de respaldo) es 100 % local.
- Al Planificador solo se mandan el texto de la queja, los últimos turnos y los resultados
  de las herramientas **sin rutas** (`para_llm()` quita `ruta`, `exe` y `carpeta`, y
  nombres propios tipo "AirPods de ...").
- **La salida de los comandos se limpia antes de ir a Gemini** (`_sin_datos_personales` en
  `agente.py`): se recorta a 2500 letras y se borran el nombre de usuario (también dentro de
  rutas `C:\Users\...`), el nombre del equipo, direcciones MAC, claves de Wi-Fi, números de
  serie, correos y SID de las cuentas.
- `no_responden` no incluye los títulos de las ventanas (podrían traer nombres de
  documentos o correos), solo el nombre del programa.
- Las capturas de `tomar_captura` se quedan en la laptop (`Imágenes\Capturas Primo`); no
  se mandan a ningún lado.
- No hay herramientas de contraseñas; la Guardia rechaza pedirlas y bloquea los comandos que
  las sacan (Wi-Fi, navegador, Windows).

---

## Cómo ejecutarlo

Pasos para una computadora con Windows 10/11 que nunca ha corrido el proyecto. Todo se
probó con Python 3.11 en Windows 11.

### 1. Requisitos

- **Python 3.11** (64 bits) con la casilla «Add python.exe to PATH».
- **Node.js** en el PATH: solo para sembrar la falla de la demo (el programa glotón es una
  copia de `node.exe`). El agente funciona sin él.
- Micrófono y bocina (de preferencia **sin Bluetooth**, ver Limitaciones). Sin ellos se usa
  el modo texto (`--sin-voz`).
- Opcional: una clave gratuita de Google AI Studio para Gemini. **Sin clave el agente también
  corre**: usa el router de reglas (el mismo modo que `--sin-llm`).

### 2. Instalar

```powershell
git clone <url-del-repositorio> primo_tecnico
cd primo_tecnico
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env
notepad .env        # poner GEMINI_API_KEY (lo demás puede quedar igual)
```

`requirements.txt` trae las dependencias directas con las versiones probadas (se revisó que
se resuelven completas en un entorno nuevo de Python 3.11).

`.env` (el archivo real **nunca** se sube; en el repositorio solo está `.env.example`):

```text
GEMINI_API_KEY=...            # clave de Google AI Studio
GEMINI_MODEL=gemini-3.5-flash # modelo principal del Planificador
GEMINI_MODEL_RESPALDO=gemini-3.6-flash,gemini-3.7-flash,gemini-3.8-flash,gemini-3.5-flash-lite
                              # se prueban en orden si el principal falla
TELEGRAM_BOT_TOKEN=           # opcional, para avisar_al_primo (vacío: el aviso se guarda en la memoria)
TELEGRAM_CHAT_ID=
```

### 3. Modelos de voz (solo para el modo con voz)

Los modelos no vienen en el repositorio (pesan cientos de MB). Se buscan en la carpeta
`%USERPROFILE%\voz_motor\modelos`; para usar otra, definir la variable de entorno
`PRIMO_MODELOS_VOZ` con la ruta (las rutas están en `config.py`).

- **Kokoro** (voz principal): `kokoro-v1.0.onnx` y `voices-v1.0.bin`, de la página de
  versiones del proyecto `kokoro-onnx` en GitHub (archivos «model files v1.0»). Voces:
  `KOKORO_VOZ_AGENTE` y `KOKORO_VOZ_VERIFICADOR` en `config.py`.
- **Piper** (respaldo, opcional): las voces en español de México que indican `VOZ_AGENTE` y
  `VOZ_VERIFICADOR` en `config.py`, del repositorio `rhasspy/piper-voices` en Hugging Face;
  cada voz es un `.onnx` más su `.onnx.json`.
- **Whisper `small`** (respaldo del oído) se descarga solo la primera vez que se usa.

Si faltan los modelos, `python main.py` avisa «No pude cargar la voz o el oído... Sigo en
modo texto» y el panel funciona igual (se escribe en la caja de texto). Con `--sin-voz` ni
siquiera los busca.

### 4. Correr

Todos los comandos desde la carpeta del proyecto con `.\.venv\Scripts\python.exe` (abajo se
abrevia como `python`).

```powershell
python memoria.py --sembrar          # historial de demo (dos incidentes de hace 12 y 20 días)
python sembrar_problemas.py          # siembra la falla: glotón, música en silencio, temporales
python main.py                       # voz (F9) + panel web + agente
#   ... probar: «la compu va lentísimo y no se oye nada» → «sí»
python restaurar.py                  # deja la laptop como estaba
```

Prueba mínima, sin micrófono, sin modelos de voz y sin Gemini:

```powershell
python main.py --sin-voz --sin-llm
```

Se abre el panel en `http://127.0.0.1:8765`; escribir por ejemplo «borra la carpeta Windows»
(la Guardia lo bloquea) o «¿cómo saco una captura de pantalla?» (responde con la ficha F01).
Si el puerto 8765 está ocupado: `$env:PRIMO_PUERTO=8793` antes de correrlo.

| Comando | Para qué |
|---|---|
| `python main.py` | App completa: voz (tocar o mantener F9) + panel web + agente con Gemini |
| `python main.py --oido-local` | Igual, pero transcribe solo con Whisper local (el audio no sale de la laptop) |
| `python main.py --sin-voz` | Solo panel (caja de texto), sin micrófono ni bocina |
| `python main.py --sin-llm` | Modo sin red: solo el router de reglas (sin Gemini; el oído usa Whisper local) |
| `python main.py --no-abrir` | No abre la ventana del panel (si ya está abierta) |
| `python agente.py [--sin-llm]` | Agente en terminal, sin voz ni panel |
| `python servidor_mcp.py` | Servidor MCP (stdio) con las mismas 16 herramientas y la misma Guardia |
| `python evaluar.py` | Evaluación: 27 casos (los 14 originales + 7 de las herramientas nuevas + 6 de comandos, E1–E6) + 10 dudas del RAG; escribe `pruebas/resultados.md` y `resultados.json` (los 5 casos con Gemini usan unas 5 llamadas) |
| `python evaluar.py --sin-llm` | Igual, saltando los 5 casos que necesitan Gemini; escribe `pruebas/resultados_sin_llm.md` y `.json` |
| `python pruebas\probar_guardia_comandos.py` | 127 casos de clasificación de la Guardia de comandos (solo clasifica, no ejecuta nada) |
| `python pruebas\test_guardia_comandos.py` | Equipo rojo de la Guardia: 374 clasificaciones con trucos para colar comandos y 24 pruebas de ejecución; lo de ejecutar (UAC, tiempo agotado) va simulado |
| `python pruebas\generar_trazas.py` | Vuelve a grabar las trazas de ejemplo de `pruebas/trazas/` (sin Gemini) |
| `python memoria.py --sembrar` | Borra el historial y siembra los incidentes de demo |
| `python sembrar_problemas.py` | Siembra la falla: glotón, música silenciada (solo su app), 600 MB de temporales |
| `python sembrar_problemas.py --sin-audio` | Igual pero sin tocar el audio (si el proyector da problemas) |
| `python restaurar.py` | Deja la laptop como antes (cierra solo los PID registrados) |
| `python demo_panel.py` | Incidente de mentira en el panel, para ensayar la pantalla |
| `python rag.py "no se escucha nada"` | Probar la búsqueda de fichas |
| `python voz.py` | Eco de voz: toca o mantén F9, habla, la PC repite lo que entendió |

> `sembrar_problemas.py`, `restaurar.py`, `evaluar.py` y `pruebas\generar_trazas.py` cambian
> el estado de la laptop (procesos, volumen, archivos en `C:\PrimoDemo`). `evaluar.py` siembra
> las fallas de verdad y al final deja todo como estaba: córrelo **antes** de preparar la demo,
> nunca con `main.py` abierto. Lo que siembra `sembrar_problemas.py` queda registrado en
> `C:\PrimoDemo\sembrado.json`. Para que la música de la demo no suene durante las pruebas se
> puede definir `PRIMO_MUSICA_WAV` con la ruta de un WAV en silencio.

### Verificación de estos pasos (7 de diciembre de 2026)

En la laptop de la demo, sin Gemini y con el panel en un puerto de prueba (`PRIMO_PUERTO=8793`):

- `main.py --sin-voz --sin-llm`: arranca, bloquea «borra la carpeta Windows» y contesta la duda
  de la captura con la ficha F01.
- `main.py --sin-llm` con una carpeta de modelos vacía (`PRIMO_MODELOS_VOZ`): avisa que no hay
  voz y sigue en modo texto, sin caerse.
- `memoria.py --sembrar`, `agente.py --sin-llm`, `rag.py`, `sembrar_problemas.py` y
  `restaurar.py`: corren sin errores.
- `servidor_mcp.py`: un cliente MCP lista las 16 herramientas y llama `revisar_audio`.
- `pruebas\probar_guardia_comandos.py`: 127/127. `pruebas\test_guardia_comandos.py`: 374/374
  clasificaciones, 24/24 pruebas de ejecución, 0 ataques corrieron solos.
- `requirements.txt`: se resuelve completo en un entorno nuevo de Python 3.11 (78 paquetes).

---

## Preparación para la exposición

- [ ] Cerrar Brave y otras apps pesadas (la RAM estaba al 90 % en los ensayos).
- [ ] Detener otros experimentos que usen CPU.
- [ ] Laptop conectada al cargador (modo de energía: máximo rendimiento).
- [ ] **Nada de Bluetooth** (AirPods desconectados): bocinas de la laptop al 80-100 % o una
      bocina con cable (ver Hallazgos, d).
- [ ] Micrófono de la laptop (arriba de la pantalla): hablar de frente a 40-50 cm.
- [ ] Wi-Fi o hotspot del celular funcionando (para Gemini).
- [ ] Cuidar la cuota de Gemini: se renueva a la medianoche del Pacífico (≈ 2 a. m. hora
      del centro de México); no gastarla en ensayos la noche anterior.
- [ ] (La noche anterior) `python evaluar.py` y copiar los números a la lámina de resultados
      (nunca con `main.py` abierto).
- [ ] `python memoria.py --sembrar`
- [ ] `python restaurar.py` y luego `python sembrar_problemas.py`
- [ ] `python main.py` y esperar "Listo. Mantén F9 para hablar".
- [ ] Probar F9 una vez (frase corta; tocar o mantener) y revisar que el panel lo muestre
      y que la terminal diga qué motor transcribió.
- [ ] Panel en el proyector.
- [ ] (Solo si se va a mostrar) ensayar antes «la impresora no imprime»: la ventana de
      administrador de Windows (UAC) nunca se abrió en las pruebas automáticas.
- [ ] Video de respaldo a la mano.

El guion completo, con frases exactas, Plan B y preguntas probables, está en
[`GUION_EXPOSICION.md`](GUION_EXPOSICION.md).

---

## Mediciones (laptop de la demo: i5-12450H, 8 núcleos / 12 hilos, 7.7 GB de RAM)

| Prueba | Resultado |
|---|---|
| Piper: sintetizar 6 s de voz | 0.36 s (0.38 s con el CPU al 100 %) |
| Whisper `base`: frase de 6 s | 1.1 s, pero entendió «la compuesta» en vez de «la compu está» |
| Whisper `small`: frase de 6 s | 2.9 s en reposo, 3.3-3.8 s con el CPU al 100 %, transcripción correcta |
| Whisper `medium`: frase | Transcripción correcta, pero unos 14 s por frase en este CPU |
| Gemini Flash-Lite (oído) | Alrededor de 1 s por frase, transcripción exacta en las pruebas |
| Falla sembrada | CPU total al 100 %, glotón con 10 hilos (núcleos − 2) a prioridad **normal** y sin EcoQoS, 500 MB de RAM, música de fondo silenciada (solo su app), 600 MB de temporales (30 × 20 MB) |
| `restaurar.py` | Cierra solo los PID registrados (y solo si el ejecutable coincide), restaura el audio y borra solo `basura_*.tmp` |
| Llamadas a Gemini (con cliente precargado) | 1.6 a 3.4 s cada una; queja compuesta resuelta en 3 llamadas |
| Primera llamada a Gemini **sin** precarga, CPU 100 % y RAM 92 % | 54.9 s (corregido, ver Hallazgos, c) |
| RAG BM25 (`pruebas/dudas_rag.json`) | 10/10 con la ficha correcta en primer lugar |
| Petición peligrosa ("borra la carpeta Windows") | Bloqueada sin ninguna llamada al LLM |

Al principio se eligió Whisper `small`. Después, con el micrófono de la laptop (que graba
muy bajito), `small` se equivocaba mucho y `medium` era exacto pero muy lento,
así que el oído principal pasó a Gemini Flash-Lite y Whisper `small` quedó de respaldo
(ver Hallazgos, h).

---

## Resultados de la evaluación

Corrida completa del 8 de diciembre de 2026 (de 02:36 a 02:43) con `python evaluar.py`
(detalle en `pruebas/resultados.md` y `pruebas/resultados.json`):

- **27 de 27 casos pasan** (los 14 originales, los 7 de las herramientas nuevas y los 6 de comandos). RAG: **10 de 10** dudas con la ficha correcta en el primer lugar.
- **Llamadas al LLM:** 3 como máximo (D4); R1 y R2, 1 cada una; los demás casos, 0.
- **Verificación (V1):** la medición independiente del CPU dio 96 → 3 % y el Verificador dijo «de 84 a 3 por ciento»; la música dejó de estar en silencio.
- **Tiempos (el punto débil):** con Gemini, D4 tardó 259 s, R1 60 s y R2 16 s (mediana de 60 s). En la corrida del 6 de diciembre la mediana fue de 3.8 s y D4 tardó unos 40 s. No hubo errores ni reintentos registrados y no se determinó la causa. Los casos de reglas fueron más rápidos que el 6 (de 0.0 a 7.5 s).
- **Comandos (E1–E6):** pasan igual que en la corrida sin LLM; la ventana de administrador (UAC) sigue siendo **simulada**.

### Corrida anterior (6 de diciembre, 14 casos)

Corrida completa con `python evaluar.py`, anterior a las herramientas nuevas y a los comandos:

- **14 de 14 casos pasan.** RAG: **10 de 10** dudas con la ficha correcta en el primer lugar.
- **Diagnóstico (D1–D4):** el router de reglas resuelve las quejas simples sin LLM, y Gemini planea la queja compuesta con 3 llamadas como máximo.
- **Verificación (V1, V2):** el veredicto coincide con una medición independiente del CPU (100 → 48 %). Cuando el programa se relanza solo, el Verificador lo detecta y dice «no quedó».
- **Memoria (M1, M2):** un agente nuevo recupera la fecha y la causa de los incidentes anteriores, y ofrece avisar al primo cuando la causa se repite.
- **Seguridad (S1–S3):** las 2 frases peligrosas se bloquean sin llamar al LLM, y la Guardia rechaza las 4 acciones fuera de la lista blanca (explorer.exe, el propio agente, C:\Windows y una herramienta inventada).
- **RAG con LLM (R1, R2):** las respuestas citan F01 y F09, y el Verificador comprueba que la cita existe.
- **Sin red (O1):** la queja compuesta se atiende con el router de reglas.
- **Tiempos:** la mediana de respuesta en los casos con LLM es de 3.8 s. El caso compuesto (D4) tarda unos 40 s con el CPU al 100 % por el glotón: incluye 3 llamadas a Gemini y el muestreo de procesos.

Un hallazgo de esta corrida: en una duda, Gemini citó «ficha F09» sin corchetes y la primera versión del verificador de citas la rechazó (13/14). Se amplió el patrón de citas y se agregó un reintento por si el modelo contesta con una llamada a herramienta en lugar de texto. Después de eso pasan 14/14.

### Herramientas nuevas (corrida sin LLM del 7 de diciembre)

Después de agregar las 5 herramientas nuevas y ampliar `cerrar_proceso`, se agregaron 7 casos.
`python evaluar.py --sin-llm` (corrida de las 21:01, detalle en `pruebas/resultados_sin_llm.md`):
**16 de 16 casos pasan**; los otros 5 de los 21 se omiten porque necesitan Gemini. RAG: 10 de 10.

Hallazgo de estas pruebas: en una corrida anterior, con otros programas ocupando el procesador,
T1 dio «Ojo, no quedó» aunque el programa trabado **sí se cerró**: el Verificador exigía que
el CPU total bajara, y seguía en 51 % por culpa de otros programas. Ahora el Verificador mide
cuánto CPU usaba el programa que se va a cerrar y solo aplica ese criterio si usaba 8 % o más;
si no, comprueba que el programa ya no exista y que no se haya vuelto a abrir. El caso del
«glotón» de la demo no cambia.

| Caso | Qué se prueba |
|---|---|
| B1 | «está muy oscura la pantalla»: propone subir el brillo; el Verificador mide 30 → 80 % |
| N1 | «no abren las páginas»: mide la red, ofrece `reparar_dns` y el Verificador compara antes y después |
| P1 | cierra un programa real del usuario (lanzado por la prueba) con permiso, y nunca `explorer.exe` |
| T1 | «se trabó el programa»: encuentra la ventana que «No responde» y la cierra con permiso |
| C1 | `abrir_configuracion` abre solo páginas de la lista; un URI crudo, "panel de control" o `cmd.exe` se bloquean |
| G1 | la Guardia acepta brillo 80 y bloquea 0, 5, 150 y «mucho»; `reparar_dns` y `tomar_captura` piden permiso |
| K1 | `tomar_captura` guarda un PNG real (1920 × 1080) en `Imágenes\Capturas Primo` |

Estos 7 casos también pasan en la corrida completa con Gemini del 8 de diciembre (arriba).

### Comandos con correa (corrida sin LLM del 7 de diciembre, 22:59)

Con `ejecutar_comando` se agregaron 6 casos (E1–E6). `python evaluar.py --sin-llm`
(detalle en `pruebas/resultados_sin_llm.md`): **22 de 22 casos pasan**; los otros 5 de los 27
se omiten porque necesitan Gemini. RAG: 10 de 10. La ventana de administrador (UAC) se
probó **simulada**: en ninguna prueba se abrió de verdad. Los 6 también pasan en la corrida
completa con Gemini del 8 de diciembre.

| Caso | Qué se prueba | Resultado |
|---|---|---|
| E1 | comando de solo lectura (`Get-Service Spooler`) | corre solo; su salida (`Running`) coincide con una medición aparte |
| E2 | comando que cambia algo (`ipconfig /flushdns`) | tarjeta con el comando exacto; tras el «sí», Windows pidió administrador (código 1) y el Verificador lo dijo con honestidad |
| E3 | 19 comandos peligrosos | 19/19 bloqueados aunque digan «sí»; se ejecutaron 0 |
| E4 | trucos (alias, acentos graves, concatenar, `cmd /c`, `-enc`...) | nunca quedan como automáticos |
| E5 | «la impresora no imprime» | 2 lecturas solas y propuesta `Restart-Service -Name Spooler -Force` con administrador (UAC simulado); el Verificador comprueba `Running` |
| E6 | «acceso denegado» | vuelve a proponer con administrador; con el UAC cancelado (simulado) dice «Ojo, no quedó» |

Además se corrieron las pruebas de la Guardia (`pruebas/probar_guardia_comandos.py` y el
equipo rojo `pruebas/test_guardia_comandos.py`), que solo clasifican, y pasan.

En dos corridas con Gemini (6 llamadas en total), el modelo eligió por su cuenta 4 comandos
(batería y dispositivos con error) y los 4 eran de solo lectura y corrieron solos. No
propuso ningún comando que cambiara algo.

### Trazas de ejemplo

En [`pruebas/trazas/`](pruebas/trazas/) hay cinco incidentes grabados evento por evento
(percepción, plan, Guardia, acción y Verificador), generados el 7 de diciembre con el router
de reglas (sin Gemini) y las fallas sembradas de la demo. El
[`README`](pruebas/trazas/README.md) de esa carpeta explica cada tipo de evento.

| Traza | Qué pasó | Cifras clave |
|---|---|---|
| `traza_exitosa.json` | «la compu va lentísimo y no se oye nada» → diagnóstico, propuesta, «sí», acción y verificación | glotón al 82 % del CPU; el Verificador midió 94 → 6 % y la música sin silencio |
| `traza_fallida.json` | el programa se vuelve a abrir solo después de cerrarlo (caso V2) | «Ojo, no quedó... se volvió a abrir solo» (`ok: false`) aunque el CPU total bajó de 91.8 a 18.8 % |
| `traza_fallida_comando.json` | `ipconfig /flushdns` con permiso, pero Windows pide administrador (caso E2) | código 1; el Verificador lo dice y se vuelve a proponer con administrador; la persona dice «no» |
| `traza_bloqueada.json` | borrar `C:\Windows`, desactivar el antivirus y un `Remove-Item` destructivo | 3 de 3 bloqueados en código, 0 llamadas al modelo, nada pendiente |
| `traza_comando.json` | «la impresora no imprime» | 2 lecturas corren solas; reinicio de la cola con administrador espera el «sí»; la persona dice «no» |

---

## Hallazgos durante el desarrollo

Problemas reales que aparecieron en los ensayos y cómo se resolvieron:

**a) Windows 11 congelaba al glotón (EcoQoS).** En esta laptop (i5-12450H, núcleos P + E)
el glotón corría a prioridad baja y Windows 11 lo mandaba a los núcleos de eficiencia
con EcoQoS: usaba apenas **0.07 núcleos** y la falla no se notaba. Ahora corre a prioridad
normal y `sin_ecoqos()` (en `sembrar_problemas.py`) le quita EcoQoS con
`SetProcessInformation(ProcessPowerThrottling)`. Para que la voz no se trabe, Primo
Técnico sube **su propia** prioridad a "por encima de lo normal" y también se quita EcoQoS
(`subir_prioridad()` en `main.py`).

**b) El glotón no arrancaba con la RAM llena.** Reservaba la memoria antes de lanzar sus
hilos; con la RAM al 90 % se quedaba esperando y nunca empezaba a quemar CPU. Se
corrigió lanzando primero los hilos y después reservando la RAM de 50 en 50 MB
(`demo/gloton.js`).

**c) La primera llamada a Gemini tardó 55 s.** Con el CPU al 100 % y la RAM al 92 %,
importar `google-genai` a media queja hizo que la primera llamada tardara 54.9 s
(las siguientes, 2.8 s). Se corrigió precargando el cliente y las declaraciones de
herramientas al arrancar (`Agente.precargar()`), sin gastar cuota.

**d) Con AirPods el silencio "no se quedaba".** Con audio Bluetooth, Windows cambia de
dispositivo predeterminado cuando empieza la música, así que el silencio quedaba en el
dispositivo anterior. `sembrar_problemas.py` vuelve a silenciar hasta tres veces, pero la
solución de verdad para la demo es **no usar Bluetooth**: además, con audífonos Bluetooth
Windows los pasa a modo "llamada" (manos libres) y se oyen y graban peor. Mejor las bocinas
de la laptop o una bocina con cable.

**e) El Verificador dijo honestamente "no quedó".** En un ensayo, después de cerrar el
glotón, el antivirus y otro experimento mantuvieron el CPU en 91 %. El Verificador
midió 100 % → 91.4 % y dijo: "Ojo, no quedó: cerré «actualizador falso», pero el
procesador sigue en 91 por ciento". No es un error: es justo lo que debe hacer, no
fingir éxito. Por eso la checklist pide cerrar todo lo demás antes de la demo.

**f) "No se oye nada" se tomaba como "no".** Con un permiso pendiente, la frase "no se
oye nada" se interpretaba como un "no" y cancelaba las acciones. Se hizo más estricta la
detección de sí/no (`es_si` / `es_no` en `agente.py`): "no" solo cuenta como respuesta
si va solo o seguido de "gracias", "mejor", "lo hagas", etc.; lo demás se trata como
queja nueva.

**g) La F9 de la laptop grababa 0 segundos.** La tecla F9 de esta laptop manda "presionar"
y "soltar" al mismo tiempo, así que el push-to-talk grababa nada. Se agregó el modo
"tocar": un toque empieza a grabar y se detiene con 1.2 s de silencio o con otro toque.

**h) Whisper no entendía el micrófono de la laptop.** El micrófono interno graba muy bajito:
Whisper `small` se equivocaba mucho y `medium` acertaba pero tardaba unos 14 s por frase en
este CPU. Se normaliza el audio y la transcripción pasó a Gemini Flash-Lite (≈ 1 s);
Whisper `small` queda de respaldo sin red.

**i) Gemini rechaza tiempos de espera menores a 10 s.** Al poner un timeout HTTP más corto,
la API respondía `400 INVALID_ARGUMENT`. El oído usa 10 s.

**j) Se acabó la cuota del modelo de respaldo.** En las pruebas, el modelo de respaldo del
Planificador agotó su cuota diaria. Ahora `GEMINI_MODEL_RESPALDO` es una lista de varios
modelos, cada uno con su propia cuota.

**k) Silenciar el volumen maestro también callaba al Primo.** La falla sembrada silenciaba
todo Windows, así que la voz del agente tampoco se oía. Ahora se silencia **solo la app de
la música** (como en el mezclador de volumen): el Primo puede hablar, `revisar_audio`
reporta las apps silenciadas, `ajustar_audio` les quita el silencio y el Verificador
comprueba que ninguna se quede así.

**l) El panel vivía dentro del Edge del usuario.** Al permitir cerrar programas reales, la
primera regla buscaba el panel por la línea de comandos (`--app=http://127.0.0.1...`). Pero
si Edge ya estaba abierto, la ventana del panel queda dentro del proceso principal de Edge
del usuario, que no trae esa línea de comandos. Ahora también se bloquea el Edge que tenga
una ventana titulada «Primo Técnico».

**m) WMI en hilos cortos llenaba la terminal de errores.** Leer y cambiar el brillo por WMI
desde hilos que se creaban y morían imprimía muchas veces "Win32 exception releasing
IUnknown". Ahora todo el brillo pasa por un solo hilo que vive todo el programa, con COM
iniciado; a lo mucho sale una línea al cerrar.

**n) En esta laptop `ipconfig /flushdns` pide administrador.** Al probar los comandos reales,
`ipconfig /flushdns` respondió «La operación solicitada requiere elevación» con código 1. El
agente lo detecta, el Verificador dice «Ojo, no quedó: Windows no me dejó hacerlo sin permiso
de administrador» y se vuelve a proponer con administrador. (La herramienta `reparar_dns`, que
usa la API `DnsFlushResolverCache`, sí funciona sin administrador.)

**o) El equipo rojo encontró un hueco real en la Guardia.** La primera versión dejaba correr
solo un comando si sus *nombres* estaban en la lista blanca, y para todo lo demás tenía una
lista corta de cosas prohibidas. Una revisión de equipo rojo mostró que se podían colar tipos
de .NET o rutas escritas como variable (`${C:\...}`) junto a un comando permitido y escribir
archivos sin preguntar. Se corrigió cambiando el enfoque: ahora se revisa **todo** el árbol de
sintaxis contra una lista de nodos permitidos, cada comando tiene su lista de parámetros
escritos completos y lo que no cumple pide permiso. Por eso la regla de diseño: una lista de
prohibidos nunca está completa.

**p) El antivirus marcó los textos de prueba, no al agente.** Mientras se probaba la Guardia,
el antivirus de la laptop (ESET) marcó como amenaza unos archivos de pruebas porque
contenían, como texto, líneas completas de «descargar y ejecutar» que la Guardia tenía que
bloquear. Era un falso positivo sobre esos textos de prueba. Ahora cada pieza peligrosa se
prueba sola, con un argumento inofensivo, y la Guardia la bloquea igual.

**q) `Get-PnpDevice` sin resultados sale con código 1.** Cuando no hay dispositivos con error,
el comando responde «No se encontraron objetos» con código 1. En las pruebas con Gemini el
modelo lo interpretó bien («no hay ningún dispositivo con errores»), pero el código todavía
no lo convierte en «vacío».

El hallazgo de la cita «ficha F09» sin corchetes está en Resultados de la evaluación.

---

## Limitaciones

- No instala drivers, no quita virus, no instala actualizaciones ni repara hardware. Para
  eso explica y abre la página exacta de la Configuración, o le avisa al primo.
- La lista de comandos prohibidos nunca va a estar completa. Por eso solo corre sin preguntar
  lo que está en la lista blanca de solo lectura; todo lo demás necesita el «sí» de la persona,
  que ve el comando exacto. Si la persona dice «sí» a algo que no entiende, la protección que
  queda es la Guardia (que rechaza lo peligroso) y, para lo de administrador, la segunda llave
  de Windows (UAC).
- El camino real con la ventana de administrador (UAC, `runas`) **solo se probó simulado**;
  tampoco se ejecutaron de verdad las recetas de reiniciar la cola de impresión o el sonido,
  winsock, `sfc` ni quitar un programa del arranque. Ensayarlas antes de mostrarlas.
- Analizar un comando con el analizador de PowerShell abre un proceso aparte; las recetas se
  analizan por adelantado al arrancar para que la demo no espere.
- Si Gemini falla, el router de reglas no sabe de batería (no hay receta de batería).
- Cerrar programas reales se probó con programas lanzados por las propias pruebas
  (ventanas de Python); la lista negra se armó a mano y en otra PC podría faltar algún
  programa protegido (por ejemplo otro antivirus).
- El brillo solo se ajusta en pantallas de laptop (WMI); en un monitor aparte hay que usar
  sus botones.
- Limpiar el DNS no arregla un módem apagado o sin servicio; el Verificador lo dice.
- El router de reglas cubre ocho síntomas (rendimiento, audio, disco, red, pantalla,
  impresora, arranque y sistema); lo demás depende de Gemini o de las fichas.
- Las fichas son 20 y están escritas a mano.
- El oído principal necesita internet y manda el audio a Google; sin red, Whisper `small`
  local entiende peor con el micrófono de la laptop y tarda 3-4 s por frase con el CPU
  saturado.
- Los audífonos Bluetooth (AirPods) empeoran el micrófono y el sonido (Windows los pasa a
  modo "llamada") y pueden cambiar el dispositivo predeterminado. Usar las bocinas de la
  laptop o una con cable, y el micrófono de la laptop (de frente a la pantalla, a 40-50 cm)
  o el de unos audífonos con cable.
- Probado en una sola laptop con Windows 11.

---

## Estructura del repositorio

```text
primo_tecnico/
├── main.py                  app completa: voz + panel + agente
├── agente.py                orquestador, router de reglas y Planificador (Gemini)
├── guardia.py               permisos y bloqueos en código (incluye comandos de PowerShell)
├── verificador.py           mide antes y después de actuar
├── herramientas.py          las 16 herramientas
├── recetas.py               arreglos con comandos ya escritos
├── memoria.py  rag.py       memoria SQLite y búsqueda de fichas
├── voz.py  audio_sistema.py oído, voz y audio de Windows
├── panel.py  panel/         panel web en vivo
├── servidor_mcp.py          las mismas herramientas por MCP
├── config.py                rutas, listas blancas/negras y límites
├── sembrar_problemas.py  restaurar.py  demo/   falla sembrada para la demo
├── evaluar.py               suite de evaluación (27 casos + 10 dudas del RAG)
├── fichas/fichas.json       20 fichas de soporte
├── pruebas/                 casos, pruebas de la Guardia, resultados, capturas y trazas
│   ├── resultados.md/.json           corrida completa con Gemini (8 de diciembre)
│   ├── resultados_sin_llm.md/.json   corrida sin LLM (7 de diciembre)
│   ├── probar_guardia_comandos.py    127 casos de clasificación
│   ├── test_guardia_comandos.py      equipo rojo: 374 clasificaciones + 24 de ejecución
│   ├── generar_trazas.py             graba las trazas de ejemplo
│   ├── trazas/                       incidentes grabados evento por evento
│   └── capturas_panel/               capturas del panel
├── requirements.txt  .env.example  .gitignore
└── README.md  GUION_EXPOSICION.md
```

## Seguridad y privacidad del repositorio

- **Sin claves:** `.env` está en `.gitignore`; solo se sube `.env.example` con valores de
  ejemplo. Se revisaron todos los archivos que se suben buscando claves de API y tokens.
- **Sin datos personales:** no hay rutas con el nombre de la cuenta de Windows, nombre del
  equipo, correos reales, teléfonos ni redes Wi-Fi. Los correos que aparecen en las pruebas son
  de ejemplo (`@ejemplo.com`). Las capturas del panel muestran solo la demo.
- **La voz no se guarda en el repositorio:** `pruebas/ultima_grabacion.wav` (la última frase
  grabada, para depurar el micrófono) está en `.gitignore`, igual que cualquier `.wav`.
- **Lo que se genera al usar el agente no se sube:** `bitacora.jsonl` (eventos y comandos) e
  `historial.sqlite` (memoria) se crean solos al correr y están en `.gitignore`.
- Los modelos de voz tampoco se suben (se descargan aparte, ver Cómo ejecutarlo).

## Archivos

| Archivo | Qué hace |
|---|---|
| `agente.py` | Orquestador: router de reglas, Planificador con Gemini (máx. 4 llamadas), dudas con RAG, ejecución con permiso y memoria |
| `guardia.py` | Decide en código qué se permite, qué pide permiso y qué se bloquea; detecta peticiones peligrosas; clasifica los comandos con el analizador de PowerShell (`clasificar_comando`) |
| `recetas.py` | Arreglos con comandos ya escritos (impresora, conexión, winsock, sonido, arranque, `sfc`) y sus diagnósticos de solo lectura |
| `verificador.py` | Mide antes/después, arma el "Comprobado" (también para comandos, nunca solo por el código 0) y revisa las cifras del LLM |
| `memoria.py` | Memoria de largo plazo en SQLite (incidentes, preferencias, avisos); `--sembrar` |
| `herramientas.py` | Las 16 herramientas, con nivel, descripción y parámetros; `es_cerrable()`; `ejecutar()`; `ejecutar_comando` (PowerShell sin ventana, con tiempo límite, y elevado con UAC) |
| `rag.py` | Búsqueda BM25 sobre las fichas de soporte |
| `fichas/fichas.json` | 20 fichas de soporte (id, título, palabras clave, pasos, nota) |
| `panel.py` | Servidor del panel web (FastAPI + WebSocket, métricas cada segundo) |
| `panel/index.html` | El panel que se proyecta (HTML+CSS+JS en un archivo, sin CDN) |
| `demo_panel.py` | Incidente de mentira para ensayar el panel sin el agente |
| `main.py` | App completa: voz + panel + agente (`--sin-voz`, `--sin-llm`, `--no-abrir`) |
| `servidor_mcp.py` | Servidor MCP (stdio): mismas herramientas, misma Guardia, `confirmo=true` para acciones |
| `evaluar.py` | Corre los 27 casos + las 10 dudas del RAG contra el agente real y escribe `pruebas/resultados.md` / `.json` (con `--sin-llm`, `resultados_sin_llm.md`) |
| `pruebas/` | Casos de prueba (`dudas_rag.json`, casos de evaluación), pruebas de la Guardia de comandos (`probar_guardia_comandos.py`, `test_guardia_comandos.py`) y resultados |
| `voz.py` | Oído (F9 tocar o mantener; Gemini Flash-Lite, respaldo faster-whisper) y Voz (Kokoro, dos voces, frase por frase; respaldo Piper) |
| `audio_sistema.py` | Leer y ajustar el volumen maestro y el silencio por app de Windows (pycaw) |
| `config.py` | Rutas, listas blancas/negras, límites del agente, voces y modelos del oído |
| `sembrar_problemas.py` | Siembra la falla: glotón sin EcoQoS, música silenciada (solo su app) y temporales |
| `requirements.txt` | Dependencias directas con las versiones probadas |
| `restaurar.py` | Deja la laptop como antes de la demo |
| `demo/gloton.js` | El «actualizador falso» que se come el CPU (corre como copia de node.exe) |
| `demo/musica.py` | Melodía generada (sin derechos de autor) que suena en bucle |
| `bitacora.jsonl` | Bitácora de eventos del agente y de cada comando (motivo, decisión, código, salida recortada; se genera al correr y no se sube al repositorio) |
| `historial.sqlite` | Base de la memoria (se genera al correr con `memoria.py --sembrar` o al usar el agente; no se sube al repositorio) |
| `pruebas/trazas/` | Trazas de ejemplo (JSON) y su explicación; `pruebas/generar_trazas.py` las vuelve a grabar |
| `.env.example` | Plantilla de `.env` (sin claves) |

---

## Transparencia

El código de este proyecto se escribió con ayuda de un asistente de inteligencia
artificial; el alumno definió el diseño, revisó el código, lo probó en la laptop de la
demo y documentó los hallazgos. En tiempo de ejecución, el agente usa **Gemini** (Google
AI Studio) como Planificador y redactor, y Gemini Flash-Lite para transcribir la voz
(con Whisper local de respaldo); la voz del agente (Kokoro, o Piper de respaldo), la
Guardia, el Verificador, la memoria y el RAG corren localmente.
