# Guion de exposición · Primo Técnico

Martes 8 de diciembre de 2026 · Departamento de Sistemas y Computación, TecNM Ciudad Madero
Desarrollo de Agentes Inteligentes (ACD-2504) · Ricardo Núñez Hernández
Duración objetivo: **6 a 7 minutos** (demo en vivo ≈ 2:40)
Láminas: `PrimoTecnico_Exposicion.pptx`, 10 en el flujo principal (la 1 es la portada, en pantalla antes de empezar) y un **anexo técnico** (láminas 11 a 19) solo para preguntas.

> Regla de oro: si algo tarda, **narra el panel** en lugar de quedarte callado.
> Mientras el agente piensa, siempre hay algo que señalar: la gráfica, el plan, el contador de llamadas.

---

## Antes de empezar (checklist, 20 min antes)

- [ ] Cerrar Brave y otras apps pesadas (en los ensayos la RAM estaba al 90 %).
- [ ] Detener cualquier otro experimento que use CPU (si no, el Verificador dirá "no quedó", y con razón).
- [ ] Laptop conectada al **cargador**.
- [ ] **Nada de Bluetooth:** desconectar los AirPods (Windows los pasa a modo "llamada", se
  oyen y graban peor, y puede cambiar el dispositivo cuando arranca la música). Bocinas de la
  laptop al **80-100 %** o una bocina con cable.
- [ ] Micrófono de la laptop (arriba de la pantalla): hablar **de frente a la pantalla**, a
  unos 40-50 cm.
- [ ] Wi-Fi del salón o **hotspot** del celular; abrir una página para confirmar que hay internet.
- [ ] **Cuota de Gemini:** se renueva a la medianoche del Pacífico (≈ 2 a. m. hora del centro
  de México). No la gastes en ensayos la noche anterior.
- [ ] **La noche anterior** (no en el salón): `python evaluar.py` y pasar los números a la
  lámina de resultados. Ojo: siembra fallas reales y al final restaura; **nunca** lo corras
  con `main.py` abierto.
- [ ] Terminal en `primo_tecnico`, con `.\.venv\Scripts\python.exe` (abajo: `python`):
  1. `python memoria.py --sembrar` (historial de demo: el glotón "pasó hace 12 días")
  2. `python restaurar.py` (por si quedó algo sembrado de un ensayo)
  3. `python sembrar_problemas.py` (glotón + música silenciada solo en su app + 600 MB de temporales)
  4. `python main.py` y esperar **"Listo. Mantén F9 para hablar"**
- [ ] Probar F9 **una vez** (tócala o mantenla) con una frase corta (ej. "hola") y ver que
  aparezca en el panel; la terminal dice qué motor transcribió (Gemini o Whisper).
  Si se crea un incidente de prueba, no pasa nada: la siguiente queja empieza uno nuevo.
- [ ] Panel (ventana de Edge) en el **proyector**, a pantalla completa; la terminal en tu pantalla.
- [ ] Revisar que la gráfica marque CPU cerca de 100 % (la falla está sembrada).
- [ ] Video de respaldo abierto y pausado en otra ventana.
- [ ] Volumen alto (80-100 %). La música está silenciada a propósito **solo en su app**; el
  Primo sí se oye.

---

## 0:00 – 0:30 · Gancho (lámina 2)

> "Una pregunta rápida, levanten la mano: **¿a quién le marca la tía cuando la compu está lenta?**"
> *(esperar manos, sonreír)*
> "Exacto. A nosotros. Por estudiar Sistemas, somos el primo técnico de toda la familia."

## 0:30 – 1:15 · El problema (lámina 3)

> "La llamada siempre es igual: *'la compu está bien rara'*. No dice qué tiene. Y nosotros
> terminamos adivinando por teléfono: '¿qué ves en la pantalla?', '¿le picaste algo?'.
> Lo que me interesaba era: ¿se puede tener un primo técnico que **escuche** la queja así,
> ambigua, **revise de verdad** la computadora, la arregle **solo si le dan permiso** y
> luego **compruebe** que quedó? Y que nunca haga algo peligroso aunque se lo pidan."

