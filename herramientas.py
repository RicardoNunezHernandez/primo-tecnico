"""Herramientas de Primo Técnico: lo único que el agente puede hacer en la PC.

Cada herramienta tiene un nivel que la Guardia usa para decidir:
  lectura      solo mira (se ejecuta sin preguntar)
  memoria      lee o escribe el historial del equipo
  reversible   cambia algo que se puede deshacer (pide permiso)
  irreversible no se puede deshacer (pide permiso y se valida con listas blancas)
  comando      ejecutar_comando: una línea de PowerShell «con correa». La Guardia la
               analiza en código: solo lectura de la lista blanca -> corre sola;
               peligrosa -> bloqueada aunque digan que sí; lo demás -> pide permiso.

El mismo registro (HERRAMIENTAS) lo usan el agente con Gemini y el servidor MCP.
"""
from __future__ import annotations

import os
import shutil
import socket
import time
from pathlib import Path

import psutil

import config
from audio_sistema import apps_silenciadas, fijar_audio, leer_audio, quitar_silencio_apps

NCPU = psutil.cpu_count() or 1
_audio_previo: dict | None = None  # para «deshaz lo último» del audio
_brillo_previo: int | None = None  # para deshacer el cambio de brillo


# ---------------------------------------------------------------- utilidades

# Nombres que la gente reconoce, para decirlos en voz alta.
APPS_AMABLES = {
    "chrome.exe": "Google Chrome", "msedge.exe": "Microsoft Edge", "brave.exe": "Brave",
    "firefox.exe": "Firefox", "opera.exe": "Opera", "winword.exe": "Word", "excel.exe": "Excel",
    "powerpnt.exe": "PowerPoint", "outlook.exe": "Outlook", "olk.exe": "Outlook",
    "ms-teams.exe": "Teams", "teams.exe": "Teams", "zoom.exe": "Zoom", "spotify.exe": "Spotify",
    "whatsapp.exe": "WhatsApp", "whatsapp.root.exe": "WhatsApp", "discord.exe": "Discord",
    "steam.exe": "Steam", "steamwebhelper.exe": "Steam", "epicgameslauncher.exe": "Epic Games",
    "telegram.exe": "Telegram", "notepad.exe": "Bloc de notas", "mspaint.exe": "Paint",
    "calculatorapp.exe": "Calculadora", "code.exe": "Visual Studio Code", "vlc.exe": "VLC",
    "acrord32.exe": "Adobe Reader", "acrobat.exe": "Adobe Acrobat", "onedrive.exe": "OneDrive",
    "photos.exe": "Fotos", "microsoft.photos.exe": "Fotos", "skype.exe": "Skype",
    "obs64.exe": "OBS", "minecraft.exe": "Minecraft", "robloxplayerbeta.exe": "Roblox",
    "python.exe": "Python", "pythonw.exe": "Python",
}


def nombre_amable(nombre: str) -> str:
    """«actualizador_falso.exe» -> «actualizador falso»; «chrome.exe» -> «Google Chrome»."""
    conocido = APPS_AMABLES.get((nombre or "").lower())
    if conocido:
        return conocido
    base = nombre.rsplit(".", 1)[0] if nombre.lower().endswith(".exe") else nombre
    return base.replace("_", " ").replace("-", " ").strip()


def _dentro_de(ruta: str | Path, carpetas) -> bool:
    try:
        r = Path(ruta).resolve()
    except Exception:
        return False
    for c in carpetas:
        try:
            r.relative_to(Path(c).resolve())
            return True
        except ValueError:
            continue
    return False


# ---------------------------------------------------------------- ventanas (user32, sin comandos)

def _ventanas() -> list[dict]:
    """Ventanas principales visibles con título: pid, título y si Windows dice que no responde."""
    import ctypes
    from ctypes import wintypes
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.IsHungAppWindow.argtypes = [wintypes.HWND]
    u.IsWindowVisible.argtypes = [wintypes.HWND]
    u.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    u.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    u.GetWindow.restype = wintypes.HWND
    try:  # ventana «fantasma» que Windows pone encima de una que no responde
        fantasma = u.HungWindowFromGhostWindow
        fantasma.argtypes = [wintypes.HWND]
        fantasma.restype = wintypes.HWND
    except AttributeError:
        fantasma = None
    filas: list[dict] = []

    def pid_de(h) -> int:
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(h, ctypes.byref(pid))
        return pid.value

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cada(h, _):
        try:
            if not u.IsWindowVisible(h) or u.GetWindow(h, 4):  # 4 = GW_OWNER (diálogos sueltos no)
                return True
            n = u.GetWindowTextLengthW(h)
            if n <= 0:
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(h, buf, n + 1)
            cls = ctypes.create_unicode_buffer(64)
            u.GetClassNameW(h, cls, 64)
            if cls.value == "Ghost" and fantasma:
                real = fantasma(h)
                if real:
                    filas.append({"pid": pid_de(real), "titulo": buf.value, "colgada": True})
                return True
            filas.append({"pid": pid_de(h), "titulo": buf.value, "colgada": bool(u.IsHungAppWindow(h))})
        except Exception:
            pass
        return True

    u.EnumWindows(cada, 0)
    return filas


def _pids_con_ventana_panel() -> set[int]:
    """Procesos dueños de la ventana del panel de Primo Técnico."""
    try:
        return {v["pid"] for v in _ventanas() if config.TITULO_PANEL.lower() in v["titulo"].lower()}
    except Exception:
        return set()


def _sesion(pid: int) -> int | None:
    import ctypes
    from ctypes import wintypes
    sid = wintypes.DWORD()
    if ctypes.windll.kernel32.ProcessIdToSessionId(wintypes.DWORD(pid), ctypes.byref(sid)):
        return sid.value
    return None


def es_panel(nombre: str, cmdline: str) -> bool:
    """¿Es el navegador que muestra el panel? (msedge con --app=http://127.0.0.1:...)."""
    c = (cmdline or "").lower()
    return (nombre or "").lower() == "msedge.exe" and ("--app=http://127.0.0.1" in c or "127.0.0.1:" in c)


def _es_del_proyecto(proc: psutil.Process) -> bool:
    """¿Este Python corre algo de este proyecto (el agente, el panel, el servidor MCP...)?"""
    raiz = str(config.RAIZ).lower()
    try:
        if raiz in (proc.exe() or "").lower():
            return True
    except (psutil.Error, OSError):
        return True  # si no se puede ver, mejor no tocarlo
    try:
        if raiz in " ".join(proc.cmdline()).lower():
            return True
    except (psutil.Error, OSError):
        return True
    try:
        return _dentro_de(proc.cwd(), [config.RAIZ])
    except (psutil.Error, OSError):
        return True


