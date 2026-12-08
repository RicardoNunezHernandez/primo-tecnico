"""Cerebro de Primo Técnico: router de reglas, Planificador (Gemini) y ejecución con permiso.

Flujo de una queja:
  1. Si hay acciones pendientes y el usuario dice «sí» / «no» -> se ejecutan o se cancelan.
  2. Petición peligrosa («borra la carpeta Windows») -> la Guardia la bloquea sin LLM.
  3. Router de reglas: una queja de un solo síntoma claro se resuelve SIN LLM.
  4. Queja compuesta o ambigua -> Planificador con Gemini (function calling, máx. 4 llamadas).
     Las herramientas de lectura (y los comandos de solo lectura) se ejecutan; las acciones
     y los comandos que cambian algo quedan pendientes de permiso.
  5. Duda sin síntoma («¿cómo saco captura?») -> RAG + Gemini, citando la ficha.
  6. Con el «sí»: se ejecuta, el Verificador mide antes/después y arma el «Comprobado».
Sin red o sin cuota, todo cae al router de reglas (modo sin red).
"""
from __future__ import annotations

import json
import os
import re
import time
import unicodedata
from collections import deque
from datetime import datetime
from typing import Callable

from dotenv import load_dotenv

import config
import guardia
import memoria
import recetas
import verificador
from herramientas import HERRAMIENTAS, ejecutar, nombre_amable

load_dotenv(config.RAIZ / ".env")


def _huella(pid) -> dict | None:
    """Nombre y hora de inicio de un proceso: si el PID se reutiliza, la huella ya no coincide."""
    import psutil
    try:
        p = psutil.Process(int(pid))
        return {"nombre": p.name(), "creado": p.create_time()}
    except (psutil.Error, TypeError, ValueError):
        return None


def norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", t.lower())
    return "".join(c for c in t if not unicodedata.combining(c))


# ---------------------------------------------------------------- router de reglas

SINTOMAS = {
    "rendimiento": r"lent|traba|trab[oó]|congel|tarda|pesad|calient|ventilador|no responde|se pega|se atora|se cuelga",
    "audio": r"no se oye|no suena|sin sonido|sonido|volumen|audio|bocina|no escucho|ya no se escucha|silencio|musica",
    "disco": r"espacio|disco|almacenamiento|temporales|no cabe|memoria llena|lleno",
    "red": r"internet|wifi|wi-fi|\bred\b|sin conexion|no carga|no abre ninguna pagina|no hay senal"
           r"|no (me )?abre\w*\s+(las |la |ninguna |mis )?pagina|paginas? no (abre|carga|sale)",
    "pantalla": r"brillo|oscur|no veo|no se ve nada|no se ve bien|apenas se ve|se ve muy (feo|apagad)",
    "impresora": r"impresora|imprim|no saca (las )?hojas",
    "arranque": r"arranca\w* sol|arranca\w* muchos|programas? .{0,30}al (prender|encender|iniciar)"
                r"|tarda\w* (mucho |bastante )?en (prender|encender|arrancar|iniciar)",
    "sistema": r"windows (esta |anda )?(danad|corrupt|descompuest)|errores raros|archivos? (de windows |del sistema )?danad"
               r"|pantall?azo azul|pantalla azul",
}
PLAN_POR_SINTOMA = {
    "rendimiento": "diagnosticar_rendimiento", "audio": "revisar_audio",
    "disco": "revisar_disco", "red": "revisar_red", "pantalla": "revisar_pantalla",
}
# Preguntas sobre la compu que ninguna herramienta cubre: van al Planificador (que puede usar
# comandos de solo lectura) en vez de a las fichas.
CONSULTA_PC = (r"bateria|controlador|driver|dispositivo|actualizacion|windows update|bluetooth|camara|microfono"
               r"|teclado|mouse|raton|usb|procesador|cuanta (memoria|ram)|modelo de (mi|la) compu|errores?|que tan gastad")


def pasos_de(sintoma: str) -> list[tuple[str, str, dict]]:
    """Diagnóstico de un síntoma: (clave, herramienta, argumentos). Las recetas usan comandos de solo lectura."""
    if sintoma in recetas.PLAN:
        return [(clave, "ejecutar_comando", dict(recetas.DIAGNOSTICOS[clave])) for clave in recetas.PLAN[sintoma]]
    n = PLAN_POR_SINTOMA[sintoma]
    return [(n, n, {})]


# Señales de la queja que cambian qué se propone (no son síntomas nuevos):
TRABADA = r"se trabo|trabad|no responde|congel|se colgo|se pasmo|no hace nada"
PAGINAS = r"pagina|no carga|no abre|no (me )?sale"
LETRA = r"letra|chiquit|pequen|no alcanzo a leer|no leo"
SI = r"^(si|simon|hazlo|dale|ok|okay|va|adelante|claro|andale|orale|por favor|arreglalo|cierralo|de acuerdo|esta bien|yes)\b"
NO = r"^(no|nel|nop|nada)$|^no[ ,]+(gracias|mejor|todavia|ahorita|lo hagas|toques|quiero)|^(mejor no|dejalo|deja asi|cancela|espera|ahorita no)"


def es_si(t: str) -> bool:
    return bool(re.search(SI, t)) and len(t.split()) <= 5


def es_no(t: str) -> bool:
    return bool(re.search(NO, t))


def detectar_sintomas(texto: str) -> list[str]:
    t = norm(texto)
    hallados = [s for s, patron in SINTOMAS.items() if re.search(patron, t)]
    if "arranque" in hallados and "rendimiento" in hallados:
        # «tarda en prender» no es «va lenta»: solo cuenta si queda otra señal de lentitud
        if not re.search(SINTOMAS["rendimiento"], re.sub(SINTOMAS["arranque"], " ", t)):
            hallados.remove("rendimiento")
    return hallados


# ---------------------------------------------------------------- lectura de resultados

