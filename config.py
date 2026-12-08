"""Rutas y parámetros compartidos de Primo Técnico."""
from pathlib import Path

RAIZ = Path(__file__).resolve().parent

# Carpeta de la demo: todo lo que el agente puede tocar vive aquí (lista blanca).
DEMO_DIR = Path(r"C:\PrimoDemo")
DEMO_BIN = DEMO_DIR / "bin"
DEMO_TEMP = DEMO_DIR / "Temp"
SEMBRADO = DEMO_DIR / "sembrado.json"
# PRIMO_MUSICA_WAV permite usar otra pista (por ejemplo una muda para las pruebas automáticas).
MUSICA_WAV = Path(__import__("os").environ.get("PRIMO_MUSICA_WAV") or DEMO_DIR / "musica.wav")

# Carpeta de los modelos de voz (Kokoro y Piper), que se descargan aparte.
# Por omisión: %USERPROFILE%\voz_motor\modelos; se puede cambiar con PRIMO_MODELOS_VOZ.
MODELOS_VOZ = Path(__import__("os").environ.get("PRIMO_MODELOS_VOZ") or Path.home() / "voz_motor" / "modelos")
VOZ_AGENTE = MODELOS_VOZ / "es_MX-ald-medium.onnx"  # voz de hombre
VOZ_VERIFICADOR = MODELOS_VOZ / "es_MX-claude-high.onnx"  # otra voz para distinguirlo

# Voz principal: Kokoro (más natural que Piper). Piper queda de respaldo.
MOTOR_VOZ = "kokoro"
KOKORO_MODELO = MODELOS_VOZ / "kokoro-v1.0.onnx"
KOKORO_VOCES = MODELOS_VOZ / "voices-v1.0.bin"
KOKORO_VOZ_AGENTE = "em_alex"        # hombre
KOKORO_VOZ_VERIFICADOR = "ef_dora"   # otra voz para que se distinga el Verificador
VOLUMEN_VOZ = 0.95                   # pico de la voz (0-1): fuerte sin saturar

# Oído: Gemini Flash-Lite transcribe (exacto, ~1 s, cuota aparte del planificador);
# si no hay red o cuota, Whisper local.
MODELOS_OIDO_NUBE = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]
PROMPT_OIDO = ("Transcribe exactamente lo que dice la persona en este audio, en español de México. "
               "Contexto: una persona mayor le habla a un asistente de soporte técnico sobre su computadora. "
               "Devuelve solo la transcripción, sin comillas ni comentarios. "
               "Si no se entiende nada o solo hay ruido, devuelve una cadena vacía.")

# Reconocimiento de voz (faster-whisper). "base" es rápido; "small" entiende mejor.
WHISPER_MODELO = "small"
WHISPER_PROMPT = (
    "Mi computadora está lenta, se traba, no se oye, volumen, música, "
    "captura de pantalla, temporales, internet, wifi, disco, programa, actualizador."
)

TECLA_HABLAR = "f9"
FRECUENCIA_MIC = 16000
ULTIMA_GRABACION = Path(__file__).resolve().parent / "pruebas" / "ultima_grabacion.wav"

# ---------------------------------------------------------------- seguridad (Guardia)
import os as _os

