"""Música de fondo para la demo: genera una melodía sencilla (sin derechos de autor)
y la reproduce en bucle con el dispositivo de salida predeterminado.

sembrar_problemas.py silencia SOLO esta aplicación (como en el mezclador de volumen):
la música deja de oírse, la voz del Primo sí se oye, y el agente puede "arreglar el
sonido" para que la música vuelva a sonar en el salón.
"""
import math
import struct
import sys
import time
import wave
import winsound
from pathlib import Path

FS = 22050
# Melodía en do mayor (frecuencias en Hz, duración en tiempos).
NOTAS = [
    (523, 1), (659, 1), (784, 1), (659, 1), (698, 1), (880, 1), (784, 2),
    (659, 1), (784, 1), (1047, 1), (784, 1), (698, 1), (587, 1), (523, 2),
]
TIEMPO = 0.28


def generar(ruta: Path) -> None:
    muestras = []
    for vuelta in range(2):
        for f, d in NOTAS:
            n = int(FS * TIEMPO * d)
            for i in range(n):
                t = i / FS
                env = min(1.0, i / 400) * max(0.0, 1 - i / n) ** 0.6
                bajo = 0.25 * math.sin(2 * math.pi * (f / 4) * t)
                v = env * (0.5 * math.sin(2 * math.pi * f * t) + 0.15 * math.sin(4 * math.pi * f * t)) + 0.6 * env * bajo
                muestras.append(int(max(-1, min(1, v * 0.6)) * 32767))
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(ruta), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(FS)
        w.writeframes(struct.pack(f"<{len(muestras)}h", *muestras))


if __name__ == "__main__":
    ruta = Path(sys.argv[1])
    if not ruta.exists():
        generar(ruta)
    winsound.PlaySound(str(ruta), winsound.SND_FILENAME | winsound.SND_LOOP | winsound.SND_ASYNC)
    while True:
        time.sleep(3600)