def es_cerrable(proc: psutil.Process) -> tuple[bool, str]:
    """¿Este proceso se puede cerrar? Devuelve (sí/no, motivo).

    Sí: programas del usuario (su cuenta y su sesión) que no sean de Windows, del
    antivirus, ni del propio Primo Técnico. También los de la carpeta de la demo.
    """
    try:
        nombre = proc.name().lower()
        amable = nombre_amable(proc.name())
        if proc.pid in (0, 4) or nombre in config.LISTA_NEGRA:
            return False, f"«{amable}» es parte de Windows o del antivirus"
        yo = psutil.Process()
        propios = {yo.pid} | {p.pid for p in yo.parents()}
        try:
            propios |= {h.pid for h in yo.children(recursive=True)}
        except psutil.Error:
            pass
        if proc.pid in propios:
            return False, "es parte del propio Primo Técnico"
        exe = proc.exe()
    except psutil.NoSuchProcess:
        return False, "ese proceso ya no existe"
    except psutil.AccessDenied:
        return False, "Windows no deja ni ver ese proceso (es del sistema)"
    try:
        if proc.username() != yo.username():
            return False, f"«{amable}» es de otro usuario o del sistema"
        if _sesion(proc.pid) != _sesion(yo.pid):
            return False, f"«{amable}» no es de esta sesión"
    except psutil.AccessDenied:
        return False, f"«{amable}» es del sistema"
    except psutil.NoSuchProcess:
        return False, "ese proceso ya no existe"
    if _dentro_de(exe, config.CARPETAS_CERRABLES):
        return True, "programa en la lista de cerrables"
    if any(r in (exe or "").lower() for r in config.RUTAS_SEGURIDAD):
        return False, f"«{amable}» es parte del antivirus"
    if _dentro_de(exe, [Path(os.environ.get("SystemRoot", r"C:\Windows"))]) and nombre != "notepad.exe" \
            and nombre != "mspaint.exe":
        return False, f"«{amable}» es parte de Windows"
    if nombre in config.PYTHON_EXES and _es_del_proyecto(proc):
        return False, "es parte del propio Primo Técnico"
    # el programa completo: un navegador tiene un proceso principal y muchos hijos con el mismo .exe
    try:
        cadena = [proc] + [p for p in proc.parents() if p.name().lower() == nombre]
    except psutil.Error:
        cadena = [proc]
    panel = _pids_con_ventana_panel()
    for p in cadena:
        try:
            if p.pid in propios:
                return False, "es parte del propio Primo Técnico"
            if p.pid in panel or es_panel(p.name(), " ".join(p.cmdline())):
                return False, "ahí está abierto el panel de Primo Técnico"
        except psutil.Error:
            continue
    return True, "programa del usuario (no es de Windows)"


def _raiz_programa(proc: psutil.Process) -> psutil.Process:
    """El proceso principal del programa: sube por los padres mientras tengan el mismo .exe.

    Así «cerrar Google Chrome» cierra Chrome completo y no solo una pestaña suelta.
    """
    raiz = proc
    try:
        exe = os.path.normcase(proc.exe())
        for p in proc.parents():
            try:
                if os.path.normcase(p.exe()) != exe:
                    break
            except psutil.Error:
                break
            raiz = p
    except psutil.Error:
        pass
    return raiz


def _tam_carpeta(carpeta: Path, max_archivos: int = 5000) -> tuple[int, int]:
    """Bytes y número de archivos de una carpeta (con tope para no tardar)."""
    total = n = 0
    if not carpeta.exists():
        return 0, 0
    for raiz, _, archivos in os.walk(carpeta):
        for a in archivos:
            try:
                total += os.path.getsize(os.path.join(raiz, a))
                n += 1
            except OSError:
                pass
            if n >= max_archivos:
                return total, n
    return total, n


def medir_cpu(intervalo: float = 1.0) -> float:
    return round(psutil.cpu_percent(interval=intervalo), 1)


# ---------------------------------------------------------------- lectura

def diagnosticar_rendimiento() -> dict:
    """CPU total, RAM y los 5 procesos que más consumen."""
    procs = []
    for p in psutil.process_iter(["pid", "name"]):
        try:
            p.cpu_percent(None)
            procs.append(p)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    cpu_total = psutil.cpu_percent(interval=1.0)
    filas = []
    for p in procs:
        try:
            if p.pid == 0:
                continue
            cpu = p.cpu_percent(None) / NCPU
            ram = p.memory_info().rss / 2**20
            filas.append((cpu, ram, p))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    filas.sort(key=lambda f: (f[0], f[1]), reverse=True)
    top = []
    for cpu, ram, p in filas[:5]:
        try:
            exe = p.exe()
        except (psutil.AccessDenied, psutil.NoSuchProcess):
            exe = None
        cerrable, _ = es_cerrable(p)
        top.append({"nombre": p.info["name"], "pid": p.pid, "cpu_pct": round(cpu, 1),
                    "ram_mb": round(ram), "ruta": exe, "cerrable": cerrable})
    mas_ram = []
    for cpu, ram, p in sorted(filas, key=lambda f: f[1], reverse=True):
        if len(mas_ram) >= 3:
            break
        if p.pid <= 4 or (p.info["name"] or "").lower() in config.LISTA_NEGRA:
            continue
        mas_ram.append({"nombre": nombre_amable(p.info["name"]), "pid": p.pid, "ram_mb": round(ram)})
    vm = psutil.virtual_memory()
    return {"cpu_total_pct": round(cpu_total, 1), "ram_pct": round(vm.percent, 1),
            "ram_libre_gb": round(vm.available / 2**30, 1), "procesos_top": top,
            "mas_ram": mas_ram, "no_responden": programas_que_no_responden()}


def programas_que_no_responden() -> list[dict]:
    """Programas con una ventana que Windows marca como «No responde» (IsHungAppWindow)."""
    try:
        ventanas = _ventanas()
    except Exception:
        return []
    vistos, salida = set(), []
    for v in ventanas:
        if not v["colgada"] or v["pid"] in vistos:
            continue
        vistos.add(v["pid"])
        try:
            p = psutil.Process(v["pid"])
            nombre = p.name()
            try:
                exe = p.exe()
            except psutil.Error:
                exe = None
            cerrable, _ = es_cerrable(p)
        except psutil.Error:
            continue
        salida.append({"nombre": nombre_amable(nombre), "proceso": nombre, "pid": v["pid"],
                       "ruta": exe, "cerrable": cerrable})
    return salida