# Solo se pueden cerrar procesos cuyo ejecutable viva en estas carpetas.
CARPETAS_CERRABLES = [DEMO_BIN]
# Carpetas de temporales que limpiar_temporales puede mandar a la Papelera.
CARPETAS_TEMP = {
    "demo": DEMO_TEMP,
    "usuario": Path(_os.environ.get("TEMP", str(Path.home() / "AppData" / "Local" / "Temp"))),
}
# Procesos que jamás se tocan, aunque alguien los pida: Windows, su escritorio y el antivirus.
LISTA_NEGRA = {
    # núcleo de Windows
    "system", "registry", "memory compression", "memcompression", "secure system", "idle", "system idle process",
    "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe", "lsaiso.exe",
    "svchost.exe", "fontdrvhost.exe", "dwm.exe", "logonui.exe", "lockapp.exe", "userinit.exe",
    "spoolsv.exe", "conhost.exe", "dllhost.exe", "taskhostw.exe", "wudfhost.exe", "dashost.exe",
    "audiodg.exe", "wlanext.exe", "sppsvc.exe", "wmiprvse.exe", "smartscreen.exe", "consent.exe",
    # escritorio, menú Inicio, barra de tareas y teclado
    "explorer.exe", "sihost.exe", "ctfmon.exe", "runtimebroker.exe", "searchhost.exe",
    "searchapp.exe", "searchindexer.exe", "searchprotocolhost.exe", "searchfilterhost.exe",
    "startmenuexperiencehost.exe", "shellexperiencehost.exe", "shellhost.exe", "textinputhost.exe",
    "applicationframehost.exe", "widgetservice.exe", "msedgewebview2.exe", "taskmgr.exe",
    # seguridad: Windows Defender y antivirus comunes (ESET, Avast, AVG, Norton, McAfee, Kaspersky)
    "msmpeng.exe", "nissrv.exe", "mpdefendercoreservice.exe", "securityhealthservice.exe",
    "securityhealthsystray.exe", "ekrn.exe", "egui.exe", "eguiproxy.exe", "ehttpsrv.exe",
    "avastsvc.exe", "avastui.exe", "avgsvc.exe", "avgui.exe", "nortonsecurity.exe", "ns.exe",
    "mcshield.exe", "mfemms.exe", "avp.exe", "avpui.exe", "bdagent.exe", "vsserv.exe",
    "eoppframe.exe", "eservicehost.exe", "uihost.exe", "mbam.exe", "mbamtray.exe",
    # terminales: ahí puede estar corriendo el propio agente o el trabajo de alguien
    "windowsterminal.exe", "openconsole.exe", "wt.exe", "cmd.exe", "powershell.exe", "pwsh.exe",
    "wsl.exe", "wslhost.exe",
}
# Cualquier programa instalado en una de estas carpetas es del antivirus: nunca se cierra
# (así también quedan protegidos sus procesos auxiliares aunque no estén en la lista).
RUTAS_SEGURIDAD = (
    "\\eset\\", "\\windows defender", "\\microsoft\\windows defender", "\\mcafee", "\\avast",
    "\\avg\\", "\\norton", "\\kaspersky", "\\bitdefender", "\\malwarebytes", "\\sophos",
    "\\trend micro", "\\panda security", "\\webroot", "\\symantec", "\\security health",
)
# Intérpretes de Python: solo se cierran si NO son de este proyecto (el propio agente).
PYTHON_EXES = {"python.exe", "pythonw.exe", "py.exe", "pyw.exe"}
# Título de la ventana del panel: el navegador que la muestra nunca se cierra.
TITULO_PANEL = "Primo Técnico"

# Páginas de la Configuración de Windows que el agente puede abrir (lista blanca).
PAGINAS_CONFIG = {
    "sonido": "ms-settings:sound",
    "pantalla": "ms-settings:display",
    "wifi": "ms-settings:network-wifi",
    "red": "ms-settings:network-status",
    "bluetooth": "ms-settings:bluetooth",
    "impresoras": "ms-settings:printers",
    "actualizaciones": "ms-settings:windowsupdate",
    "almacenamiento": "ms-settings:storagesense",
    "camara": "ms-settings:privacy-webcam",
    "microfono": "ms-settings:privacy-microphone",
    "texto": "ms-settings:easeofaccess-display",
    "energia": "ms-settings:powersleep",
    "apps": "ms-settings:appsfeatures",
    "inicio": "ms-settings:startupapps",
}
# Brillo: nunca por debajo de esto (para que la pantalla no quede negra).
BRILLO_MINIMO = 10
# Capturas de pantalla: Imágenes\Capturas Primo
CARPETA_CAPTURAS = Path.home() / "Pictures" / "Capturas Primo"

# ---------------------------------------------------------------- agente
MAX_LLAMADAS_LLM = 4        # por incidente
LLM_ESPERA_S = 12           # máximo por petición a Gemini (sin esto, una petición colgada dejaba al Primo mudo)
LLM_PLAZO_S = 30            # máximo por llamada contando los modelos de respaldo; después sigue con plantilla
MAX_HERRAMIENTAS = 8        # por incidente
TURNOS_CORTO_PLAZO = 6
HISTORIAL_DB = RAIZ / "historial.sqlite"
BITACORA = RAIZ / "bitacora.jsonl"
PUERTO_PANEL = int(_os.environ.get("PRIMO_PUERTO") or 8765)  # PRIMO_PUERTO solo para pruebas
