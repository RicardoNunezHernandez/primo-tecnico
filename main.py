"""Primo Técnico: la app completa (voz + panel + agente).

    python main.py                 # voz (F9) + panel web
    python main.py --sin-voz       # solo panel (caja de texto), sin micrófono
    python main.py --sin-llm       # modo sin red: solo router de reglas
    python main.py --no-abrir      # no abre la ventana del panel (ya está abierta)

Mantén F9 mientras hablas y suéltala al terminar. Ctrl+C en esta consola para salir.
"""
from __future__ import annotations

import argparse
import logging
import os
import queue
import re
import sys
import threading
import time

import psutil

import config
import memoria
from agente import Agente
from panel import Panel


def subir_prioridad() -> None:
    """La voz no debe trabarse aunque el «glotón» se coma el CPU."""
    try:
        psutil.Process().nice(psutil.ABOVE_NORMAL_PRIORITY_CLASS)
    except Exception:
        pass
    try:
        from sembrar_problemas import sin_ecoqos
        sin_ecoqos(os.getpid())
    except Exception:
        pass


def para_voz(texto: str) -> str:
    """Ajusta el texto para que Piper lo lea bien."""
    t = re.sub(r"\(ficha F0?(\d+)\)", r"(ficha \1)", texto)
    t = t.replace("%", " por ciento").replace("«", "").replace("»", "")
    t = re.sub(r"(\d+)\.(\d)", r"\1 punto \2", t)
    return t


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sin-voz", action="store_true", help="sin micrófono ni bocina: solo el panel")
    ap.add_argument("--sin-llm", action="store_true", help="modo sin red (router de reglas)")
    ap.add_argument("--no-abrir", action="store_true", help="no abrir la ventana del panel")
    ap.add_argument("--modelo", default=config.WHISPER_MODELO, help="modelo de Whisper de respaldo (small por defecto)")
    ap.add_argument("--oido-local", action="store_true", help="transcribir solo con Whisper local (sin Gemini)")
    args = ap.parse_args()
    logging.getLogger("asyncio").setLevel(logging.CRITICAL)  # ruido al cerrar el panel

    subir_prioridad()
    cola: queue.Queue = queue.Queue()
    panel = Panel(on_input=cola.put, port=config.PUERTO_PANEL)
    panel.start(abrir=not args.no_abrir)
    agente = Agente(emit=panel.emit, usar_llm=not args.sin_llm)
    print(f"Panel en {panel.url}")
    t0 = time.time()
    agente.precargar()
    print(f"Gemini y fichas precargados en {time.time() - t0:.1f} s.")

    voz = oido = None
    if not args.sin_voz:
        try:
            from voz import Oido, Voz
            t0 = time.time()
            print(f"Cargando la voz y el oído (Whisper «{args.modelo}» de respaldo)...")
            voz = Voz()
            voz._voz("verificador")  # precarga la segunda voz
            oido = Oido(args.modelo, nube=not args.oido_local and not args.sin_llm)
            print(f"Voz lista en {time.time() - t0:.1f} s.")
        except Exception as e:  # sin modelos de voz o sin micrófono: sigue en modo texto
            print(f"No pude cargar la voz o el oído ({type(e).__name__}: {e}). "
                  "Sigo en modo texto: escribe en el panel. Para la voz, revisa los modelos (README, Instalación).")
            voz = oido = None

    ocupado = threading.Event()

    def hablar(texto: str, quien: str = "agente") -> None:
        if not voz:
            return
        voz.lento = 1.3 if memoria.preferencias().get("velocidad_voz") == "despacio" else 1.1
        panel.emit({"tipo": "estado", "estado": "hablando"})
        voz.hablar(para_voz(texto), quien)

    def nivel_mic(x: float) -> None:
        # Medidor del micrófono en el panel (evento efímero: no se guarda en el historial).
        panel.emit({"tipo": "mic", "nivel": x})

    def escuchar() -> None:
        while True:
            audio = oido.grabar_mientras(
                al_empezar=lambda: (voz.callar(), panel.emit({"tipo": "estado", "estado": "escuchando"})),
                al_nivel=nivel_mic)
            if ocupado.is_set():
                continue  # todavía está atendiendo lo anterior
            panel.emit({"tipo": "estado", "estado": "transcribiendo"})
            t = time.time()
            texto = oido.transcribir(audio)
            segundos = time.time() - t
            audio_s = audio.size / config.FRECUENCIA_MIC
            # Chip del oído y fila de la traza: qué motor transcribió y cuánto tardó.
            panel.emit({"tipo": "oido", "motor": oido.ultimo_motor, "segundos": round(segundos, 2),
                        "audio_s": round(audio_s, 1)})
            print(f"[oído {oido.ultimo_motor}: {audio_s:.1f} s de audio, {segundos:.1f} s] "
                  f"{texto or '(no entendí)'}")
            cola.put({"tipo": "voz", "texto": texto})

    if oido:
        threading.Thread(target=escuchar, daemon=True).start()

    saludo = "Hola, soy el Primo Técnico. Mantén F9 y dime qué le pasa a tu compu."
    panel.emit({"tipo": "agente", "texto": saludo})
    hablar(saludo)
    panel.emit({"tipo": "estado", "estado": "listo"})
    print("\nListo. Mantén F9 para hablar (o escribe en el panel). Ctrl+C para salir.\n")

    try:
        while True:
            m = cola.get()
            ocupado.set()
            try:
                tipo = m.get("tipo")
                if tipo == "voz":
                    if not m["texto"]:
                        panel.emit({"tipo": "agente", "texto": "No te entendí, ¿me lo repites?"})
                        hablar("No te entendí, ¿me lo repites?")
                        continue
                    salidas = agente.atender(m["texto"], via="voz")
                elif tipo == "texto":
                    salidas = agente.atender(m.get("texto", ""), via="texto")
                elif tipo == "confirmar":
                    salidas = agente.atender("sí" if m.get("respuesta") == "si" else "no", via="texto")
                else:
                    continue
                for s in salidas:
                    print(f"[{s['voz']}] {s['texto']}")
                    hablar(s["texto"], s["voz"])
            except Exception as e:  # nada tumba la demo
                print("ERROR:", type(e).__name__, e)
                panel.emit({"tipo": "agente", "texto": "Uy, algo me falló. ¿Me lo repites?"})
            finally:
                ocupado.clear()
                panel.emit({"tipo": "estado", "estado": "listo"})
    except KeyboardInterrupt:
        print("\nAdiós.")
        sys.exit(0)


if __name__ == "__main__":
    main()