def _estado_audio() -> dict:
    """Volumen maestro + las aplicaciones silenciadas (solo nombres que se pueden decir)."""
    estado = leer_audio()
    estado["apps_silenciadas"] = [{"nombre": a["nombre"], "volumen": a["volumen"]} for a in apps_silenciadas()]
    return estado


def revisar_audio() -> dict:
    """Dispositivo de salida, volumen maestro, silencio y aplicaciones silenciadas (como la música)."""
    return _estado_audio()


def revisar_disco() -> dict:
    """Espacio libre en C: y tamaño de las carpetas de temporales permitidas."""
    uso = shutil.disk_usage("C:\\")
    temporales = {}
    for clave, carpeta in config.CARPETAS_TEMP.items():
        b, n = _tam_carpeta(carpeta)
        temporales[clave] = {"carpeta": str(carpeta), "mb": round(b / 2**20), "archivos": n}
    return {"libre_gb": round(uso.free / 2**30, 1), "total_gb": round(uso.total / 2**30, 1),
            "libre_pct": round(uso.free / uso.total * 100, 1), "temporales": temporales}


def revisar_red() -> dict:
    """Adaptador activo, conexión a internet y resolución de nombres (sin comandos)."""
    activos = [n for n, s in psutil.net_if_stats().items()
               if s.isup and "loopback" not in n.lower() and "vethernet" not in n.lower()]
    t = time.time()
    try:
        socket.create_connection(("8.8.8.8", 53), timeout=2).close()
        internet, ms = True, round((time.time() - t) * 1000)
    except OSError:
        internet, ms = False, None
    try:
        socket.setdefaulttimeout(2)
        socket.gethostbyname("www.google.com")
        dns = True
    except OSError:
        dns = False
    finally:
        socket.setdefaulttimeout(None)
    return {"adaptadores_activos": activos, "internet": internet, "latencia_ms": ms, "dns": dns}


_hilo_brillo = None


def _en_hilo_brillo(fn, *args):
    """El brillo usa WMI (COM): todo se hace en un solo hilo que vive siempre, con COM iniciado.

    Si cada hilo del diagnóstico usara WMI por su cuenta, Windows llenaría la consola de
    avisos al liberar objetos COM de hilos que ya terminaron.
    """
    global _hilo_brillo
    if _hilo_brillo is None:
        from concurrent.futures import ThreadPoolExecutor

        def iniciar():
            try:
                import pythoncom
                pythoncom.CoInitialize()
            except Exception:
                pass
        _hilo_brillo = ThreadPoolExecutor(max_workers=1, thread_name_prefix="primo-brillo", initializer=iniciar)
    return _hilo_brillo.submit(fn, *args).result(timeout=15)


def _leer_brillo_directo() -> int:
    import screen_brightness_control as sbc
    valor = sbc.get_brightness(display=0)
    if isinstance(valor, list):
        valor = valor[0]
    return int(valor)


def _fijar_brillo_directo(nivel: int) -> None:
    import screen_brightness_control as sbc
    sbc.set_brightness(nivel, display=0)


def _leer_brillo() -> int:
    """Brillo de la pantalla principal (0-100). En laptops usa WMI; lanza excepción si no se puede."""
    return _en_hilo_brillo(_leer_brillo_directo)


def revisar_pantalla() -> dict:
    """Brillo actual de la pantalla y si se puede ajustar desde aquí."""
    try:
        brillo = _leer_brillo()
    except Exception as e:
        return {"ok": False, "ajustable": False,
                "error": f"no pude leer el brillo de esta pantalla ({type(e).__name__})"}
    return {"ok": True, "brillo": brillo, "ajustable": True}


PAGINAS_AMABLES = {
    "sonido": "Sonido", "pantalla": "Pantalla", "wifi": "Wi-Fi", "red": "Red e internet",
    "bluetooth": "Bluetooth", "impresoras": "Impresoras", "actualizaciones": "Windows Update",
    "almacenamiento": "Almacenamiento", "camara": "permisos de la cámara",
    "microfono": "permisos del micrófono", "texto": "tamaño del texto", "energia": "Energía y suspensión",
    "apps": "Aplicaciones instaladas", "inicio": "Aplicaciones de arranque",
}


def abrir_configuracion(pagina: str) -> dict:
    """Abre una página de la Configuración de Windows (solo las de la lista blanca)."""
    uri = config.PAGINAS_CONFIG.get(str(pagina or "").strip().lower())
    if not uri:
        return {"ok": False, "error": f"«{pagina}» no está en la lista de páginas que puedo abrir"}
    os.startfile(uri)  # abre la app Configuración; no ejecuta ningún comando
    return {"ok": True, "pagina": str(pagina).strip().lower(),
            "titulo": PAGINAS_AMABLES.get(str(pagina).strip().lower(), pagina)}


def buscar_ficha(consulta: str) -> dict:
    """RAG: las 3 fichas de soporte más relevantes, con su id para citarlas."""
    import rag
    return {"fichas": rag.buscar(consulta, k=3)}


def historial_equipo(accion: str = "leer", clave: str | None = None, valor: str | None = None) -> dict:
    """Memoria de largo plazo: leer incidentes anteriores o guardar una preferencia."""
    import memoria
    if accion == "preferencia" and clave and valor:
        memoria.guardar_preferencia(clave, valor)
        return {"guardado": {clave: valor}}
    return {"incidentes": memoria.ultimos_incidentes(5),
            "repetidos_30_dias": memoria.causas_repetidas(30),
            "preferencias": memoria.preferencias()}


# ---------------------------------------------------------------- acciones (pasan por la Guardia)

