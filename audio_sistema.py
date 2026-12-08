"""Lectura y ajuste del audio de Windows con pycaw.

- Volumen maestro: leer_audio / fijar_audio.
- Sesiones de audio de cada aplicación (como el mezclador de volumen de Windows):
  leer_apps, apps_silenciadas, silenciar_apps / quitar_silencio_apps.
  Así se puede silenciar SOLO la música y la voz del Primo se sigue oyendo.

Funciona con las versiones nuevas de pycaw (propiedad EndpointVolume) y con las
anteriores (Activate + cast).
"""
import os
from ctypes import POINTER, cast

# Nombres que se pueden decir en voz alta (sin rutas ni ".exe").
NOMBRES_APPS = {
    "pythonw.exe": "reproductor de música",
    "spotify.exe": "Spotify",
    "brave.exe": "Brave",
    "chrome.exe": "Chrome",
    "msedge.exe": "Edge",
    "firefox.exe": "Firefox",
    "vlc.exe": "VLC",
    "wmplayer.exe": "Reproductor de Windows Media",
    "microsoft.media.player.exe": "Reproductor multimedia",
}


def _com() -> None:
    try:  # COM se inicializa por hilo (el agente diagnostica en hilos paralelos)
        import comtypes
        comtypes.CoInitialize()
    except OSError:
        pass


def _endpoint():
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

    _com()

    altavoces = AudioUtilities.GetSpeakers()
    ev = getattr(altavoces, "EndpointVolume", None)
    if ev is not None:
        return ev
    from comtypes import CLSCTX_ALL

    interfaz = altavoces.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    return cast(interfaz, POINTER(IAudioEndpointVolume))


def leer_audio() -> dict:
    """Devuelve el volumen maestro (0-100), si está silenciado y el dispositivo."""
    from pycaw.pycaw import AudioUtilities

    ev = _endpoint()
    nombre = None
    try:
        nombre = AudioUtilities.GetSpeakers().FriendlyName
    except Exception:
        pass
    return {
        "volumen": round(ev.GetMasterVolumeLevelScalar() * 100),
        "silenciado": bool(ev.GetMute()),
        "dispositivo": nombre,
    }


def fijar_audio(volumen: int | None = None, silenciado: bool | None = None) -> dict:
    """Ajusta volumen (0-100) y/o silencio, y devuelve el estado resultante."""
    ev = _endpoint()
    if volumen is not None:
        volumen = max(0, min(100, int(volumen)))
        ev.SetMasterVolumeLevelScalar(volumen / 100, None)
    if silenciado is not None:
        ev.SetMute(1 if silenciado else 0, None)
    return leer_audio()


# ---------------------------------------------------------------- audio por aplicación

def nombre_app(nombre_exe: str) -> str:
    """«pythonw.exe» -> «reproductor de música»; «foo_bar.exe» -> «foo bar»."""
    conocido = NOMBRES_APPS.get((nombre_exe or "").lower())
    if conocido:
        return conocido
    base = nombre_exe[:-4] if nombre_exe.lower().endswith(".exe") else nombre_exe
    return base.replace("_", " ").replace("-", " ").strip()


def _sesiones() -> list[tuple[int, str, object]]:
    """(pid, nombre del ejecutable, SimpleAudioVolume) de cada sesión de una aplicación.

    Se saltan los sonidos del sistema (sin proceso) y las sesiones de procesos que
    ya terminaron.
    """
    from pycaw.pycaw import AudioUtilities

    _com()
    salida = []
    for s in AudioUtilities.GetAllSessions():
        try:
            pid = s.ProcessId
            proc = s.Process
            if not pid or proc is None:
                continue
            salida.append((pid, proc.name(), s.SimpleAudioVolume))
        except Exception:  # proceso que ya cerró, sesión de varios procesos, etc.
            continue
    return salida


def leer_apps() -> list[dict]:
    """Aplicaciones con sesión de audio: pid, ejecutable, si está silenciada y su volumen."""
    apps = []
    for pid, exe, vol in _sesiones():
        try:
            apps.append({"pid": pid, "exe": exe, "nombre": nombre_app(exe),
                         "silenciada": bool(vol.GetMute()),
                         "volumen": round(vol.GetMasterVolume() * 100)})
        except Exception:
            continue
    return apps


def apps_silenciadas(excluir_propio: bool = True) -> list[dict]:
    """Aplicaciones silenciadas en el mezclador (sin contar al propio agente)."""
    propio = os.getpid()
    return [a for a in leer_apps() if a["silenciada"] and not (excluir_propio and a["pid"] == propio)]


def _fijar_silencio_apps(silenciada: bool, pids=None, excluir_propio: bool = True) -> list[dict]:
    propio = os.getpid()
    cambiadas = []
    for pid, exe, vol in _sesiones():
        if excluir_propio and pid == propio:
            continue
        if pids is not None and pid not in pids:
            continue
        try:
            if bool(vol.GetMute()) != silenciada:
                vol.SetMute(1 if silenciada else 0, None)
                cambiadas.append({"pid": pid, "exe": exe, "nombre": nombre_app(exe)})
        except Exception:
            continue
    return cambiadas


def silenciar_apps(pids) -> list[dict]:
    """Silencia SOLO las sesiones de esos procesos. Devuelve las que cambió."""
    return _fijar_silencio_apps(True, pids=set(pids))


def quitar_silencio_apps(pids=None) -> list[dict]:
    """Quita el silencio a esas sesiones (o a todas, menos el agente). Devuelve las que cambió."""
    return _fijar_silencio_apps(False, pids=set(pids) if pids is not None else None)


if __name__ == "__main__":
    print(leer_audio())
    for a in leer_apps():
        print(a)