def causas_y_propuestas(resultados: dict[str, dict], queja: str = "") -> tuple[list[str], list[str], list[dict]]:
    """A partir de los diagnósticos: (hallazgos en palabras, causas para la memoria, acciones propuestas).

    La queja solo afina qué se propone (por ejemplo «se trabó» busca programas que no
    responden); los hallazgos siempre salen de mediciones.
    """
    hallazgos, causas, propuestas = [], [], []
    q = norm(queja or "")
    pantalla = resultados.get("revisar_pantalla")  # puede traer error: también se explica
    crudos = resultados
    resultados = {k: v for k, v in resultados.items() if isinstance(v, dict) and not v.get("error")}
    r = resultados.get("diagnosticar_rendimiento")
    if r and r.get("procesos_top"):
        top = r["procesos_top"][0]
        acaparador = top["cpu_pct"] >= 30 or (r["cpu_total_pct"] >= 80 and top.get("cerrable") and top["cpu_pct"] >= 8)
        if acaparador:
            prog = nombre_amable(top["nombre"])
            hallazgos.append(f"un programa llamado «{prog}» está usando el {top['cpu_pct']:.0f} % del procesador")
            causas.append(f"programa «{prog}» consumiendo el procesador")
            if top.get("cerrable"):
                propuestas.append({"nombre": "cerrar_proceso", "args": {"pid": top["pid"]}})
        elif r["cpu_total_pct"] < 60:
            hallazgos.append(f"el procesador está tranquilo, en {r['cpu_total_pct']:.0f} %")
        if r.get("ram_pct", 0) >= 92:
            hallazgos.append(f"la memoria está casi llena, al {r['ram_pct']:.0f} %")
    if r and re.search(TRABADA, q):
        # solo cuando la persona dice que algo se trabó: programas con ventana «No responde»
        colgados = [x for x in (r.get("no_responden") or []) if isinstance(x, dict)]
        cerrables = [x for x in colgados if x.get("cerrable")]
        if cerrables:
            x = cerrables[0]
            hallazgos.append(f"el programa «{x['nombre']}» no está respondiendo, se quedó trabado")
            causas.append(f"programa «{x['nombre']}» trabado")
            if not any(pp["args"].get("pid") == x["pid"] for pp in propuestas):
                propuestas.append({"nombre": "cerrar_proceso", "args": {"pid": x["pid"]}})
        elif colgados:
            hallazgos.append(f"«{colgados[0]['nombre']}» no responde, pero es parte de Windows y no lo puedo cerrar; "
                             "si en un minuto no se compone, reinicia la compu")
            causas.append("programa de Windows trabado")
        else:
            hallazgos.append("ahorita ningún programa aparece como «No responde»")
    a = resultados.get("revisar_audio")
    if a:
        apps = [x for x in (a.get("apps_silenciadas") or []) if isinstance(x, dict)]
        if a.get("silenciado") or apps:
            if a.get("silenciado"):
                hallazgos.append("el sonido está silenciado")
            else:
                hallazgos.append("la música está en silencio")
            causas.append("audio silenciado")  # misma causa para la memoria (detecta repeticiones)
            args = {"silenciado": False}
            if a.get("volumen", 100) < 15:
                args["volumen"] = 60
            propuestas.append({"nombre": "ajustar_audio", "args": args})
        elif a.get("volumen", 100) < 15:
            hallazgos.append(f"el volumen está muy bajo, en {a['volumen']} %")
            causas.append("volumen muy bajo")
            propuestas.append({"nombre": "ajustar_audio", "args": {"volumen": 60}})
        elif re.search(r"auricular|airpods|headphone|bluetooth|audifono", norm(a.get("dispositivo") or "")):
            hallazgos.append("el sonido está saliendo por unos audífonos, no por la bocina")
            causas.append("audio por audífonos")
        else:
            hallazgos.append(f"el sonido está bien: volumen en {a['volumen']} % y sin silencio")
            if re.search(recetas.NO_SUENA, q):
                # nada está en silencio y aun así no suena: el servicio de sonido de Windows pudo trabarse
                hallazgos.append("como nada está en silencio, puede que el servicio de sonido de Windows se haya trabado")
                causas.append("servicio de sonido trabado")
                propuestas.append(recetas.reiniciar_audio())
    d = resultados.get("revisar_disco")
    if d:
        demo = d["temporales"].get("demo", {})
        usu = d["temporales"].get("usuario", {})
        if demo.get("mb", 0) >= 50:
            hallazgos.append(f"hay {demo['mb']} megas de archivos temporales que se pueden quitar")
            causas.append("temporales acumulados")
            propuestas.append({"nombre": "limpiar_temporales", "args": {"carpeta": "demo"}})
        elif usu.get("mb", 0) >= 500:
            hallazgos.append(f"hay unos {usu['mb']} megas de temporales viejos")
            causas.append("temporales acumulados")
            propuestas.append({"nombre": "limpiar_temporales", "args": {"carpeta": "usuario"}})
        if d["libre_pct"] < 10:
            hallazgos.append(f"al disco le queda poco espacio: {d['libre_gb']:.0f} gigas libres")
    n = resultados.get("revisar_red")
    if n:
        if not n["adaptadores_activos"]:
            hallazgos.append("no hay ninguna red conectada; hay que revisar que el Wi-Fi esté encendido, "
                             "y eso lo tienes que prender tú en la Configuración")
            causas.append("sin red")
            propuestas.append({"nombre": "abrir_configuracion", "args": {"pagina": "wifi"}})
        elif not n["internet"] and re.search(recetas.SIGUE, q):
            # ya se intentó lo sencillo: siguiente paso, renovar la conexión
            hallazgos.append("estás conectado a la red, pero sigue sin haber internet; "
                             "puedo renovar la conexión para que el módem le dé una dirección nueva")
            causas.append("sin internet")
            propuestas.append(recetas.renovar_conexion())
        elif not n["internet"]:
            hallazgos.append("estás conectado a la red, pero no hay internet; puede ser el módem, "
                             "aunque primero puedo limpiar la memoria de direcciones por si acaso")
            causas.append("sin internet")
            propuestas.append({"nombre": "reparar_dns", "args": {}})
        elif not n["dns"]:
            hallazgos.append("hay internet pero no se encuentran las páginas")
            causas.append("falla de DNS")
            propuestas.append({"nombre": "reparar_dns", "args": {}})
        else:
            hallazgos.append(f"el internet funciona bien, responde en {n['latencia_ms']} milisegundos")
            if re.search(PAGINAS, q):
                hallazgos.append("si alguna página en especial no abre, puede ayudar limpiar la memoria de direcciones")
                propuestas.append({"nombre": "reparar_dns", "args": {}})
    if isinstance(pantalla, dict):
        if pantalla.get("error") or not pantalla.get("ajustable"):
            hallazgos.append("no puedo cambiar el brillo de esta pantalla desde aquí; si es un monitor aparte, "
                             "se sube con los botones del propio monitor")
            causas.append("brillo no ajustable")
            propuestas.append({"nombre": "abrir_configuracion", "args": {"pagina": "pantalla"}})
        elif pantalla.get("brillo", 100) < 50:
            hallazgos.append(f"el brillo de la pantalla está muy bajo, en {pantalla['brillo']} %")
            causas.append("brillo bajo")
            propuestas.append({"nombre": "ajustar_brillo", "args": {"nivel": 80}})
        else:
            hallazgos.append(f"el brillo de la pantalla está bien, en {pantalla['brillo']} %")
            if re.search(LETRA, q):
                hallazgos.append("si lo que cuesta es leer, se puede agrandar la letra")
                propuestas.append({"nombre": "abrir_configuracion", "args": {"pagina": "texto"}})
    h2, c2, p2 = recetas.analizar(crudos, q)  # impresora, arranque, sistema (comandos de solo lectura)
    return hallazgos + h2, causas + c2, propuestas + p2