def cerrar_proceso(pid: int) -> dict:
    """Cierra un programa del usuario por PID (nunca de Windows, del antivirus ni del propio agente).

    Lo que no se haya guardado en ese programa se pierde: por eso siempre pide permiso.
    """
    try:
        p = psutil.Process(int(pid))
    except psutil.NoSuchProcess:
        return {"ok": False, "error": "ese proceso ya no existe"}
    ok, motivo = es_cerrable(p)  # segunda validación, por si alguien salta la Guardia
    if not ok:
        return {"ok": False, "error": motivo}
    raiz = _raiz_programa(p)  # una pestaña suelta de un navegador -> el navegador completo
    if raiz.pid != p.pid:
        ok, motivo = es_cerrable(raiz)
        if not ok:
            return {"ok": False, "error": motivo}
        p = raiz
    yo = psutil.Process()
    try:
        intocables = {yo.pid} | {x.pid for x in yo.parents()}
    except psutil.Error:
        intocables = {yo.pid}
    nombre, exe = p.name(), p.exe()
    creado = p.create_time()
    # quién más corre con el mismo ejecutable ANTES de cerrar (para saber si luego se relanza)
    previos = []
    for q in psutil.process_iter(["exe"]):
        try:
            if q.info["exe"] and os.path.normcase(q.info["exe"]) == os.path.normcase(exe):
                previos.append(q.pid)
        except (OSError, ValueError):
            pass
    try:
        for hijo in p.children(recursive=True):
            try:
                if hijo.pid in intocables or hijo.name().lower() in config.LISTA_NEGRA:
                    continue  # nunca el agente ni algo de Windows, aunque cuelgue de ese programa
                hijo.kill()
            except psutil.Error:
                pass
        p.terminate()
        try:
            p.wait(3)
        except psutil.TimeoutExpired:
            p.kill()
            try:
                p.wait(2)
            except psutil.TimeoutExpired:
                pass
    except psutil.NoSuchProcess:
        pass
    except psutil.AccessDenied:
        return {"ok": False, "error": f"Windows no me dejó cerrar «{nombre_amable(nombre)}»", "nombre": nombre}
    return {"ok": True, "nombre": nombre, "pid": p.pid, "exe": exe, "creado": creado,
            "pids_previos": previos}


def ajustar_audio(volumen: int | None = None, silenciado: bool | None = None) -> dict:
    """Cambia volumen (0-100) o silencio, y guarda el estado previo para deshacer.

    Con silenciado=False quita el silencio del volumen maestro Y de cada aplicación
    silenciada en el mezclador (por ejemplo la música), menos el propio agente.
    """
    global _audio_previo
    antes = _estado_audio()
    previas = apps_silenciadas()  # con pid, solo para poder deshacer
    fijar_audio(volumen=volumen, silenciado=silenciado)
    if silenciado is False:
        quitar_silencio_apps()
    _audio_previo = {**antes, "apps_pids": [a["pid"] for a in previas]}
    return {"ok": True, "antes": antes, "ahora": _estado_audio()}


def limpiar_temporales(carpeta: str = "demo", dias_minimos: int = 0, max_archivos: int = 500) -> dict:
    """Manda a la Papelera (nunca borra) archivos de una carpeta de temporales permitida."""
    from send2trash import send2trash

    if carpeta not in config.CARPETAS_TEMP:
        return {"ok": False, "error": f"la carpeta «{carpeta}» no está en la lista permitida"}
    raiz = config.CARPETAS_TEMP[carpeta]
    if carpeta == "usuario":
        dias_minimos = max(dias_minimos, 2)  # nada recién creado (puede estar en uso)
    limite = time.time() - dias_minimos * 86400
    movidos, mb = 0, 0.0
    for f in raiz.glob("*"):
        if movidos >= max_archivos:
            break
        try:
            if f.is_file() and f.stat().st_mtime <= limite:
                tam = f.stat().st_size
                send2trash(str(f))
                movidos += 1
                mb += tam / 2**20
        except OSError:
            continue  # en uso o sin permiso: se salta
    return {"ok": True, "carpeta": str(raiz), "archivos_a_papelera": movidos, "mb_liberados": round(mb)}


def ajustar_brillo(nivel: int) -> dict:
    """Cambia el brillo de la pantalla (10-100) y guarda el valor anterior para deshacer."""
    global _brillo_previo
    nivel = int(nivel)
    if not (config.BRILLO_MINIMO <= nivel <= 100):
        return {"ok": False, "error": f"el brillo debe estar entre {config.BRILLO_MINIMO} y 100"}
    antes = _leer_brillo()
    _en_hilo_brillo(_fijar_brillo_directo, nivel)
    _brillo_previo = antes
    time.sleep(0.4)
    return {"ok": True, "antes": antes, "ahora": _leer_brillo(), "pedido": nivel}


def reparar_dns() -> dict:
    """Limpia la memoria de direcciones de internet (caché DNS) con la API de Windows y vuelve a medir."""
    import ctypes
    antes = revisar_red()
    limpio = bool(ctypes.windll.dnsapi.DnsFlushResolverCache())
    if not limpio:
        return {"ok": False, "error": "Windows no dejó limpiar la memoria de direcciones", "antes": antes}
    time.sleep(0.5)
    return {"ok": True, "antes": antes, "ahora": revisar_red()}