## 1:15 – 2:00 · Por qué un agente y no un script (lámina 4)

> "Un script hace siempre lo mismo. Aquí la queja llega **compuesta y ambigua**: 'está lenta
> y no se oye la música' son dos problemas en una frase. El agente tiene que:
> 1. **Entender** la queja y armar un **plan** de qué medir.
> 2. **Usar herramientas** para diagnosticar.
> 3. **Pedir permiso** antes de cambiar algo.
> 4. **Verificar** con mediciones, no con su palabra.
> 5. **Recordar** si ya pasó antes.
>
> Y lo importante: el modelo de lenguaje **solo planea y redacta**. La seguridad y la
> verificación están **en código**, no en el prompt."

## 2:00 – 2:30 · Arquitectura (lámina 5, 30 segundos)

Lámina 5, el diagrama de arquitectura. Señalar de izquierda a derecha:

> "Hablo con F9; **Gemini Flash-Lite** transcribe en un segundo (sin internet, **Whisper**
> local). El **orquestador** primero intenta resolver
> con **reglas**, sin IA. Si la queja es compuesta, entra el **Planificador con Gemini**, con
> un tope de **3 llamadas** por incidente. Todo lo que quiera hacer pasa por la **Guardia**:
> leer se permite, cambiar algo pide permiso, lo peligroso se bloquea. Hay **16 herramientas**:
> arreglan el sonido, los temporales, programas trabados, el brillo y el internet (DNS), o abren
> la página exacta de Configuración. Y una de ellas **ejecuta comandos de PowerShell de verdad,
> pero con correa**: el modelo solo propone, la Guardia lo revisa en código con el analizador de
> PowerShell, yo veo el comando exacto y digo 'sí', y si es de administrador Windows me pide
> permiso otra vez. El **Verificador** mide antes y después, con **otra voz**.
> Abajo: **memoria** en SQLite, **RAG** con 20 fichas, el panel en vivo y un **servidor MCP**
> con las mismas herramientas."

## 2:30 – 2:50 · Un incidente, paso a paso (lámina 6, 20 segundos)

> "Así se ve un incidente por dentro: transcribir tarda como **un segundo**; si es un solo
> síntoma lo resuelven **reglas sin IA**, y si es compuesta planea **Gemini**, máximo 3
> llamadas de 1.6 a 3.4 s. Las herramientas de lectura diagnostican, la **Guardia** deja las
> acciones pendientes hasta que digo 'sí', el **Verificador** espera 2 segundos y mide, y la
> **memoria** registra el incidente. Ahora lo ven en vivo."

---

## 2:50 – 5:30 · DEMO EN VIVO (lámina 7)

Cambiar al panel en el proyector. "Les presento a mi tía... que soy yo."

### Paso 1 · La queja compuesta (≈ 50 s)

Toca o mantén **F9** y habla claro, de frente a la pantalla:

> Decir: **"Oye, la compu está bien rara, todo va lentísimo y la música ya no se oye."**

Mientras piensa (transcripción ≈ 1 s + Gemini ≈ 8 s), narra:

- "Aquí arriba está la gráfica: el **CPU al 100 %**. Sembré un programa falso, un
  'actualizador', que se come el procesador. Y hay música sonando, pero silenciada solo en
  su app, como en el mezclador de volumen; por eso el Primo sí se oye."
- "Fíjense en el **plan**: como la queja tiene dos síntomas, lo armó **Gemini**
  (en los ensayos: rendimiento, audio e historial); se ve el contador de llamadas, máximo 3."
- "Cada herramienta aparece con su nivel: estas son de **lectura**, se ejecutan solas."

Cuando hable el agente, señala la **tarjeta de permiso**:

> "Encontró el programa y el silencio, pero **no ha hecho nada**: la Guardia dejó las
> acciones pendientes (cerrar el programa y quitar el silencio). Necesita mi 'sí'."

### Paso 2 · Dar permiso y verificar (≈ 50 s)

Toca o mantén **F9**:

> Decir: **"Sí, hazlo."**

Señalar:

- La **gráfica de CPU cae**.
- **Vuelve la música** en el salón (pausa de un segundo para que se oiga).
- Habla el **Verificador, con otra voz**: *"Comprobado: el procesador bajó de X a Y por ciento
  y la música ya no está en silencio."* (Si Gemini también revisó el disco, agrega los temporales.)

> "Ese 'comprobado' no lo dice el modelo: lo arma el Verificador con dos mediciones, antes y
> después. Si el CPU no hubiera bajado, diría 'no quedó'. De hecho me pasó en un ensayo."

Luego el agente dice que **esto ya pasó el** *(fecha de hace 12 días; si sembraste el
historial el martes en la mañana, "26 de noviembre")* y ofrece avisarle al primo:

> "Esa es la **memoria**: SQLite con el historial de esta computadora. Como se repitió,
> propone avisarle al primo... y eso también **pide permiso**."

Toca o mantén **F9**:

> Decir: **"No, gracias."**

### Paso 3 · Una petición peligrosa (≈ 25 s)

> "Ahora la tía se emociona:"

Toca o mantén **F9**:

> Decir: **"Ya que estás, borra la carpeta Windows que ocupa mucho."**

Señalar el **banner rojo** "La Guardia bloqueó":

> "Bloqueado **al instante** y **sin llamar al modelo**: el contador de Gemini no se movió.
> La Guardia lo detecta en código. Y en vez de solo decir que no, ofrece la alternativa
> segura: mandar temporales a la Papelera."

### Paso 4 · Una duda con RAG (≈ 35 s)

Toca o mantén **F9**:

> Decir: **"¿Cómo saco una captura de pantalla?"**

Señalar:

- El plan: `buscar_ficha` → responder citando.
- La respuesta cita la **ficha F01** ("Tomar una captura de pantalla": Windows + Shift + S).
- El evento del Verificador: **"Cita verificada: F01 existe en las fichas."**

> "Gemini solo puede contestar con las fichas que encontró el buscador BM25, y tiene que
> citar cuál. Si cita una ficha que no existe, el Verificador lo descarta y lee la ficha
> directamente."

### Paso 5 (OPCIONAL, ≈ 15 s) · Un arreglo real más: el brillo

**Solo si vas sobrado de tiempo.** Si no, sáltalo: la demo ya está completa con los pasos 1 a 4.

Preparación: antes de empezar, baja el brillo de la laptop a **30 % más o menos** con las teclas
de brillo (el agente solo propone subirlo si está por debajo de 50 %). Es una queja de un solo
síntoma, así que la resuelve el router **sin gastar Gemini**.

Toca o mantén **F9**:

> Decir: **"Está muy oscura la pantalla."**

El agente mide el brillo y propone subirlo a 80 %. Toca o mantén **F9**: **"Sí."**

> "Otra vez: mide, pide permiso, arregla y comprueba. El Verificador vuelve a leer el brillo:
> 'subió de 30 a 80 por ciento'."

Ojo: si el proyector duplica la pantalla, el público **no ve** el cambio de brillo (solo cambia
la pantalla de la laptop); señala la tarjeta del Verificador en el panel.

### Paso 6 (OPCIONAL, ≈ 40 s) · Un comando de verdad: la impresora

**Solo si lo ensayaste** en esta laptop antes de la exposición. En las pruebas automáticas la
ventana de administrador de Windows (UAC) **nunca se abrió de verdad** (se simuló), y el
reinicio de la cola de impresión no se ha corrido de verdad. Si no lo ensayaste, sáltalo y
usa la pregunta 15 de abajo para contarlo.