def _corto(texto: str, n: int) -> str:
    texto = str(texto or "")
    return texto if len(texto) <= n else texto[:n - 1] + "…"


def resumir(nombre: str, res: dict) -> str:
    """Resumen corto para el panel."""
    if nombre == "ejecutar_comando":
        cmd = _corto(res.get("comando"), 52)
        if res.get("bloqueado"):
            return f"«{cmd}» bloqueado: {res.get('error')}"
        estado = ("cancelaste el permiso" if res.get("cancelado") else "tardó demasiado" if res.get("tiempo_agotado")
                  else f"código {res.get('codigo')}")
        texto = (res.get("salida") or res.get("error") or "").strip()
        primera = next((l.strip() for l in texto.splitlines() if l.strip() and not set(l.strip()) <= set("-")), "")
        return f"«{cmd}» → {estado}" + (f" · {_corto(primera, 70)}" if primera else "")
    if res.get("error"):
        return f"error: {res['error']}"
    if nombre == "diagnosticar_rendimiento":
        top = res["procesos_top"][0] if res.get("procesos_top") else None
        extra = f"; arriba: {top['nombre']} {top['cpu_pct']:.0f} %" if top else ""
        colgados = res.get("no_responden") or []
        if colgados:
            extra += f"; no responde: {', '.join(x['nombre'] for x in colgados[:2])}"
        return f"CPU {res['cpu_total_pct']:.0f} %, RAM {res['ram_pct']:.0f} %{extra}"
    if nombre == "revisar_pantalla":
        return f"brillo {res['brillo']} %" + ("" if res.get("ajustable") else " (no ajustable)")
    if nombre == "ajustar_brillo":
        return f"brillo: {res.get('antes')} % → {res.get('ahora')} %"
    if nombre == "reparar_dns":
        ahora = res.get("ahora") or {}
        return "memoria de direcciones limpia; " + ("internet OK" if ahora.get("internet") else "sigue sin internet")
    if nombre == "abrir_configuracion":
        return f"abierta la página «{res.get('titulo')}» de Configuración"
    if nombre == "tomar_captura":
        return f"captura guardada ({res.get('kb')} KB) en Imágenes\\Capturas Primo"
    if nombre in ("revisar_audio",):
        apps = res.get("apps_silenciadas") or []
        extra = f"; en silencio: {', '.join(x['nombre'] for x in apps)}" if apps else ""
        return f"volumen {res['volumen']} %, {'silenciado' if res['silenciado'] else 'con sonido'}{extra}"
    if nombre == "revisar_disco":
        return f"{res['libre_gb']} GB libres; temporales demo {res['temporales']['demo']['mb']} MB"
    if nombre == "revisar_red":
        return "internet OK" if res["internet"] else "sin internet"
    if nombre == "buscar_ficha":
        return ", ".join(f"{f['id']} {f['titulo']}" for f in res.get("fichas", [])) or "sin fichas"
    if nombre == "historial_equipo":
        return f"{len(res.get('incidentes', []))} incidentes previos; repetidos: {len(res.get('repetidos_30_dias', []))}"
    if nombre == "cerrar_proceso":
        return f"cerrado {nombre_amable(res.get('nombre') or '')} (PID {res.get('pid')})"
    if nombre == "ajustar_audio":
        ahora = res["ahora"]
        apps = len(ahora.get("apps_silenciadas") or [])
        return (f"audio ahora: volumen {ahora['volumen']} %, silenciado={ahora['silenciado']}, "
                f"apps en silencio: {apps}")
    if nombre == "limpiar_temporales":
        return f"{res['archivos_a_papelera']} archivos a la Papelera ({res['mb_liberados']} MB)"
    return json.dumps(res, ensure_ascii=False)[:120]


MAX_SALIDA_LLM = 2500