def _captura_png(ruta: Path) -> tuple[int, int]:
    """Copia la pantalla completa con GDI (user32/gdi32) y la guarda como PNG (zlib, sin librerías)."""
    import ctypes
    import struct
    import zlib
    from ctypes import wintypes
    u, g = ctypes.windll.user32, ctypes.windll.gdi32
    for f in (u.GetDC, g.CreateCompatibleDC, g.CreateCompatibleBitmap, g.SelectObject):
        f.restype = ctypes.c_void_p
    u.GetDC.argtypes = [ctypes.c_void_p]
    u.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    g.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
    g.CreateCompatibleBitmap.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
    g.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    g.BitBlt.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                         ctypes.c_void_p, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
    g.GetDIBits.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT, wintypes.UINT,
                            ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
    g.DeleteObject.argtypes = [ctypes.c_void_p]
    g.DeleteDC.argtypes = [ctypes.c_void_p]
    # solo este hilo ve los píxeles reales (sin escalar por DPI); se restaura al final
    previo = None
    try:
        u.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        u.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        previo = u.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
    except AttributeError:
        pass
    try:
        x, y = u.GetSystemMetrics(76), u.GetSystemMetrics(77)  # escritorio virtual (todas las pantallas)
        w, h = u.GetSystemMetrics(78), u.GetSystemMetrics(79)
        pantalla = u.GetDC(None)
        memdc = g.CreateCompatibleDC(pantalla)
        bmp = g.CreateCompatibleBitmap(pantalla, w, h)
        viejo = g.SelectObject(memdc, bmp)
        g.BitBlt(memdc, 0, 0, w, h, pantalla, x, y, 0x00CC0020 | 0x40000000)  # SRCCOPY | CAPTUREBLT

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                        ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                        ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                        ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]
        bih = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(w * h * 4)
        g.GetDIBits(memdc, bmp, 0, h, buf, ctypes.byref(bih), 0)
        g.SelectObject(memdc, viejo)
        g.DeleteObject(bmp)
        g.DeleteDC(memdc)
        u.ReleaseDC(None, pantalla)
    finally:
        if previo:
            u.SetThreadDpiAwarenessContext(ctypes.c_void_p(previo))
    datos = bytearray(buf.raw)  # BGRA -> RGBA opaco
    datos[0::4], datos[2::4] = datos[2::4], datos[0::4]
    datos[3::4] = b"\xff" * (w * h)
    fila = w * 4
    crudo = b"".join(b"\x00" + bytes(datos[i * fila:(i + 1) * fila]) for i in range(h))

    def trozo(tipo: bytes, contenido: bytes) -> bytes:
        return (struct.pack(">I", len(contenido)) + tipo + contenido
                + struct.pack(">I", zlib.crc32(tipo + contenido) & 0xFFFFFFFF))
    png = (b"\x89PNG\r\n\x1a\n" + trozo(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
           + trozo(b"IDAT", zlib.compress(crudo, 6)) + trozo(b"IEND", b""))
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_bytes(png)
    return w, h


def tomar_captura() -> dict:
    """Guarda una captura de toda la pantalla en Imágenes\\Capturas Primo (PNG)."""
    from datetime import datetime
    ruta = config.CARPETA_CAPTURAS / f"captura_{datetime.now():%Y%m%d_%H%M%S}.png"
    w, h = _captura_png(ruta)
    return {"ok": True, "archivo": str(ruta), "kb": round(ruta.stat().st_size / 1024),
            "ancho": w, "alto": h}


def avisar_al_primo(mensaje: str) -> dict:
    """Deja una nota para el primo (panel y, si está configurado, Telegram)."""
    import memoria
    memoria.guardar_aviso(mensaje)
    enviado = False
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if token and chat:
        try:
            import json
            import urllib.request
            datos = json.dumps({"chat_id": chat, "text": f"Primo Técnico: {mensaje}"}).encode()
            req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=datos,
                                         headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=5)
            enviado = True
        except Exception:
            pass
    return {"ok": True, "guardado": True, "telegram": enviado}


# ---------------------------------------------------------------- terminal con correa (ejecutar_comando)
# Corre UNA línea de PowerShell. Quién decide si se puede es la Guardia (guardia.clasificar_comando);
# aquí se vuelve a revisar por si alguien llama directo. El comando del usuario va dentro de un
# script NUESTRO (-EncodedCommand) que fija la codificación y separa salida, errores y código.

import base64 as _b64
import re as _re
import subprocess as _sp
import threading as _hilos
import uuid as _uuid

_SIN_VENTANA = 0x08000000  # CREATE_NO_WINDOW
LIMITE_COMANDO_S = 120
LIMITE_LARGO_S = 1800      # solo sfc /scannow, DISM /RestoreHealth, chkdsk /scan
MAX_SALIDA = 4000
_LARGOS = _re.compile(r"\bsfc(?:\.exe)?\s+/scannow\b|\bdism(?:\.exe)?\b.*/(?:restorehealth|scanhealth)\b"
                      r"|\bchkdsk(?:\.exe)?\b.*\s/scan\b", _re.I)
_NECESITA_ADMIN = _re.compile(
    r"acceso denegado|access is denied|access denied|permissiondenied|unauthorizedaccess|requiere elevaci"
    r"|requires elevation|operaci[oó]n solicitada requiere|requested operation requires|privilegios de administrador"
    r"|administrator privileges|ejecutar como administrador|run as administrator|no se puede abrir el servicio"
    r"|cannot open .{0,60}service|se necesitan permisos de administrador|administrative privileges", _re.I)
_candado_bitacora = _hilos.Lock()

_ENVOLTURA = r"""$ProgressPreference = 'SilentlyContinue'
$__oem = [Text.Encoding]::GetEncoding([Globalization.CultureInfo]::CurrentCulture.TextInfo.OEMCodePage)
[Console]::OutputEncoding = $__oem
$global:__fallos = 0
$global:__errores = New-Object System.Collections.Generic.List[string]
$global:LASTEXITCODE = $null
$__codigo = 0
$__salida = ''
try {
  $__salida = & {
%COMANDO%
  } 2>&1 | ForEach-Object { if ($_ -is [System.Management.Automation.ErrorRecord]) { $global:__fallos++; $global:__errores.Add($_.ToString()) } else { $_ } } | Out-String -Width 160
} catch { $global:__errores.Add($_.ToString()); $__codigo = 1 }
if ($__codigo -eq 0) {
  if ($null -ne $global:LASTEXITCODE -and $global:LASTEXITCODE -ne 0 -and -not ($global:LASTEXITCODE -eq -1 -and $global:__fallos -eq 0 -and $__salida)) { $__codigo = $global:LASTEXITCODE }
  elseif ($global:__fallos -gt 0 -and $null -eq $global:LASTEXITCODE) { $__codigo = 1 }
}
%SALIDA%
exit $__codigo
"""
_SALIDA_NORMAL = r"""[Console]::OutputEncoding = [Text.Encoding]::UTF8
[Console]::Out.Write([string]$__salida)
if ($global:__errores.Count) { [Console]::Error.Write(($global:__errores -join [Environment]::NewLine)) }"""
_SALIDA_ARCHIVO = r"""$__utf8 = New-Object System.Text.UTF8Encoding($false)
[IO.File]::WriteAllText('%OUT%', [string]$__salida, $__utf8)
[IO.File]::WriteAllText('%ERR%', ($global:__errores -join [Environment]::NewLine), $__utf8)"""


def _script(comando: str, out: str | None = None, err: str | None = None) -> str:
    """Script de PowerShell que envuelve el comando y lo codifica para -EncodedCommand (UTF-16LE)."""
    if out:
        salida = _SALIDA_ARCHIVO.replace("%OUT%", out.replace("'", "''")).replace("%ERR%", err.replace("'", "''"))
    else:
        salida = _SALIDA_NORMAL
    texto = _ENVOLTURA.replace("%SALIDA%", salida).replace("%COMANDO%", comando)
    return _b64.b64encode(texto.encode("utf-16-le")).decode()


