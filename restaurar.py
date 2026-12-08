"""Deja la laptop como estaba antes de sembrar_problemas.py.

- Cierra solo los procesos registrados en C:\\PrimoDemo\\sembrado.json, y solo si su
  ejecutable coincide con el registrado (nunca por nombre).
- Le quita el silencio a la música (la sesión de audio que silenció la siembra),
  antes de cerrarla, para que Windows no se quede recordando ese silencio.
- Restaura el volumen y el silencio que había antes.
- Borra los archivos basura_*.tmp de C:\\PrimoDemo\\Temp (y nada más).
"""
import json
from pathlib import Path

import psutil

import config
from audio_sistema import fijar_audio, quitar_silencio_apps


def cerrar(pid: int, exe: str) -> str:
    try:
        p = psutil.Process(pid)
        if Path(p.exe()).resolve() != Path(exe).resolve():
            return f"PID {pid} ya no es {Path(exe).name}; no lo toco"
        for hijo in p.children(recursive=True):
            hijo.kill()
        p.terminate()
        try:
            p.wait(3)
        except psutil.TimeoutExpired:
            p.kill()
        return f"cerrado {Path(exe).name} (PID {pid})"
    except psutil.NoSuchProcess:
        return f"PID {pid} ya estaba cerrado"
    except psutil.AccessDenied:
        return f"sin permiso para cerrar PID {pid}"


def main() -> None:
    if not config.SEMBRADO.exists():
        print("No hay demo sembrada (no existe sembrado.json). Limpiando temporales por si acaso.")
        estado = {}
    else:
        estado = json.loads(config.SEMBRADO.read_text(encoding="utf-8"))

    # Primero el silencio de la música (la sesión solo existe mientras la música corre).
    pids = {a["pid"] for a in estado.get("apps_silenciadas", [])}
    musica = estado.get("procesos", {}).get("musica")
    if musica:
        pids.add(musica["pid"])
        try:
            pids |= {h.pid for h in psutil.Process(musica["pid"]).children(recursive=True)}
        except psutil.Error:
            pass
    if pids:
        try:
            quitadas = quitar_silencio_apps(pids)
            print(f"- silencio quitado a la música: {len(quitadas)} sesión(es)")
        except Exception as e:
            print(f"- no pude quitarle el silencio a la música: {e}")

    for nombre, info in estado.get("procesos", {}).items():
        print(f"- {nombre}: {cerrar(info['pid'], info['exe'])}")

    previo = estado.get("audio_previo")
    if previo:
        r = fijar_audio(volumen=previo["volumen"], silenciado=previo["silenciado"])
        print(f"- audio restaurado: volumen {r['volumen']} %, silenciado={r['silenciado']}")

    borrados = 0
    if config.DEMO_TEMP.exists():
        for f in config.DEMO_TEMP.glob("basura_*.tmp"):
            f.unlink()
            borrados += 1
    print(f"- temporales borrados: {borrados}")

    if config.SEMBRADO.exists():
        config.SEMBRADO.unlink()
    print("Listo: la laptop quedó como antes de la demo.")


if __name__ == "__main__":
    main()