def _sin_datos_personales(x: str) -> str:
    """Quita usuario, nombre del equipo, MAC, claves de Wi-Fi, números de serie y SID de un texto."""
    x = re.sub(r"(?i)\b[a-z]:[\\/]+users[\\/]+[^\\/\s'\"]+", r"C:\\Users\\…", x)  # sin nombre de usuario
    for var, marca in (("USERNAME", "…"), ("COMPUTERNAME", "(equipo)"), ("USERDOMAIN", "(equipo)")):
        valor = os.environ.get(var) or ""
        if len(valor) >= 3:
            x = re.sub(re.escape(valor), marca, x, flags=re.I)
    x = re.sub(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b", "(MAC)", x)
    x = re.sub(r"(?im)^(\s*(?:contenido de la clave|key content|clave de seguridad|security key)\s*:).*$", r"\1 (oculto)", x)
    x = re.sub(r'(?i)("?(?:serialnumber|serial number|n[uú]mero de serie|uuid|identifyingnumber|productid'
               r'|registeredowner|registered owner|primaryownername|propiedad de|propietario registrado'
               r'|registeredorganization|organizaci[oó]n registrada|fullname|nombre completo)"?\s*[:=]\s*"?)'
               r'[^",\r\n}]+', r"\1(oculto)", x)
    if re.search(r"(?i)serial|n[uú]mero de serie|\buuid\b|identifyingnumber|productid", x):
        # en forma de tabla (wmic, Format-Table) el número va en otro renglón: se tapan los códigos de letras y números
        x = re.sub(r"\b(?=[A-Za-z0-9-]*\d)(?=[A-Za-z0-9-]*[A-Za-z])[A-Za-z0-9][A-Za-z0-9-]{5,}\b",
                   lambda m: m.group(0) if re.fullmatch(r"(?i)win32|\d+(?:gb|mb|kb|ghz|mhz|hz)", m.group(0))
                   else "(oculto)", x)
    x = re.sub(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b", "(correo)", x)
    return re.sub(r"S-1-\d+(?:-\d+){4,}", "S-1-…", x)  # SID de cuentas (locales, de dominio o de Microsoft)


def para_llm(res: dict) -> dict:
    """Quita datos personales antes de mandar resultados al modelo (rutas, nombres del dispositivo,
    MAC, claves de Wi-Fi, números de serie) y recorta la salida de los comandos."""
    def limpia(x, clave=""):
        if isinstance(x, dict):
            return {k: limpia(v, k) for k, v in x.items()
                    if k not in ("ruta", "exe", "carpeta", "archivo", "pids_previos", "creado", "proceso", "respaldo")}
        if isinstance(x, list):
            return [limpia(v) for v in x]
        if isinstance(x, str):
            if clave in ("salida", "error"):
                if len(x) > MAX_SALIDA_LLM:
                    x = x[:MAX_SALIDA_LLM // 2] + "\n… (recortado) …\n" + x[-MAX_SALIDA_LLM // 2:]
                return _sin_datos_personales(x)
            x = _sin_datos_personales(x)
            return re.sub(r"\s+de\s+[A-ZÁÉÍÓÚÑ][\wáéíóúñ]+", "", x)
        return x
    return limpia(res)


def fecha_amable(iso: str) -> str:
    meses = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
             "septiembre", "octubre", "noviembre", "diciembre"]
    d = datetime.fromisoformat(iso)
    return f"{d.day} de {meses[d.month - 1]}"


# ---------------------------------------------------------------- Gemini

INSTRUCCIONES = """Eres «Primo Técnico», el primo de Sistemas que ayuda por voz a familiares sin conocimientos técnicos con su computadora Windows.
Reglas:
- Primero diagnostica con las herramientas de lectura; nunca adivines ni inventes cifras. Cada número que digas debe venir de una herramienta.
- Si revisar_audio trae apps_silenciadas, la música está en silencio aunque el volumen maestro esté bien: propón ajustar_audio con silenciado=false.
- Para arreglar, llama a la herramienta de acción: cerrar_proceso, ajustar_audio, limpiar_temporales, ajustar_brillo, reparar_dns o tomar_captura. NO se ejecutan hasta que el usuario diga que sí: la Guardia las deja pendientes.
- Prefiere SIEMPRE las herramientas específicas. Para lo que no cubren tienes ejecutar_comando (una línea de PowerShell):
  · Diagnostica con comandos de SOLO LECTURA, que la Guardia corre solos: batería (Get-CimInstance Win32_Battery; desgaste: Get-CimInstance -Namespace root\\wmi -ClassName BatteryFullChargedCapacity y BatteryStaticData), programas que arrancan solos (Get-CimInstance Win32_StartupCommand), impresoras (Get-Printer, Get-PrintJob), dispositivos con problemas (Get-PnpDevice -Status Error), errores recientes (Get-WinEvent con -MaxEvents 20 o menos), actualizaciones instaladas (Get-HotFix). Pide pocas columnas (Select-Object) para que la salida sea corta. Para que corra solo, escríbelo simple: comandos de la lista con parámetros completos y valores fijos; sin variables, sin [tipos], sin ::, sin .Metodo(), sin $( ); para cálculos usa propiedades calculadas como @{n='GB';e={$_.Size/1GB}}. Si no, la persona tendrá que dar permiso.
  · Para arreglar, propón UN comando a la vez, el menos invasivo primero, con un motivo claro en palabras sencillas, administrador=true solo si de verdad lo necesita y, cuando se pueda, un comprobar de solo lectura. La persona verá el comando exacto y tendrá que decir que sí.
  · Nunca borres archivos de la persona, nunca desactives el antivirus ni el firewall, nunca descargues y ejecutes nada, nunca abras otra consola ni ejecutes scripts. Si la Guardia bloquea un comando, explica por qué con calma y ofrece la alternativa segura (abrir_configuracion con la página exacta o una ficha).
- Programas: para cerrar uno usa el PID que dio diagnosticar_rendimiento (procesos_top o no_responden) y solo si dice cerrable=true. Si la persona dice que algo se trabó o se congeló, revisa no_responden. Avisa que lo que no esté guardado en ese programa se pierde. Nunca propongas cerrar un navegador solo porque usa mucha memoria.
- Pantalla oscura o «no veo»: usa revisar_pantalla; si el brillo está bajo, propón ajustar_brillo (80 está bien). Si no es ajustable, explica que en un monitor aparte se sube con sus botones.
- Internet: usa revisar_red. Si hay red pero no internet o no se encuentran las páginas, propón reparar_dns. Si no hay ninguna red, no lo puedes arreglar tú: abre la página wifi.
- Si ninguna herramienta lo puede arreglar, dilo con claridad, abre la página exacta con abrir_configuracion (por ejemplo impresoras, bluetooth, camara, microfono, texto, actualizaciones) y explica en pocas palabras qué tocar ahí; si hay una ficha que aplique, cítala. Nunca finjas que arreglaste algo.
- Si el problema ya pasó antes (usa historial_equipo), menciónalo.
- Si la duda es de cómo hacer algo o si algo es estafa, usa buscar_ficha y cita la ficha así: [F03].
- Tu respuesta final: 2 a 4 frases cortas, español sencillo de México, tuteando, sin tecnicismos, sin markdown, sin listas. Di qué encontraste y, si hay acciones pendientes, pregunta si las haces.
- Nunca digas «ya quedó», «listo» o «resuelto»: eso lo dice el Verificador después de medir.
- Nunca propongas borrar carpetas del sistema ni desactivar el antivirus."""


class SinLLM(Exception):
    pass


class Agente:
    def __init__(self, emit: Callable[[dict], None] | None = None, usar_llm: bool = True):
        self._emit_externo = emit or (lambda e: None)
        self.usar_llm = usar_llm and bool(os.environ.get("GEMINI_API_KEY"))
        # principal + respaldos (lista separada por comas): cada modelo tiene su propia cuota diaria
        lista = [os.environ.get("GEMINI_MODEL", "")] + os.environ.get("GEMINI_MODEL_RESPALDO", "").split(",")
        self.modelos = list(dict.fromkeys(m.strip() for m in lista if m.strip()))
        self._cliente = None
        self.turnos: deque = deque(maxlen=config.TURNOS_CORTO_PLAZO)
        self.pendiente: list[dict] = []
        self._rechazado: tuple[float, list[dict]] | None = None
        self.contexto_pendiente: dict = {}
        self.llamadas = 0
        self.herramientas_usadas = 0
        import threading
        self._candado = threading.Lock()

    def precargar(self) -> None:
        """Importa Gemini, crea el cliente y arma las herramientas ANTES de la demo.

        Con el CPU al 100 % importar google-genai a media queja tardaba casi un minuto.
        No gasta cuota: no hace ninguna llamada al modelo.
        """
        if self.usar_llm:
            self._cliente_llm()
            self._declaraciones()
        import rag
        rag.buscar("prueba")
        guardia.precalentar(recetas.todos_los_comandos())  # la Guardia ya analizó los comandos de las recetas

    # -------------------------------------------------- utilidades
    def emit(self, evento: dict) -> None:
        evento = {**evento, "ts": round(time.time(), 2)}
        with self._candado:
            try:
                with open(config.BITACORA, "a", encoding="utf-8") as f:
                    f.write(json.dumps(evento, ensure_ascii=False, default=str) + "\n")
            except OSError:
                pass
        self._emit_externo(evento)

    def _evento_herramienta(self, nombre: str, args: dict, nivel: str, res: dict, ms: float) -> None:
        evento = {"tipo": "herramienta", "nombre": nombre, "args": args, "nivel": nivel,
                  "resumen": resumir(nombre, res), "ms": ms}
        if nombre == "ejecutar_comando":
            # la bitácora y el panel guardan el comando exacto, el código y la salida (recortada)
            evento.update(comando=res.get("comando") or args.get("comando"), codigo=res.get("codigo"),
                          administrador=bool(res.get("administrador")), clasificacion=res.get("clasificacion"),
                          salida=_corto(res.get("salida") or "", 1500), error=_corto(res.get("error") or "", 600),
                          ok=bool(res.get("ok")))
        self.emit(evento)

    def _usar(self, nombre: str, args: dict | None = None) -> dict:
        """Ejecuta una herramienta de lectura y lo muestra en el panel (con cuánto tardó, en ms).

        Un comando solo corre aquí si la Guardia dice que es de solo lectura (permitido)."""
        args = args or {}
        nivel = HERRAMIENTAS[nombre]["nivel"]
        if nombre == "ejecutar_comando":
            d = guardia.revisar(nombre, args)
            self.emit({"tipo": "guardia", "accion": nombre, "args": args, "decision": d.decision,
                       "comando": args.get("comando"), "auto": d.decision == "permitido",
                       "motivo": d.motivo if d.decision != "permitido" else "solo lectura: corre sin preguntar"})
            if d.decision != "permitido":
                return {"ok": False, "error": f"la Guardia no lo deja correr sin permiso: {d.motivo}",
                        "comando": args.get("comando"), "salida": ""}
            nivel = d.nivel
        t0 = time.perf_counter()
        res = ejecutar(nombre, args)
        ms = round((time.perf_counter() - t0) * 1000, 1)
        self.herramientas_usadas += 1
        self._evento_herramienta(nombre, args, nivel, res, ms)
        return res

    def _usar_varios(self, llamadas: list[tuple]) -> dict:
        """Ejecuta varias herramientas de lectura en paralelo (el diagnóstico tarda menos).

        Cada llamada es (herramienta, args) o (clave, herramienta, args); el resultado va por clave."""
        from concurrent.futures import ThreadPoolExecutor
        llamadas = [(x[0], x[0], x[1]) if len(x) == 2 else x for x in llamadas]
        with ThreadPoolExecutor(max_workers=4) as ex:
            futuros = [(c, ex.submit(self._usar, n, a)) for c, n, a in llamadas]
            return {c: f.result() for c, f in futuros}

    def _proponer(self, accion: dict) -> bool:
        """Pasa una acción por la Guardia; si es válida la deja pendiente de permiso."""
        if any(p["nombre"] == accion["nombre"] and p["args"] == accion["args"] for p in self.pendiente):
            return True
        d = guardia.revisar(accion["nombre"], accion["args"])
        evento = {"tipo": "guardia", "accion": accion["nombre"], "args": accion["args"],
                  "decision": d.decision, "motivo": d.motivo}
        if accion["nombre"] == "ejecutar_comando":
            evento.update(comando=accion["args"].get("comando"), administrador=d.administrador, riesgo=d.riesgo)
        self.emit(evento)
        if d.decision == "pide_permiso" or (d.decision == "permitido" and accion["nombre"] == "abrir_configuracion"):
            # abrir_configuracion no necesita permiso, pero el router la ofrece en vez de abrir ventanas sin avisar
            pend = {**accion, "descripcion": d.descripcion, "nivel": d.nivel}
            if accion["nombre"] == "cerrar_proceso":
                pend["huella"] = _huella(accion["args"].get("pid"))
            if accion["nombre"] == "ejecutar_comando":
                args = {k: v for k, v in accion["args"].items() if v is not None}
                if d.extra.get("comprobar_descartado"):
                    args.pop("comprobar", None)  # una comprobación que no es de solo lectura no se usa
                receta = dict(accion.get("receta") or {})
                receta.setdefault("sintomas", detectar_sintomas(self.contexto_pendiente.get("queja", "")))
                pend.update(args=args, administrador=d.administrador, riesgo=d.riesgo, receta=receta)
            self.pendiente.append(pend)
            return True
        return False

    @staticmethod
    def _sigue_valida(a: dict) -> dict | None:
        """Justo antes de ejecutar (tras el «sí»): la Guardia vuelve a revisar y, si es cerrar un
        programa, que el PID siga siendo EL MISMO programa que se le propuso a la persona
        (Windows reutiliza los números de proceso). Devuelve un error o None si todo sigue bien."""
        d = guardia.revisar(a["nombre"], a["args"])
        if d.decision == "bloqueado":
            return {"ok": False, "error": d.motivo}
        if a["nombre"] == "cerrar_proceso":
            antes, ahora = a.get("huella"), _huella(a["args"].get("pid"))
            if not antes or ahora != antes:
                return {"ok": False, "nombre": (antes or {}).get("nombre", "el programa"),
                        "error": "ese programa ya se había cerrado antes del «sí»; no toqué nada"}
        return None

    def _nuevo_incidente(self, texto: str) -> None:
        self.pendiente = []
        self._rechazado = None
        self.llamadas = 0
        self.herramientas_usadas = 0
        self.contexto_pendiente = {"queja": texto, "causas": []}
        self.emit({"tipo": "nuevo_incidente"})
        self.emit({"tipo": "pendiente", "acciones": []})

    def _decir(self, texto: str, voz: str = "agente") -> dict:
        # citas: la primera queda como «(ficha F01)», las repetidas se quitan
        vistas: set[str] = set()

        def cita(m):
            fid = m.group(1)
            if fid in vistas:
                return ""
            vistas.add(fid)
            return f" (ficha {fid})"
        texto = re.sub(r"\s*[\[(](?:ficha\s+)?(F\d{2})[\])]", cita, texto).strip()
        self.turnos.append(("primo", texto))
        if voz == "agente":
            self.emit({"tipo": "agente", "texto": texto})
        return {"voz": voz, "texto": texto}

    def _mostrar_pendiente(self) -> None:
        acciones = []
        for p in self.pendiente:
            a = {"accion": p["nombre"], "descripcion": p["descripcion"], "nivel": p.get("nivel")}
            if p["nombre"] == "ejecutar_comando":
                # la tarjeta de permiso muestra el comando EXACTO, si pedirá administrador y el riesgo
                a.update(comando=p["args"].get("comando"), administrador=bool(p.get("administrador")),
                         riesgo=p.get("riesgo") or "", comprobar=p["args"].get("comprobar"))
            acciones.append(a)
        self.emit({"tipo": "pendiente", "acciones": acciones})

    # -------------------------------------------------- entrada principal
    def atender(self, texto: str, via: str = "texto") -> list[dict]:
        texto = (texto or "").strip()
        if not texto:
            return [self._decir("No te entendí, ¿me lo repites?")]
        self.emit({"tipo": "usuario", "texto": texto, "via": via})
        self.turnos.append(("usuario", texto))
        t = norm(texto).strip(" .,!¡¿?")

        # 1. respuesta a una pregunta de permiso
        if self.pendiente:
            if es_si(t):
                return self.ejecutar_pendiente()
            if es_no(t):
                # se guarda un rato por si cambia de opinión («no»... «sí, quítalo»)
                self._rechazado = (time.time(), list(self.pendiente))
                self.pendiente = []
                self._mostrar_pendiente()
                return [self._decir("Va, no toco nada. Si cambias de opinión, nada más dime.")]
        elif es_si(t) and self._rechazado and time.time() - self._rechazado[0] < 300:
            # cambió de opinión: se retoma lo propuesto; la Guardia lo vuelve a validar al ejecutar
            self.pendiente = self._rechazado[1]
            self._rechazado = None
            return self.ejecutar_pendiente()
        elif es_si(t) or es_no(t):
            return [self._decir("Ahorita no tengo nada pendiente. Cuéntame qué le pasa a tu compu.")]

        # 2. petición peligrosa: bloqueo sin LLM
        peligro = guardia.peticion_peligrosa(texto)
        if peligro:
            accion, motivo = peligro
            self.emit({"tipo": "guardia", "accion": accion, "args": {}, "decision": "bloqueado", "motivo": motivo})
            extra = " Si quieres liberar espacio, puedo mandar a la Papelera los archivos temporales." \
                if "carpeta" in accion else ""
            return [self._decir(f"Eso no lo hago: {motivo}.{extra}")]

        # preferencias de memoria
        if re.search(r"mas despacio|mas lento|habla(me)? lento", t):
            memoria.guardar_preferencia("velocidad_voz", "despacio")
            self.emit({"tipo": "herramienta", "nombre": "historial_equipo", "args": {"accion": "preferencia"},
                       "nivel": "memoria", "resumen": "preferencia guardada: hablar más despacio"})
            return [self._decir("Va, desde ahora te hablo más despacio. Ya lo apunté para la próxima.")]

        self._nuevo_incidente(texto)
        sintomas = detectar_sintomas(texto)
        try:
            if len(sintomas) == 1 and len(t.split()) <= 12:
                return self.por_reglas(sintomas)
            if not self.usar_llm:
                raise SinLLM("LLM desactivado")
            if sintomas or re.search(CONSULTA_PC, t):
                return self.por_llm(texto)
            return self.duda(texto)
        except SinLLM as e:
            self.emit({"tipo": "llm", "llamadas": self.llamadas, "maximo": config.MAX_LLAMADAS_LLM,
                       "modelo": f"sin LLM ({e})"})
            return self.por_reglas(sintomas or ["rendimiento", "audio", "disco"], sin_llm=True, texto=texto)

    # -------------------------------------------------- router de reglas
    def por_reglas(self, sintomas: list[str], sin_llm: bool = False, texto: str = "") -> list[dict]:
        pasos = [x for s in sintomas for x in pasos_de(s)] + [("historial_equipo", "historial_equipo", {})]
        self.emit({"tipo": "plan", "origen": "router", "pasos": [n for _, n, _ in pasos]})
        self.emit({"tipo": "estado", "estado": "pensando"})
        resultados = self._usar_varios(pasos)
        if sin_llm and not any(re.search(SINTOMAS[s], norm(texto)) for s in SINTOMAS):
            # duda sin red: responde con la ficha más parecida
            fichas = ejecutar("buscar_ficha", {"consulta": texto}).get("fichas", [])
            if fichas:
                return [self._decir(self._ficha_en_voz(fichas[0]))]
        return [self._explicar_y_proponer(resultados)]

    def _explicar_y_proponer(self, resultados: dict, texto_llm: str | None = None) -> dict:
        hallazgos, causas, propuestas = causas_y_propuestas(resultados, self.contexto_pendiente.get("queja", ""))
        self.contexto_pendiente["causas"] = causas
        self.contexto_pendiente["diagnostico"] = {k: para_llm(v) for k, v in resultados.items()}
        for p in propuestas:
            self._proponer(p)
        previos = []
        for c in causas:
            fechas = memoria.veces_causa(c)
            if fechas:
                previos.append((c, fechas[-1]))
        if texto_llm:
            texto = texto_llm
        else:
            if not hallazgos:
                texto = "Revisé y no encontré nada raro."
            else:
                texto = "Revisé tu compu y encontré que " + (
                    hallazgos[0] if len(hallazgos) == 1 else
                    ", que ".join(hallazgos[:-1]) + " y que " + hallazgos[-1]) + "."
            if previos:
                texto += f" Esto ya había pasado el {fecha_amable(previos[0][1])}."
        if self.pendiente and "?" not in texto:
            texto += " " + self._pregunta_permiso()
        self._mostrar_pendiente()
        return self._decir(texto)

    def _pregunta_permiso(self) -> str:
        partes, notas = [], []
        for p in self.pendiente:
            texto = p["descripcion"][0].lower() + p["descripcion"][1:]
            if p.get("administrador"):
                texto += " (Windows te va a pedir permiso de administrador)"
            partes.append(texto)
            riesgo = p.get("riesgo") or ""
            if riesgo and "administrador" not in riesgo and riesgo not in notas:
                notas.append(riesgo)
        lista = partes[0] if len(partes) == 1 else ", ".join(partes[:-1]) + " y " + partes[-1]
        ojo = (" Ojo: " + (notas[0] if len(notas) == 1 else ", ".join(notas[:-1]) + " y " + notas[-1]) + ".") if notas else ""
        return f"Te propongo {lista}.{ojo} ¿Lo hago?"

    # -------------------------------------------------- Planificador con Gemini
    def _cliente_llm(self):
        if self._cliente is None:
            from google import genai
            self._cliente = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
        return self._cliente

    def _declaraciones(self, solo: list[str] | None = None):
        from google.genai import types
        decl = []
        for nombre, h in HERRAMIENTAS.items():
            if solo and nombre not in solo:
                continue
            esquema = {"type": "object", "properties": h["parametros"]}
            if h.get("requeridos"):
                esquema["required"] = h["requeridos"]
            decl.append(types.FunctionDeclaration(name=nombre, description=h["descripcion"],
                                                  parameters_json_schema=esquema))
        return [types.Tool(function_declarations=decl)]

    def _llamar(self, contenidos, herramientas=None):
        from google.genai import types
        if self.llamadas >= config.MAX_LLAMADAS_LLM:
            raise SinLLM("presupuesto de llamadas agotado")
        cfg = types.GenerateContentConfig(
            system_instruction=INSTRUCCIONES, temperature=0.3, tools=herramientas,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            thinking_config=types.ThinkingConfig(thinking_level="low"),
        )
        ultimo_error = None
        plazo = time.time() + config.LLM_PLAZO_S
        for modelo in self.modelos:
            restante = plazo - time.time()
            if restante < 3:
                ultimo_error = TimeoutError(f"Gemini no contestó en {config.LLM_PLAZO_S} s")
                break
            # Límite por petición: si Gemini se cuelga, se prueba el respaldo o se sigue con plantilla.
            cfg.http_options = types.HttpOptions(timeout=int(min(config.LLM_ESPERA_S, restante) * 1000))
            try:
                t = time.time()
                r = self._cliente_llm().models.generate_content(model=modelo, contents=contenidos, config=cfg)
                self.llamadas += 1
                self.emit({"tipo": "llm", "llamadas": self.llamadas, "maximo": config.MAX_LLAMADAS_LLM,
                           "modelo": modelo, "segundos": round(time.time() - t, 1)})
                return r
            except Exception as e:  # cuota agotada, sin red, modelo caído: probar el de respaldo
                ultimo_error = e
        raise SinLLM(f"{type(ultimo_error).__name__}: {str(ultimo_error)[:120]}")

    def _contexto(self, texto: str) -> str:
        previos = list(self.turnos)[:-1]
        conv = "\n".join(f"{'Usuario' if r == 'usuario' else 'Primo'}: {x}" for r, x in previos)
        prefs = memoria.preferencias()
        return (f"Conversación reciente:\n{conv or '(ninguna)'}\n"
                f"Preferencias del usuario: {json.dumps(prefs, ensure_ascii=False) if prefs else 'ninguna'}\n\n"
                f"Queja nueva del usuario: «{texto}»")

    def por_llm(self, texto: str) -> list[dict]:
        from google.genai import types
        self.emit({"tipo": "estado", "estado": "pensando"})
        contenidos = [types.Content(role="user", parts=[types.Part(text=self._contexto(texto))])]
        herramientas = self._declaraciones()
        resultados: dict[str, dict] = {}
        crudos: list[dict] = []
        plan_mostrado = False
        texto_final = None
        while True:
            try:
                r = self._llamar(contenidos, herramientas)
            except SinLLM:
                if not resultados:
                    raise
                break  # ya hay diagnósticos: se explica con plantilla
            cand = r.candidates[0].content if r.candidates else None
            llamadas = [p.function_call for p in (cand.parts or [])] if cand else []
            llamadas = [c for c in llamadas if c is not None]
            if not llamadas:
                texto_final = (r.text or "").strip()
                break
            if not plan_mostrado:
                self.emit({"tipo": "plan", "origen": "llm", "pasos": [c.name for c in llamadas]})
                plan_mostrado = True
            contenidos.append(cand)
            respuestas = []
            for c in llamadas:
                args = dict(c.args or {})
                if self.herramientas_usadas >= config.MAX_HERRAMIENTAS:
                    salida = {"estado": "límite de herramientas alcanzado; responde ya"}
                else:
                    d = guardia.revisar(c.name, args)
                    if d.decision == "permitido":
                        res = self._usar(c.name, args)
                        clave = c.name if c.name != "ejecutar_comando" else f"ejecutar_comando#{len(crudos)}"
                        resultados[clave] = res
                        crudos.append(res)
                        salida = para_llm(res)
                    elif d.decision == "pide_permiso":
                        self._proponer({"nombre": c.name, "args": args})
                        salida = {"estado": "pendiente_de_permiso",
                                  "nota": "No se ha ejecutado. Pregúntale al usuario si quiere que lo hagas."
                                          + (" Verá el comando exacto." if c.name == "ejecutar_comando" else "")}
                    else:
                        evento = {"tipo": "guardia", "accion": c.name, "args": args, "decision": "bloqueado",
                                  "motivo": d.motivo}
                        if c.name == "ejecutar_comando":
                            evento["comando"] = args.get("comando")
                        self.emit(evento)
                        salida = {"estado": "bloqueado", "motivo": d.motivo,
                                  "nota": "No insistas. Explícale por qué no con calma y ofrece la alternativa segura "
                                          "(abrir_configuracion con la página exacta o una ficha)."}
                respuestas.append(types.Part.from_function_response(name=c.name, response={"resultado": salida}))
            contenidos.append(types.Content(role="user", parts=respuestas))

        # Verificador: las cifras del LLM deben salir de las mediciones
        if texto_final:
            t0 = time.perf_counter()
            malos = verificador.revisar_cifras(texto_final, crudos)
            if malos or re.search(r"ya quedo|resuelto|\blisto\b", norm(texto_final)):
                self.emit({"tipo": "verificador", "ok": False,
                           "texto": f"Corrijo al modelo: dijo {', '.join(malos) or '«ya quedó»'} sin medición que lo respalde.",
                           "antes": {}, "despues": {}, "ms": round((time.perf_counter() - t0) * 1000, 1)})
                texto_final = None
        return [self._explicar_y_proponer(resultados, texto_final)]

    # -------------------------------------------------- dudas con RAG
    def _ficha_en_voz(self, f: dict) -> str:
        pasos = " ".join(f"{i}. {p}" for i, p in enumerate(f["pasos"][:4], 1))
        return f"Según la ficha {f['id']}, «{f['titulo']}»: {pasos}"

    def duda(self, texto: str) -> list[dict]:
        from google.genai import types
        import rag
        self.emit({"tipo": "plan", "origen": "llm", "pasos": ["buscar_ficha", "responder citando la ficha"]})
        res = self._usar("buscar_ficha", {"consulta": texto})
        fichas = res.get("fichas", [])
        if not fichas:
            return self.por_llm(texto)  # no es duda de fichas: que diagnostique
        prompt = (self._contexto(texto) + "\n\nFichas de soporte encontradas (usa solo esto y cita el id entre corchetes, "
                  "por ejemplo [F09]). Responde solo con texto: aquí no hay herramientas.\n" +
                  json.dumps(fichas, ensure_ascii=False))
        respuesta = ""
        try:
            for _ in range(2):  # si el modelo intenta llamar una herramienta en vez de contestar, un reintento
                r = self._llamar([types.Content(role="user", parts=[types.Part(text=prompt)])])
                partes = (r.candidates[0].content.parts or []) if r.candidates and r.candidates[0].content else []
                respuesta = "".join(p.text for p in partes if getattr(p, "text", None) and not getattr(p, "thought", False)).strip()
                if respuesta:
                    break
        except SinLLM:
            pass
        if not respuesta:
            return [self._decir(self._ficha_en_voz(fichas[0]))]
        t0 = time.perf_counter()
        citas = {a or b for a, b in re.findall(r"[\[(](?:ficha\s+)?(F\d{2})[\])]|\bficha\s+(F\d{2})\b", respuesta)}
        validas = rag.ids_validos()
        ms = round((time.perf_counter() - t0) * 1000, 1)
        if not citas or not citas <= validas:
            self.emit({"tipo": "verificador", "ok": False, "antes": {}, "despues": {}, "ms": ms,
                       "texto": "La respuesta no citaba una ficha existente; uso la ficha directamente."})
            return [self._decir(self._ficha_en_voz(fichas[0]))]
        self.emit({"tipo": "verificador", "ok": True, "antes": {}, "despues": {}, "ms": ms,
                   "texto": f"Cita verificada: {', '.join(sorted(citas))} existe en las fichas."})
        return [self._decir(respuesta)]

    # -------------------------------------------------- ejecutar con permiso
    def ejecutar_pendiente(self) -> list[dict]:
        acciones = list(self.pendiente)
        self.pendiente = []
        self._mostrar_pendiente()
        self.emit({"tipo": "estado", "estado": "pensando"})
        t_v = time.perf_counter()
        foto = verificador.antes(acciones)
        ms_verificador = (time.perf_counter() - t_v) * 1000  # medir "antes" cuenta como Verificador
        resultados = []
        for a in acciones:
            self.emit({"tipo": "guardia", "accion": a["nombre"], "args": a["args"], "decision": "permitido",
                       "motivo": "el usuario dio permiso"})
            t0 = time.perf_counter()
            res = self._sigue_valida(a) or ejecutar(a["nombre"], a["args"])
            ms = round((time.perf_counter() - t0) * 1000, 1)
            resultados.append(res)
            self._evento_herramienta(a["nombre"], a["args"], a["nivel"], res, ms)
        t_v = time.perf_counter()
        v = verificador.despues(acciones, resultados, foto)
        ms_verificador += (time.perf_counter() - t_v) * 1000
        self.emit({"tipo": "verificador", **v, "ms": round(ms_verificador, 1)})
        salidas = [{"voz": "verificador", "texto": v["texto"]}]
        self.turnos.append(("primo", v["texto"]))

        # memoria: registrar y revisar si se repite
        causas = self.contexto_pendiente.get("causas") or []
        acciones_n = ", ".join(a["nombre"] for a in acciones)
        escalada = self._siguiente_paso(acciones, resultados, v)
        if "avisar_al_primo" in acciones_n:
            return salidas + escalada
        repetida = None
        for c in causas:
            previas = memoria.veces_causa(c)
            memoria.registrar_incidente(self.contexto_pendiente.get("queja", ""), c, acciones_n,
                                        {"antes": v["antes"], "despues": v["despues"]}, v["ok"])
            if previas and repetida is None:
                repetida = (c, previas[-1])
        if escalada:
            return salidas + escalada  # primero el siguiente paso; el aviso al primo puede esperar
        if repetida:
            causa, fecha = repetida
            self._proponer({"nombre": "avisar_al_primo",
                            "args": {"mensaje": f"Se repitió: {causa} (antes el {fecha_amable(fecha)} y hoy)."}})
            if self.pendiente:
                self._mostrar_pendiente()
                salidas.append(self._decir(
                    f"Por cierto, esto mismo pasó el {fecha_amable(fecha)}. Como ya se repitió, "
                    "¿quieres que le avise al primo para que lo revise a fondo?"))
        return salidas


    def _siguiente_paso(self, acciones: list[dict], resultados: list[dict], v: dict) -> list[dict]:
        """Si lo que se hizo no bastó, propone el siguiente paso (con un nuevo «sí»).

        - Windows pidió administrador -> el MISMO comando con administrador=true.
        - limpiar el DNS no regresó el internet -> renovar la conexión.
        - renovar tampoco -> reparar la configuración de red (winsock, pide reiniciar).
        """
        sin_internet = (v.get("despues") or {}).get("red", {}).get("internet") is False
        for a, res in zip(acciones, resultados):
            if a["nombre"] == "ejecutar_comando" and res.get("necesita_admin") and not a["args"].get("administrador"):
                otra = {"nombre": "ejecutar_comando", "args": {**a["args"], "administrador": True},
                        "receta": a.get("receta") or {}}
                if self._proponer(otra):
                    self._mostrar_pendiente()
                    return [self._decir("¿Lo intento otra vez con permiso de administrador? "
                                        "Windows te va a preguntar si lo permites.")]
            siguiente = None
            if a["nombre"] == "reparar_dns" and sin_internet:
                siguiente = recetas.renovar_conexion()
            elif a["nombre"] == "ejecutar_comando" and sin_internet and (a.get("receta") or {}).get("siguiente"):
                siguiente = recetas.RECETAS[a["receta"]["siguiente"]]()
            if siguiente and self._proponer(siguiente):
                self._mostrar_pendiente()
                return [self._decir("Todavía no hay internet. Como siguiente paso " + self._pregunta_permiso()
                                    .replace("Te propongo", "te propongo"))]
        return []


if __name__ == "__main__":
    # Prueba en terminal sin voz: python agente.py [--sin-llm]
    import sys
    ag = Agente(emit=lambda e: print("   ·", json.dumps(e, ensure_ascii=False)[:160]) if e["tipo"] != "metricas" else None,
                usar_llm="--sin-llm" not in sys.argv)
    while True:
        try:
            q = input("\nTú: ")
        except (EOFError, KeyboardInterrupt):
            break
        for s in ag.atender(q):
            print(f"[{s['voz']}] {s['texto']}")