def _powershell_exe() -> str:
    raiz = os.environ.get("SystemRoot", r"C:\Windows")
    ruta = Path(raiz) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    return str(ruta) if ruta.exists() else "powershell.exe"


def _codigo_con_signo(c: int) -> int:
    return c - 2**32 if c >= 2**31 else c


def _limpiar(texto: str) -> str:
    """Quita ceros (sfc escribe en UTF-16), el formato CLIXML de PowerShell y espacios de sobra."""
    texto = (texto or "").replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    if texto.lstrip().startswith("#< CLIXML"):
        partes = _re.findall(r'<S S="Error">(.*?)</S>', texto, _re.S)
        texto = "".join(partes).replace("_x000D__x000A_", "\n").replace("&lt;", "<").replace("&gt;", ">") \
            .replace("&amp;", "&").replace("&quot;", '"').replace("&apos;", "'")
    texto = _re.sub(r"\n{3,}", "\n\n", texto)
    return texto.strip()


def _recortar(texto: str, maximo: int = MAX_SALIDA) -> str:
    """Si es muy largo deja el principio y el final (ahí suele estar lo importante)."""
    if len(texto) <= maximo:
        return texto
    mitad = maximo // 2
    return texto[:mitad] + f"\n… (recorté {len(texto) - maximo} letras) …\n" + texto[-mitad:]


def _correr_powershell(comando: str, limite: float = LIMITE_COMANDO_S) -> dict:
    """Corre el comando sin ventana, en %TEMP%, y devuelve {codigo, salida, error, tiempo_agotado}."""
    carpeta = os.environ.get("TEMP") or str(Path.home())
    p = _sp.Popen([_powershell_exe(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                   "-EncodedCommand", _script(comando)], stdout=_sp.PIPE, stderr=_sp.PIPE, stdin=_sp.DEVNULL,
                  cwd=carpeta, creationflags=_SIN_VENTANA)
    agotado = False
    try:
        out, err = p.communicate(timeout=limite)
    except _sp.TimeoutExpired:
        agotado = True
        try:  # se detiene SOLO lo que este comando abrió (el powershell y sus hijos)
            hijos = psutil.Process(p.pid).children(recursive=True)
        except psutil.Error:
            hijos = []
        for h in hijos:
            try:
                h.kill()
            except psutil.Error:
                pass
        p.kill()
        try:
            out, err = p.communicate(timeout=5)
        except _sp.TimeoutExpired:
            out, err = b"", b""
    return {"codigo": _codigo_con_signo(p.returncode if p.returncode is not None else 1),
            "salida": out.decode("utf-8", "replace"), "error": err.decode("utf-8", "replace"),
            "tiempo_agotado": agotado, "cancelado": False}


def _limpiar_salidas_viejas(carpeta: Path, horas: float = 2.0) -> None:
    """Borra salidas de comandos de administrador que quedaron de antes (p. ej. si uno tardó demasiado)."""
    limite = time.time() - horas * 3600
    for patron in ("salida_*.txt", "error_*.txt"):
        for ruta in carpeta.glob(patron):
            try:
                if ruta.stat().st_mtime < limite:
                    ruta.unlink()
            except OSError:
                pass


def _correr_elevado(comando: str, limite: float = LIMITE_COMANDO_S) -> dict:
    """Corre el comando como administrador: Windows muestra su propio aviso (UAC), que es el segundo «sí».

    Usa ShellExecuteEx con el verbo «runas»; la salida se guarda en %TEMP%\\PrimoTecnico y se borra al leerla.
    Si la persona cancela el aviso, Windows devuelve el error 1223 y no se ejecuta nada.
    """
    import ctypes
    from ctypes import wintypes
    carpeta = Path(os.environ.get("TEMP") or Path.home()) / "PrimoTecnico"
    carpeta.mkdir(parents=True, exist_ok=True)
    _limpiar_salidas_viejas(carpeta)
    marca = _uuid.uuid4().hex
    out, err = carpeta / f"salida_{marca}.txt", carpeta / f"error_{marca}.txt"

    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                    ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                    ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                    ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                    ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]

    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x00000040 | 0x00000400  # SEE_MASK_NOCLOSEPROCESS | SEE_MASK_FLAG_NO_UI
    info.lpVerb = "runas"
    info.lpFile = _powershell_exe()
    info.lpParameters = ("-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -EncodedCommand "
                         + _script(comando, str(out), str(err)))
    info.lpDirectory = str(carpeta)
    info.nShow = 0  # SW_HIDE
    shell32, kernel32 = ctypes.windll.shell32, ctypes.windll.kernel32
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(SHELLEXECUTEINFOW)]
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        error = ctypes.GetLastError()
        return {"codigo": 1223 if error == 1223 else error or 1, "salida": "",
                "error": "" if error == 1223 else f"Windows no pudo abrir la ventana de administrador (error {error})",
                "cancelado": error == 1223, "tiempo_agotado": False}
    agotado = False
    codigo = wintypes.DWORD(1)
    try:
        if kernel32.WaitForSingleObject(info.hProcess, int(limite * 1000)) == 0x102:  # WAIT_TIMEOUT
            agotado = True  # un proceso de administrador no se puede detener desde aquí: se reporta
        kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(codigo))
    finally:
        kernel32.CloseHandle(info.hProcess)
    salida = error_txt = ""
    for ruta in (out, err):
        try:
            texto = ruta.read_text(encoding="utf-8-sig", errors="replace")
            if ruta == out:
                salida = texto
            else:
                error_txt = texto
            ruta.unlink()
        except OSError:
            pass
    return {"codigo": _codigo_con_signo(codigo.value), "salida": salida, "error": error_txt,
            "cancelado": False, "tiempo_agotado": agotado}


_RUN_HKCU = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _respaldar_arranque(comando: str) -> dict | None:
    """Antes de quitar un programa del arranque (HKCU\\...\\Run) guarda su valor para poder regresarlo."""
    t = comando.lower()
    if "remove-itemproperty" not in t and not _re.search(r"\brp\b", t):
        return None
    if not _re.search(r"hkcu:?\\software\\microsoft\\windows\\currentversion\\run\b", t):
        return None
    m = _re.search(r"-name\s+(?:'((?:[^']|'')*)'|\"([^\"]*)\"|(\S+))", comando, _re.I)
    if not m:
        return None
    nombre = (m.group(1) or "").replace("''", "'") if m.group(1) is not None else (m.group(2) or m.group(3) or "")
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_HKCU) as k:
            valor, tipo = winreg.QueryValueEx(k, nombre)
        return {"clave": "HKCU\\" + _RUN_HKCU, "nombre": nombre, "valor": valor, "tipo": tipo}
    except OSError:
        return {"clave": "HKCU\\" + _RUN_HKCU, "nombre": nombre, "valor": None}