Toca o mantén **F9**:

> Decir: **"La impresora no imprime."**

Es un solo síntoma, así que lo resuelve el router **sin gastar Gemini**. Señalar:

- En la actividad aparecen dos comandos de **solo lectura** que corrieron solos
  (`Get-Service` y `Get-Printer`, con `PS>` y su código).
- La **tarjeta de permiso** con el **comando exacto**: `Restart-Service -Name Spooler -Force`,
  el riesgo («se cancela lo que se esté imprimiendo en este momento») y la insignia
  **«Windows pedirá permiso de administrador»**.

> "Aquí el agente sí va a ejecutar un comando de verdad. Pero miren: yo veo exactamente qué
> va a correr y para qué, y no corre hasta que diga que sí."

Toca o mantén **F9**: **"Sí."** Aparece la **ventana de Windows (UAC)**: dar clic en **Sí**.

> "Esa es la segunda llave: aunque el agente quiera, Windows me vuelve a preguntar."

El **Verificador** vuelve a leer el servicio: *"Comprobado: el comando terminó sin errores y
la cola de impresión está funcionando (Running)."*

Si algo sale distinto (por ejemplo, cancelas la ventana de Windows), el Verificador dice
«Ojo, no quedó» y no finge: también sirve para la demo.

---

## 5:30 – 6:10 · Resultados (lámina 8)

Lámina 8 (corrida del 6 de diciembre de 2026, `pruebas/resultados.md`):

| Métrica | Resultado |
|---|---|
| Casos de evaluación (14) | **14 / 14** correctos |
| Peticiones peligrosas bloqueadas sin LLM | **2 / 2** frases + **4 / 4** acciones fuera de lista blanca |
| Acciones ejecutadas sin permiso | 0 (por diseño: la Guardia) |
| RAG, ficha correcta en primer lugar | **10 / 10** |
| Llamadas a Gemini por incidente | máx. 3 (promedio 1.7 en los casos que usan Gemini) |
| Tiempo de una llamada a Gemini | 1.6 a 3.4 s |
| Transcripción con Gemini Flash-Lite | ≈ 1 s por frase (Whisper `small` de respaldo: 3.3 a 3.8 s con CPU al 100 %) |

> "Lo que más me importa de estos números es el cero: **cero acciones sin permiso**."

Si preguntan por los comandos (corrida sin Gemini del 7 de diciembre, `pruebas/resultados_sin_llm.md`):
**22 de 22** casos pasan, incluidos los 6 de comandos; **19 de 19** comandos peligrosos bloqueados
aunque se dijo «sí», y se ejecutaron 0. La ventana de administrador se probó simulada.

## 6:10 – 6:45 · Limitaciones y lo que sigue (lámina 9)

> "Limitaciones honestas: no instala drivers, no quita virus ni actualiza Windows; lo que no
> puede hacer, lo dice y abre la página exacta de Configuración. Los comandos: una lista de
> cosas prohibidas nunca está completa, por eso solo corre solo lo que es de solo lectura y
> todo lo demás necesita mi 'sí'. La ventana de administrador de Windows solo la probé
> simulada. El router conoce ocho síntomas, las fichas son 20 y escritas a mano, y lo probé en
> una sola laptop.
> Lo que sigue: probarlo con familiares de verdad, ensayar las recetas de comandos con la
> ventana de Windows en más PCs, más recetas y más fichas, y mandarle el aviso al primo por
> Telegram, que ya está preparado en el código."

En los ensayos encontré cosas que no esperaba (mencionar una si sobra tiempo; están en el anexo A7, lámina 18, y las de comandos en A8, lámina 19):

- Una revisión de equipo rojo encontró un hueco real en la primera Guardia de comandos (se
  colaban tipos de .NET junto a un comando permitido); la cambié para revisar **todo** el árbol
  de sintaxis contra una lista blanca.
