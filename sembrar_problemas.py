"""Prepara la demo: siembra en la laptop las fallas que Primo Técnico va a resolver.

1. Un programa glotón (C:\\PrimoDemo\\bin\\actualizador_falso.exe) que se come el CPU y la RAM.
2. Música de fondo en bucle con SOLO la música silenciada ("ya no se oye"), como
   cuando se silencia una aplicación en el mezclador de volumen. El volumen maestro
   queda con sonido para que la voz del Primo se siga oyendo.
3. Una carpeta de temporales llena de basura (C:\\PrimoDemo\\Temp).

Guarda los PID y el estado previo en C:\\PrimoDemo\\sembrado.json para que
restaurar.py deje todo como estaba y para que la Guardia sepa qué procesos se
pueden cerrar.

Uso:
    python sembrar_problemas.py              # todo
    python sembrar_problemas.py --sin-audio  # si el audio del proyector da problemas
    python sembrar_problemas.py --mb 500     # memoria que reserva el glotón
"""
import argparse
import json
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import psutil

import config
from audio_sistema import fijar_audio, leer_audio, leer_apps, silenciar_apps

AQUI = Path(__file__).resolve().parent
SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def sembrar_gloton(mb: int) -> dict:
    node = shutil.which("node")
    if not node:
        sys.exit("No encontré node.exe en el PATH; instálalo o agrégalo al PATH.")
    config.DEMO_BIN.mkdir(parents=True, exist_ok=True)
    exe = config.DEMO_BIN / "actualizador_falso.exe"
    js = config.DEMO_BIN / "gloton.js"
    if not exe.exists():
        shutil.copy2(node, exe)
    shutil.copy2(AQUI / "demo" / "gloton.js", js)
    p = subprocess.Popen([str(exe), str(js), str(mb)], creationflags=SIN_VENTANA)
    sin_ecoqos(p.pid)
    return {"pid": p.pid, "exe": str(exe)}


def sin_ecoqos(pid: int) -> bool:
    """Pide a Windows 11 que no frene este proceso (EcoQoS / núcleos de eficiencia).

    Usa SetProcessInformation(ProcessPowerThrottling) con la velocidad de ejecución
    fuera del control de ahorro. Sin esto, un proceso en segundo plano sin ventana
    se queda en los núcleos de eficiencia y el «glotón» apenas se nota.
    """
    import ctypes
    from ctypes import wintypes

    class ESTADO(ctypes.Structure):
        _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    PROCESS_SET_INFORMATION, ProcessPowerThrottling = 0x0200, 4
    h = k32.OpenProcess(PROCESS_SET_INFORMATION, False, pid)
    if not h:
        return False
    try:
        est = ESTADO(1, 0x1, 0x0)  # EXECUTION_SPEED controlado y apagado = sin EcoQoS
        return bool(k32.SetProcessInformation(h, ProcessPowerThrottling, ctypes.byref(est), ctypes.sizeof(est)))
    finally:
        k32.CloseHandle(h)


def sembrar_musica() -> dict:
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    interprete = pythonw if pythonw.exists() else Path(sys.executable)
    p = subprocess.Popen([str(interprete), str(AQUI / "demo" / "musica.py"), str(config.MUSICA_WAV)],
                         creationflags=SIN_VENTANA)
    return {"pid": p.pid, "exe": str(interprete)}


def pids_arbol(pid: int) -> set[int]:
    """El proceso y todos sus hijos (el pythonw del venv lanza otro pythonw que es el que suena)."""
    pids = {pid}
    try:
        pids |= {h.pid for h in psutil.Process(pid).children(recursive=True)}
    except psutil.Error:
        pass
    return pids


def silenciar_musica(pid: int, espera: float = 5.0) -> list[dict]:
    """Espera a que aparezca la sesión de audio de la música y la silencia (solo esa)."""
    limite = time.time() + espera
    while time.time() < limite:
        pids = pids_arbol(pid)
        sesiones = [a for a in leer_apps() if a["pid"] in pids]
        if sesiones:
            silenciar_apps(pids)
            return [{"pid": a["pid"], "nombre": a["nombre"]} for a in sesiones]
        time.sleep(0.1)
    return []


def sembrar_temporales(n: int = 30, mb_cada: int = 20) -> dict:
    config.DEMO_TEMP.mkdir(parents=True, exist_ok=True)
    for i in range(n):
        ruta = config.DEMO_TEMP / f"basura_{i:02d}.tmp"
        with open(ruta, "wb") as f:
            f.write(b"\0" * (mb_cada * 1024 * 1024))
    return {"carpeta": str(config.DEMO_TEMP), "archivos": n, "mb": n * mb_cada}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sin-audio", action="store_true", help="no tocar el audio ni poner música")
    ap.add_argument("--mb", type=int, default=500, help="MB de RAM que reserva el glotón (por defecto 500)")
    args = ap.parse_args()

    if config.SEMBRADO.exists():
        print("Ya hay una demo sembrada. Corre primero: python restaurar.py")
        sys.exit(1)

    estado = {"fecha": datetime.now().isoformat(timespec="seconds"), "procesos": {}}

    print("1/3 Sembrando el programa glotón...")
    estado["procesos"]["actualizador_falso"] = sembrar_gloton(args.mb)

    if not args.sin_audio:
        print("2/3 Música en bucle con la música silenciada...")
        try:
            sembrar_audio(estado)
        except Exception as e:  # sin dispositivo de audio, etc.: igual se guarda el estado
            print(f"   Ojo: falló el audio ({type(e).__name__}: {e}); la demo sigue con el CPU.")
    else:
        print("2/3 (sin audio)")

    print("3/3 Llenando la carpeta de temporales...")
    estado["temporales"] = sembrar_temporales()

    config.SEMBRADO.write_text(json.dumps(estado, indent=2, ensure_ascii=False), encoding="utf-8")

    time.sleep(3)
    cpu = psutil.cpu_percent(interval=1.0)
    print(f"\nListo. CPU total ahora: {cpu:.0f} %")
    print(f"Estado guardado en {config.SEMBRADO}")
    print("Para dejar todo como estaba: python restaurar.py")


def sembrar_audio(estado: dict) -> None:
    """Música en bucle con SOLO su sesión silenciada; anota todo en estado."""
    previo = leer_audio()
    estado["audio_previo"] = previo
    # El volumen maestro queda con sonido (y audible) para que se oiga la voz del Primo.
    fijar_audio(volumen=40 if previo["volumen"] < 40 else None, silenciado=False)
    musica = sembrar_musica()
    estado["procesos"]["musica"] = musica
    silenciadas = silenciar_musica(musica["pid"])
    # Con audio Bluetooth Windows a veces cambia de dispositivo al empezar la música
    # y vuelve a crear la sesión: se silencia otra vez la que haya quedado.
    for _ in range(3):
        time.sleep(1.0)
        pids = pids_arbol(musica["pid"])
        for a in silenciar_apps(pids):
            if a["pid"] not in {x["pid"] for x in silenciadas}:
                silenciadas.append({"pid": a["pid"], "nombre": a["nombre"]})
        if leer_audio()["silenciado"]:
            fijar_audio(silenciado=False)
    estado["apps_silenciadas"] = silenciadas
    if not silenciadas:
        print("   Ojo: no apareció la sesión de audio de la música; no quedó silenciada.")


if __name__ == "__main__":
    main()