def _bitacora_comando(evento: dict) -> None:
    import json
    evento = {"tipo": "comando", **evento, "ts": round(time.time(), 2)}
    with _candado_bitacora:
        try:
            with open(config.BITACORA, "a", encoding="utf-8") as f:
                f.write(json.dumps(evento, ensure_ascii=False, default=str) + "\n")
        except OSError:
            pass


def ejecutar_comando(comando: str, motivo: str = "", administrador: bool = False, comprobar: str | None = None,
                     limite_segundos: float | None = None) -> dict:
    """Corre UNA línea de PowerShell (la Guardia ya decidió). Devuelve
    {ok, codigo, salida, error, segundos, administrador, comando} y, si aplica,
    necesita_admin / cancelado / tiempo_agotado / respaldo.
    """
    import guardia
    d = guardia.clasificar_comando(comando)  # segunda revisión, por si alguien se salta la Guardia
    if d.decision == "bloqueado":
        res = {"ok": False, "codigo": None, "salida": "", "error": f"la Guardia no lo deja: {d.motivo}",
               "segundos": 0.0, "administrador": bool(administrador), "comando": comando, "bloqueado": True}
        _bitacora_comando({"comando": comando, "clasificacion": "bloqueado", "administrador": bool(administrador),
                           "codigo": None, "ejecutado": False, "motivo": d.motivo})
        return res
    limite = limite_segundos or (LIMITE_LARGO_S if _LARGOS.search(comando) else LIMITE_COMANDO_S)
    limite = max(1.0, min(float(limite), LIMITE_LARGO_S))
    respaldo = _respaldar_arranque(comando)
    if respaldo:
        _bitacora_comando({"subtipo": "respaldo_registro", **respaldo, "comando": comando})
    t0 = time.perf_counter()
    r = _correr_elevado(comando, limite) if administrador else _correr_powershell(comando, limite)
    segundos = round(time.perf_counter() - t0, 2)
    salida, error = _recortar(_limpiar(r.get("salida", ""))), _recortar(_limpiar(r.get("error", "")), 1500)
    codigo = r.get("codigo")
    res = {"ok": codigo == 0 and not r.get("cancelado") and not r.get("tiempo_agotado"), "codigo": codigo,
           "salida": salida, "error": error, "segundos": segundos, "administrador": bool(administrador),
           "comando": comando, "clasificacion": d.decision}
    if r.get("cancelado"):
        res.update(cancelado=True, error="Cancelaste el permiso de administrador; no hice nada")
    if r.get("tiempo_agotado"):
        res.update(tiempo_agotado=True, error=(f"El comando tardó más de {limite:.0f} s y lo detuve. " + error).strip())
    if not res["ok"] and not administrador and not r.get("cancelado") and not r.get("tiempo_agotado") and (
            codigo in (5, 740) or _NECESITA_ADMIN.search(error + "\n" + salida)):
        res["necesita_admin"] = True
    if respaldo:
        res["respaldo"] = respaldo
    _bitacora_comando({"comando": comando, "motivo": motivo, "clasificacion": d.decision,
                       "administrador": bool(administrador), "codigo": codigo, "ok": res["ok"], "segundos": segundos,
                       "salida": _recortar(salida, 1500), "error": _recortar(res["error"], 600),
                       **({k: True for k in ("cancelado", "tiempo_agotado", "necesita_admin") if res.get(k)})})
    return res


# ---------------------------------------------------------------- registro

def _p(tipo, desc, **extra):
    return {"type": tipo, "description": desc, **extra}