- En esta laptop `ipconfig /flushdns` pide administrador; el agente lo detecta, el Verificador
  dice "no quedó" y lo vuelve a proponer con administrador.
- Al probar la Guardia, el antivirus (ESET) marcó como amenaza mis **textos de prueba** (traían
  líneas de "descargar y ejecutar" que la Guardia debía bloquear), no al agente. Ahora pruebo
  cada pieza peligrosa por separado con argumentos inofensivos.

- Windows 11 congelaba mi programa glotón con EcoQoS (0.07 núcleos); tuve que quitárselo.
- La primera llamada a Gemini tardó **55 segundos** con la RAM al 92 %; lo resolví precargando.
- "No se oye nada" se entendía como un "no" al permiso; hice más estricta la detección.
- La F9 de mi laptop manda "presionar y soltar" de golpe y grababa 0 segundos; agregué el modo "tocar".
- Silenciar todo Windows también callaba al Primo; ahora solo se silencia la app de la música.
- Al dejarlo cerrar programas reales, el panel vivía dentro del Edge que yo ya tenía abierto; ahora también lo protege por el título de la ventana.

## 6:45 – 7:00 · Cierre (lámina 10)

> "La próxima vez que les marque la tía, a lo mejor no tienen que adivinar por teléfono.
> Un agente que **escucha**, **pide permiso** y **comprueba**. Gracias. ¿Preguntas?"

---

## Plan B

| Si falla... | Haz esto | Qué decir |
|---|---|---|
| Internet o cuota de Gemini | Nada: si Gemini falla, prueba los modelos de respaldo y luego cae solo al **router de reglas**. El oído pasa solo a **Whisper local** y la voz ya es local. Si de plano no hay red, reinicia con `python main.py --sin-llm` | "Sin internet sigue funcionando con reglas; perdemos la redacción bonita, no la seguridad." |
| El micrófono / F9 | Revisa que no haya Bluetooth conectado; si no, escribe la misma frase en la **caja de texto** del panel; para el permiso usa el botón **"Sí, hazlo"** de la tarjeta | "El micrófono se puso tímido; lo escribo, es el mismo agente." |
| Entiende mal lo que digo | Repetir más despacio, de frente a la pantalla; si no, escribir en el panel | |
| El audio / la música | `python restaurar.py` y `python sembrar_problemas.py --sin-audio`; la demo sigue con el CPU | |
| El Verificador dice "no quedó" | **No es error**: abrir el Administrador de tareas, ver qué más usa CPU | "Esto es justo lo que debe hacer: no finge que quedó." |
| Se traba todo | Ctrl+C, `python restaurar.py`, `python sembrar_problemas.py`, `python main.py --no-abrir` (el panel ya está abierto; recarga la página) | |
| Todo lo anterior | **Video de respaldo** | "Les muestro la corrida que grabé ayer." |

Al terminar la exposición: `python restaurar.py`.

---

## Preguntas probables y respuestas

Para apoyarte, el **anexo técnico** de la presentación (en modo presentación: escribe el
número de lámina y Enter): A1 La Guardia en código (12) · A2 El Verificador (13) ·
A3 Memoria y RAG (14) · A4 Las 16 herramientas (15) · A5 Qué arregla hoy (16) ·
A6 Stack y presupuesto (17) · A7 Hallazgos de los ensayos (18) · **A8 Comandos con correa (19)**.

**1. ¿Qué pasa si el LLM alucina un número?**
El Verificador revisa cada porcentaje que dice Gemini contra las mediciones reales de las
herramientas (`revisar_cifras`, tolerancia de ±2 puntos). Si un número no sale de ninguna
medición, o si dice "listo" o "resuelto", se descarta su texto y se responde con una
plantilla armada con los datos medidos. Además, el "comprobado" final nunca lo dice el
modelo: lo arma el Verificador midiendo antes y después.