HERRAMIENTAS: dict[str, dict] = {
    "diagnosticar_rendimiento": {
        "fn": diagnosticar_rendimiento, "nivel": "lectura",
        "descripcion": "Mide CPU total, RAM, los 5 procesos que más consumen (nombre, PID, % de CPU, RAM y si se puede cerrar), los 3 que más memoria usan (mas_ram) y los programas cuya ventana dice «No responde» (no_responden, con PID y cerrable). Úsala cuando la compu está lenta o un programa se trabó o se congeló.",
        "parametros": {},
    },
    "revisar_audio": {
        "fn": revisar_audio, "nivel": "lectura",
        "descripcion": "Lee el dispositivo de salida de audio, el volumen maestro (0-100), si está silenciado y qué aplicaciones están silenciadas en el mezclador (apps_silenciadas, por ejemplo el reproductor de música).",
        "parametros": {},
    },
    "revisar_disco": {
        "fn": revisar_disco, "nivel": "lectura",
        "descripcion": "Espacio libre en C: y tamaño de las carpetas de temporales permitidas ('demo' y 'usuario').",
        "parametros": {},
    },
    "revisar_red": {
        "fn": revisar_red, "nivel": "lectura",
        "descripcion": "Revisa si hay adaptador de red activo, si hay internet (con latencia) y si funciona la resolución de nombres.",
        "parametros": {},
    },
    "buscar_ficha": {
        "fn": buscar_ficha, "nivel": "lectura",
        "descripcion": "Busca en las fichas de soporte (RAG) las 3 más relevantes para una duda; cada una trae id (Fxx) para citarla.",
        "parametros": {"consulta": _p("string", "La duda del usuario en sus palabras.")},
        "requeridos": ["consulta"],
    },
    "historial_equipo": {
        "fn": historial_equipo, "nivel": "memoria",
        "descripcion": "Lee los incidentes anteriores de esta computadora, las causas que se repiten y las preferencias del usuario; o guarda una preferencia.",
        "parametros": {"accion": _p("string", "'leer' (por defecto) o 'preferencia'.", enum=["leer", "preferencia"]),
                       "clave": _p("string", "Nombre de la preferencia (solo con accion='preferencia')."),
                       "valor": _p("string", "Valor de la preferencia.")},
    },
    "cerrar_proceso": {
        "fn": cerrar_proceso, "nivel": "irreversible",
        "descripcion": "Cierra un programa del usuario por su PID (sale en diagnosticar_rendimiento: procesos_top o no_responden) y solo si dice cerrable=true. Sirve para un programa trabado («No responde») o uno que se come el procesador. Nunca cierra partes de Windows, el antivirus ni a Primo Técnico. Lo que no esté guardado en ese programa se pierde. No se ejecuta hasta que el usuario dé permiso.",
        "parametros": {"pid": _p("integer", "PID del proceso a cerrar.")},
        "requeridos": ["pid"],
    },
    "ajustar_audio": {
        "fn": ajustar_audio, "nivel": "reversible",
        "descripcion": "Cambia el volumen maestro (0-100) y/o quita o pone el silencio. Con silenciado=false quita el silencio del volumen maestro y de las aplicaciones silenciadas (por ejemplo la música). No se ejecuta hasta que el usuario dé permiso.",
        "parametros": {"volumen": _p("integer", "Volumen nuevo, 0 a 100."),
                       "silenciado": _p("boolean", "false para quitar el silencio (también a la música).")},
    },
    "limpiar_temporales": {
        "fn": limpiar_temporales, "nivel": "reversible",
        "descripcion": "Manda a la Papelera (no borra) los archivos de una carpeta de temporales permitida: 'demo' o 'usuario'. No se ejecuta hasta que el usuario dé permiso.",
        "parametros": {"carpeta": _p("string", "'demo' o 'usuario'.", enum=["demo", "usuario"])},
        "requeridos": ["carpeta"],
    },
    "revisar_pantalla": {
        "fn": revisar_pantalla, "nivel": "lectura",
        "descripcion": "Lee el brillo actual de la pantalla (0-100) y si se puede ajustar desde aquí (ajustable). Úsala cuando la persona dice que no ve bien, que la pantalla está muy oscura o que no se ve nada.",
        "parametros": {},
    },
    "ajustar_brillo": {
        "fn": ajustar_brillo, "nivel": "reversible",
        "descripcion": "Cambia el brillo de la pantalla a un nivel de 10 a 100 (recomendado 80 si está oscura). Guarda el valor anterior para deshacer. No se ejecuta hasta que el usuario dé permiso.",
        "parametros": {"nivel": _p("integer", "Brillo nuevo, de 10 a 100.")},
        "requeridos": ["nivel"],
    },
    "reparar_dns": {
        "fn": reparar_dns, "nivel": "reversible",
        "descripcion": "Limpia la memoria de direcciones de internet de Windows (caché DNS) y vuelve a medir la conexión. Sirve cuando hay red pero las páginas no abren o no se resuelven nombres. No arregla un módem apagado. No se ejecuta hasta que el usuario dé permiso.",
        "parametros": {},
    },
    "abrir_configuracion": {
        "fn": abrir_configuracion, "nivel": "lectura",
        "descripcion": "Abre en la pantalla una página de la Configuración de Windows para que la persona haga ahí un ajuste que ninguna herramienta puede hacer (por ejemplo encender el Wi-Fi, agregar una impresora o dar permiso a la cámara). Solo páginas de la lista: sonido, pantalla, wifi, red, bluetooth, impresoras, actualizaciones, almacenamiento, camara, microfono, texto (tamaño de letra), energia, apps, inicio (programas que arrancan solos).",
        "parametros": {"pagina": _p("string", "Página a abrir.", enum=list(config.PAGINAS_CONFIG))},
        "requeridos": ["pagina"],
    },
    "tomar_captura": {
        "fn": tomar_captura, "nivel": "reversible",
        "descripcion": "Toma una captura de toda la pantalla y la guarda como imagen en la carpeta Imágenes > Capturas Primo (por ejemplo para mandársela al primo). No se ejecuta hasta que el usuario dé permiso.",
        "parametros": {},
    },
    "ejecutar_comando": {
        "fn": ejecutar_comando, "nivel": "comando",
        "descripcion": ("Ejecuta UNA línea de PowerShell en esta computadora. Úsala para diagnosticar lo que las otras herramientas no cubren "
                        "(batería: Get-CimInstance Win32_Battery; programas que arrancan solos: Get-CimInstance Win32_StartupCommand; "
                        "impresoras: Get-Printer, Get-PrintJob; dispositivos con problemas: Get-PnpDevice -Status Error; "
                        "errores recientes: Get-WinEvent -FilterHashtable @{LogName='System';Level=2} -MaxEvents 20; "
                        "actualizaciones: Get-HotFix) y para arreglos reales de uno en uno. La Guardia decide en código: "
                        "los comandos de solo lectura de su lista blanca corren solos; los que cambian algo esperan el «sí» "
                        "de la persona (que ve el comando exacto); los peligrosos se bloquean aunque digan que sí. "
                        "Usa sc.exe (no «sc», que en PowerShell es Set-Content). No abras otra consola ni ejecutes scripts."),
        "parametros": {
            "comando": _p("string", "Una sola línea de PowerShell (máximo 1000 letras, sin saltos de línea)."),
            "motivo": _p("string", "Para qué es, en palabras sencillas para la persona (por ejemplo «Reiniciar la cola de impresión»)."),
            "administrador": _p("boolean", "true solo si de verdad necesita permisos de administrador (Windows le pedirá permiso a la persona)."),
            "comprobar": _p("string", "Opcional: un comando de SOLO LECTURA para comprobar antes y después si sirvió."),
        },
        "requeridos": ["comando", "motivo"],
    },
    "avisar_al_primo": {
        "fn": avisar_al_primo, "nivel": "irreversible",
        "descripcion": "Deja una nota para el primo de Sistemas cuando un problema se repite o no se puede resolver. No se ejecuta hasta que el usuario dé permiso.",
        "parametros": {"mensaje": _p("string", "Nota breve para el primo.")},
        "requeridos": ["mensaje"],
    },
}


def ejecutar(nombre: str, args: dict | None = None) -> dict:
    """Ejecuta una herramienta del registro (la Guardia ya decidió antes)."""
    h = HERRAMIENTAS[nombre]
    args = {k: v for k, v in (args or {}).items() if k in h["parametros"] and v is not None}
    try:
        return h["fn"](**args)
    except Exception as e:  # una herramienta nunca tumba al agente
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


if __name__ == "__main__":
    import json
    for n in ["diagnosticar_rendimiento", "revisar_audio", "revisar_disco", "revisar_red"]:
        t = time.time()
        print(n, json.dumps(ejecutar(n), ensure_ascii=False)[:400], f"({time.time() - t:.1f} s)")