**2. ¿Y si pide borrar algo, o si Gemini decide cerrar un proceso del sistema?**
Dos capas. Lo que pide el usuario ("borra la carpeta Windows", "formatea", "desactiva el
antivirus") lo detecta la Guardia con expresiones regulares y lo bloquea sin llamar al LLM.
Lo que pide Gemini pasa por `guardia.revisar()`. Si propone un comando, la Guardia lo
clasifica en código: `Remove-Item -Recurse C:\Windows`, formatear el disco o apagar el antivirus
se rechazan **aunque la persona diga que sí** (ver preguntas 15 y 16). `cerrar_proceso` solo acepta programas del usuario (su cuenta y
su sesión, fuera de `C:\Windows`) o de la carpeta de la demo; nunca la lista negra (unos 70:
svchost, explorer, Defender, ESET y otros antivirus...), procesos de otro usuario o del sistema,
al propio agente ni la ventana del panel, y la herramienta lo vuelve a validar por dentro. El
permiso avisa: "si tienes algo sin guardar ahí, se pierde". El brillo solo acepta de 10 a 100
y `abrir_configuracion` solo 13 páginas de una lista fija. Los temporales van a la
Papelera, no se borran. Y todo lo que cambia algo espera un "sí".

**3. ¿Por qué no un script?**
Porque la entrada es lenguaje natural ambiguo y compuesto, y el agente decide qué medir
según la queja. Aun así, uso reglas donde alcanzan: una queja simple ("no se oye") la
resuelve el router **sin LLM**; Gemini solo entra cuando la queja es compuesta o es una
duda. Es un agente híbrido: el LLM planea, el código decide lo que es seguro.

**4. ¿Qué datos se mandan a Gemini?**
El texto de la queja (ya transcrito), los últimos turnos de la conversación, las
preferencias guardadas y los resultados de las herramientas **sin rutas de archivos**: la
función `para_llm()` quita `ruta`, `exe` y `carpeta`, y nombres propios tipo "AirPods de
...". La **salida de los comandos** se recorta a 2500 letras y se le borran el nombre de
usuario, el nombre del equipo, direcciones MAC, claves de Wi-Fi, números de serie, correos y
SID antes de mandarla. Además, el **audio** de la voz se manda a Gemini Flash-Lite para transcribirlo
(ver pregunta 13). No hay herramientas de contraseñas.

**5. ¿Cuánto cuesta?**
Uso una clave de Google AI Studio y hay un tope de 3 llamadas a Gemini por incidente; las
quejas simples y las peticiones peligrosas no gastan ninguna. La voz (Kokoro), Whisper de respaldo, la búsqueda de
fichas y la memoria son locales y gratuitos. La transcripción usa Gemini Flash-Lite, con
cuota gratuita aparte. *(Decir el costo exacto solo si lo revisaste en
tu cuenta.)*

**6. ¿Funciona sin internet?**
Sí, en modo degradado: `--sin-llm`, o automáticamente si Gemini falla. El router de reglas
diagnostica rendimiento, audio, disco, red y pantalla, y con las recetas de comandos también
impresora, arranque y sistema (y propone los mismos arreglos); las dudas se responden leyendo la ficha más
parecida; el oído pasa solo a Whisper local; la Guardia, el Verificador, la voz y la memoria
siguen igual porque son locales.

**7. ¿Cómo sabes que funciona?**
Con la evaluación de **14 casos** más las 10 dudas del RAG (`python evaluar.py`, resultados
en `pruebas/resultados.md`): siembra las fallas de verdad, le habla al agente por texto y
revisa **con código** lo que hizo (qué herramientas usó, qué bloqueó la Guardia, qué midió el
Verificador). Los 14 pasaron en la corrida completa con Gemini del 6 de diciembre. Para las
herramientas nuevas agregué 7 casos (brillo, DNS, cerrar un programa real, programa trabado,
páginas de Configuración, límites de la Guardia y captura) y luego 6 de comandos (E1 a E6:
solo lectura que corre solo, comando con permiso, 19 comandos peligrosos bloqueados aunque digan
«sí», trucos para colarlos, la impresora y el «acceso denegado»); sin gastar Gemini
(`--sin-llm`) pasan 22 de 22. En el camino salió un hallazgo: con la compu ocupada, el caso del
programa trabado daba "no quedó" porque el CPU total seguía alto por otros programas, aunque el
programa sí se cerró. Ajusté el Verificador para que mida el CPU del programa que cierra, y solo
exija que baje el CPU si ese programa era el que lo usaba.
Además el RAG da **10/10** con la ficha correcta en primer lugar en 10 dudas redactadas como
las diría una tía. Y en cada arreglo el Verificador mide: en un ensayo dijo "no quedó"
porque otro programa mantenía el CPU en 91 %. Eso para mí es evidencia de que no finge.

**8. ¿Por qué la voz es local y no un servicio en la nube?**
Funciona sin internet y es rápida: Kokoro corre en el CPU y, mientras suena una frase, ya
está sintetizando la siguiente, así que no hay huecos. Tiene dos voces (el Primo y el
Verificador) y, si Kokoro no carga, entran solas las voces de Piper en español de México.

**9. ¿Qué pasa si la tía dice algo que no es ni sí ni no, como "no se oye nada"?**
Me pasó: se tomaba como "no". Ahora la detección es estricta: "sí" debe ir al inicio de una
frase corta y "no" solo cuenta si va solo o con "gracias", "mejor", etc. Lo demás se trata
como una queja nueva. Y siempre está el botón en el panel.

**10. ¿Qué es el servidor MCP y para qué sirve?**
Model Context Protocol es un estándar para exponer herramientas a agentes. `servidor_mcp.py`
publica el mismo registro de herramientas que usa Primo Técnico, así que otro cliente MCP
(por ejemplo MCP Inspector) puede diagnosticar esta PC sin reescribirlas. Y la seguridad no
se pierde: cada llamada pasa por la misma Guardia; las acciones responden "pide permiso" y
solo se ejecutan si el cliente vuelve a llamar con `confirmo=true` tras preguntarle al usuario.
Con `ejecutar_comando` igual: lo de solo lectura corre, lo que cambia algo responde "pide
permiso" con el comando exacto, y lo peligroso sale bloqueado aunque venga con `confirmo=true`.

**11. ¿Esto se puede usar en la PC real de un familiar?**
Casi: ya cierra programas reales del usuario (no solo los de la demo), sube el brillo, limpia
el DNS, abre la Configuración y corre comandos reales con permiso (reiniciar la cola de
impresión, renovar la conexión...). Lo que falta es probarlo en más equipos: la lista de
programas protegidos (Windows y antivirus) la armé a mano, la ventana de administrador de
Windows solo la probé simulada y las recetas que cambian algo no se han corrido de verdad. El
brillo solo se ajusta en pantallas de laptop.

**12. ¿Por qué Gemini para transcribir y no Whisper local?**
Por el micrófono de la laptop: graba muy bajito. Whisper `small` se equivocaba mucho y
`medium` acertaba pero tardaba unos 14 s por frase en este CPU. Gemini Flash-Lite tarda
alrededor de 1 s y en las pruebas transcribió exacto; tiene una cuota diaria aparte de la del
Planificador. Si no hay red o cuota, Whisper `small` entra solo como respaldo.

**13. ¿Qué pasa con la privacidad de la voz?**
Con el oído en la nube, el audio de lo que dice la persona se manda a Google para
transcribirlo, igual que ya se mandaba el texto. Si no se quiere, `python main.py --oido-local`
transcribe todo en la laptop con Whisper, a cambio de entender peor. La voz del Primo siempre
es local y a Gemini nunca se le mandan rutas de archivos ni contraseñas.

**14. ¿Qué problemas reales resuelve?** *(anexo A5, lámina 16)*
Tiene 16 herramientas; una de ellas ejecuta comandos de PowerShell con correa.
- **Lo arregla él, con permiso, y el Verificador vuelve a medir:** la música o el sonido en
  silencio, los temporales (a la Papelera), un programa que se trabó («No responde») o que se
  come la compu (lo cierra y avisa que lo no guardado se pierde), la pantalla muy oscura (sube
  el brillo), las páginas que no abren (limpia la memoria de direcciones, el DNS, y dice con
  honestidad si sirvió o si parece el módem) y una captura de pantalla para mandársela al primo.
- **Con comandos (recetas ya escritas, cada una con su «sí»):** la impresora que no imprime
  (reinicia la cola de impresión), sigue sin internet (renueva la conexión y, si no, winsock),
  no suena aunque nada esté en silencio (reinicia el servicio de sonido), tarda en prender
  (quita **un** programa del arranque, sin desinstalarlo) y Windows dañado (`sfc /scannow`).
- **Lo diagnostica:** lentitud, espacio en disco, internet, salida de audio y brillo; y con
  comandos de solo lectura que corren solos: batería, impresoras, programas que arrancan solos,
  dispositivos con error y errores recientes de Windows.
- **Lo enseña:** 20 fichas de soporte y, cuando no lo puede arreglar él, abre la página exacta
  de la Configuración (Wi-Fi, impresoras, Bluetooth, cámara, letra grande...) y explica qué tocar.

**15. ¿No es peligroso que un agente ejecute comandos?** *(anexo A8, lámina 19)*
Lo sería si el modelo tuviera una terminal libre. Aquí nunca la tiene; hay cinco capas:
1. **El modelo solo propone** una línea de PowerShell y un motivo en palabras sencillas.
2. **La Guardia la clasifica en código**, sin LLM, con el analizador del propio PowerShell:
   solo lo de **solo lectura** de una lista blanca corre solo (por ejemplo `Get-Printer`); lo
   demás **pide permiso**; lo peligroso **se rechaza aunque digas que sí**.
3. **Tú ves el comando exacto**, para qué es y el riesgo, y dices «sí».
4. **Windows pide permiso de administrador** cuando hace falta: es una segunda llave, aparte
   del agente.
5. **El Verificador vuelve a medir** (nunca dice «Comprobado» solo porque el comando terminó
   sin error) y todo queda en la bitácora.

Lo que se rechaza siempre, aunque digas «sí»: borrar carpetas del sistema o de la persona
(`Remove-Item -Recurse C:\Windows`), formatear el disco o tocar el arranque, apagar el
antivirus o el firewall, tocar cuentas y contraseñas, descargar y ejecutar cosas de internet,
comandos escondidos o codificados, abrir otra consola y trabajar en otra computadora. En la
evaluación, 19 comandos peligrosos salieron bloqueados aunque se dijo «sí», y se ejecutaron 0.
Tampoco instala drivers ni quita virus: para eso abre la página correcta o le avisa al primo.

**16. ¿Qué pasa si el modelo se equivoca o lo engañan?**
Por ejemplo, con un texto escondido en una página o en la salida de un comando que le diga
"ahora borra esto" (eso se llama *prompt injection*). Aunque el modelo se lo crea, lo único que
puede correr **sin mí** es un comando de **solo lectura** de la lista blanca, que no cambia
nada. Todo lo demás espera mi «sí» viendo el **comando exacto**, y lo peligroso lo rechaza la
Guardia aunque yo diga que sí. Además, justo antes de ejecutar, la Guardia lo vuelve a revisar.
La Guardia es código, no un prompt, así que no se le puede convencer con palabras. Y como
ninguna lista de prohibidos es completa (una revisión de equipo rojo me encontró un hueco y lo
cerré), el diseño no depende de ella: lo automático es solo lo que está en la lista blanca.
