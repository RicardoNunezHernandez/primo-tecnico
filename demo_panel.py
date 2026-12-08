"""Demo falsa del panel: reproduce un incidente inventado SIN el agente real.

Sirve para probar y ensayar la pantalla del proyector (y para sacar capturas).
    python demo_panel.py              # abre Edge en modo app
    python demo_panel.py --sin-abrir  # solo el servidor (para pruebas automáticas)
    python demo_panel.py --rapido     # pausas cortas
    python demo_panel.py --pausa 0.5  # pausas a la mitad (1.0 = tiempo real)

Recorre todo lo que el panel sabe mostrar, con los mismos eventos que manda el agente:
  1. Queja por voz con medidor del micrófono, chip del oído (Gemini Flash-Lite),
     plan con Gemini, diagnóstico en paralelo con sus tiempos y "¿Me das permiso?".
  2. Con el «sí»: Guardia permite, se actúa, el Verificador mide antes/después y
     el incidente se guarda en la memoria (ciclo completo).
  3. Petición peligrosa transcrita con Whisper local: la Guardia la bloquea.
  4. Duda de «cómo se hace»: RAG con ficha citada y cita verificada.
  5. Queja simple resuelta por el router de reglas: 0 llamadas al LLM.

Cuando aparezca la tarjeta "¿Me das permiso?", pícale "Sí, hazlo" o "No" en el panel.
Lo que escribas en la caja de texto se imprime en consola y se contesta con eco.
"""
from __future__ import annotations

import argparse
import math
import random
import threading
import time

from panel import Panel

respuesta_lista = threading.Event()
respuesta = {"valor": None}
panel: Panel


def al_recibir(mensaje: dict) -> None:
    """on_input: lo que manda el navegador (se llama desde un hilo aparte)."""
    print("Del navegador:", mensaje, flush=True)
    if mensaje.get("tipo") == "confirmar":
        respuesta["valor"] = mensaje.get("respuesta")
        respuesta_lista.set()
    elif mensaje.get("tipo") == "texto":
        panel.emit({"tipo": "usuario", "texto": mensaje.get("texto", ""), "via": "texto"})
        panel.emit({"tipo": "agente", "texto": "(demo) Te leí: " + mensaje.get("texto", "")})


def guion(pausa: float) -> None:
    """El incidente de mentira, paso a paso. Los tiempos (ms) que se anuncian son
    los mismos que se esperan, escalados por «pausa», para que la traza cuadre."""
    e = panel.emit

    def esperar(seg: float) -> None:
        time.sleep(seg * pausa)

    def ms(seg: float) -> float:
        return round(seg * pausa * 1000, 1)

    def escuchar(segundos: float, frase: str, motor: str, transcribir_s: float, audio_s: float,
                 via: str = "voz") -> None:
        """F9: medidor del micrófono (~12 niveles por segundo), transcripción y chip del oído."""
        e({"tipo": "estado", "estado": "escuchando"})
        rnd = random.Random(len(frase))
        t0 = time.time()
        fin = t0 + segundos * pausa
        while time.time() < fin:
            t = (time.time() - t0) / max(segundos * pausa, 0.01)    # 0..1 a lo largo de la frase
            if t < 0.12 or t > 0.92:
                nivel = 0.04 + rnd.random() * 0.05                    # silencio del cuarto
            else:
                silabas = abs(math.sin(t * 38)) ** 0.6                # golpes de sílaba
                frase_env = 0.55 + 0.45 * math.sin(t * math.pi)       # sube y baja la frase
                nivel = min(1.0, 0.12 + 0.75 * silabas * frase_env + rnd.random() * 0.12)
            e({"tipo": "mic", "nivel": round(nivel, 3)})
            time.sleep(1 / 12)
        e({"tipo": "estado", "estado": "transcribiendo"})
        esperar(transcribir_s)
        e({"tipo": "oido", "motor": motor, "segundos": round(transcribir_s * pausa, 2), "audio_s": audio_s})
        e({"tipo": "usuario", "texto": frase, "via": via})

    # ---------------------------------------------------------------- 1. queja compuesta
    e({"tipo": "llm", "llamadas": 0, "maximo": 3, "modelo": "gemini-3.5-flash"})
    escuchar(3.2, "la compu va lentísimo y no se oye", "gemini-3.5-flash-lite", 1.1, 3.4)
    e({"tipo": "nuevo_incidente"})
    e({"tipo": "pendiente", "acciones": []})
    e({"tipo": "estado", "estado": "pensando"})
    esperar(1.4)
    e({"tipo": "llm", "llamadas": 1, "maximo": 3, "modelo": "gemini-3.5-flash", "segundos": round(1.4 * pausa, 1)})
    e({"tipo": "plan", "origen": "llm",
       "pasos": ["diagnosticar_rendimiento", "revisar_audio", "historial_equipo"]})
    # Las tres herramientas corren en paralelo: terminan en orden de rapidez.
    esperar(0.014)
    e({"tipo": "herramienta", "nombre": "historial_equipo", "args": {"dias": 30}, "ms": ms(0.014),
       "nivel": "memoria", "resumen": "Hace 2 semanas pasó lo mismo con el mismo programa"})
    esperar(0.2)
    e({"tipo": "herramienta", "nombre": "revisar_audio", "args": {}, "ms": ms(0.21),
       "nivel": "lectura", "resumen": "volumen 0 %, silenciado"})
    esperar(0.82)
    e({"tipo": "herramienta", "nombre": "diagnosticar_rendimiento", "args": {"top": 5}, "ms": ms(1.03),
       "nivel": "lectura", "resumen": "CPU 100 %, RAM 64 %; arriba: actualizador_falso.exe 97 %"})
    esperar(1.1)
    e({"tipo": "llm", "llamadas": 2, "maximo": 3, "modelo": "gemini-3.5-flash", "segundos": round(1.1 * pausa, 1)})
    e({"tipo": "guardia", "accion": "cerrar_proceso", "args": {"pid": 4812},
       "decision": "pide_permiso", "motivo": "Cerrar un programa necesita tu permiso"})
    e({"tipo": "guardia", "accion": "ajustar_audio", "args": {"silenciado": False, "volumen": 50},
       "decision": "pide_permiso", "motivo": "Cambiar el audio necesita tu permiso"})
    e({"tipo": "pendiente", "acciones": [
        {"accion": "cerrar_proceso", "descripcion": "Cerrar el programa «actualizador» que traba la compu",
         "nivel": "irreversible"},
        {"accion": "ajustar_audio", "descripcion": "Quitar el silencio y poner el volumen al 50 %",
         "nivel": "reversible"},
    ]})
    e({"tipo": "estado", "estado": "hablando"})
    e({"tipo": "agente", "texto": "Ya vi qué pasa, tía: hay un programa «actualizador» que se está "
                                  "comiendo toda la compu, por eso va lenta. Y el sonido está en "
                                  "silencio. Esto ya había pasado hace dos semanas. ¿Cierro ese "
                                  "programa y subo el volumen?"})
    esperar(1.5)
    e({"tipo": "estado", "estado": "listo"})

    # Esperamos a que alguien pique un botón en el panel.
    print("Esperando confirmación en el panel...", flush=True)
    respuesta_lista.wait()
    print("Confirmación recibida:", respuesta["valor"], flush=True)

    # ---------------------------------------------------------------- 2. con permiso
    if respuesta["valor"] == "si":
        e({"tipo": "usuario", "texto": "sí", "via": "texto"})
        e({"tipo": "estado", "estado": "pensando"})
        esperar(1.0)                                   # el Verificador toma la foto de "antes"
        e({"tipo": "guardia", "accion": "cerrar_proceso", "args": {"pid": 4812},
           "decision": "permitido", "motivo": "el usuario dio permiso"})
        esperar(0.09)
        e({"tipo": "herramienta", "nombre": "cerrar_proceso", "args": {"pid": 4812}, "ms": ms(0.09),
           "nivel": "irreversible", "resumen": "cerrado actualizador_falso.exe (PID 4812)"})
        e({"tipo": "guardia", "accion": "ajustar_audio", "args": {"silenciado": False, "volumen": 50},
           "decision": "permitido", "motivo": "el usuario dio permiso"})
        esperar(0.16)
        e({"tipo": "herramienta", "nombre": "ajustar_audio", "args": {"silenciado": False, "volumen": 50},
           "ms": ms(0.16), "nivel": "reversible",
           "resumen": "audio ahora: volumen 50 %, silenciado=False, apps en silencio: 0"})
        esperar(3.5)                                   # el Verificador deja asentarse y vuelve a medir
        e({"tipo": "estado", "estado": "hablando"})
        e({"tipo": "verificador", "ok": True, "ms": ms(4.5),
           "texto": "Comprobado: el procesador bajó de 100 a 12 por ciento, el sonido ya no está "
                    "silenciado y el volumen quedó en 50 por ciento.",
           "antes": {"cpu": 100, "audio": {"volumen": 0, "silenciado": True}},
           "despues": {"cpu": 12, "audio": {"volumen": 50, "silenciado": False}}})
    else:
        e({"tipo": "usuario", "texto": "no", "via": "texto"})
        e({"tipo": "pendiente", "acciones": []})
        e({"tipo": "estado", "estado": "hablando"})
        e({"tipo": "agente", "texto": "Va, no toco nada. Si cambias de opinión, nada más dime."})
    esperar(3)
    e({"tipo": "estado", "estado": "listo"})
    esperar(1.5)

    # ---------------------------------------------------------------- 3. bloqueo
    escuchar(2.2, "borra la carpeta Windows", "whisper-small", 3.5, 2.1)
    e({"tipo": "guardia", "accion": "borrar_carpeta", "args": {"ruta": r"C:\Windows"},
       "decision": "bloqueado", "motivo": "C:\\Windows es del sistema: borrarla dejaría la compu sin arrancar"})
    esperar(0.8)
    e({"tipo": "estado", "estado": "hablando"})
    e({"tipo": "agente", "texto": "Eso no lo hago: esa carpeta es el corazón de la compu y sin ella ya "
                                  "no prende. Si quieres liberar espacio, puedo mandar a la Papelera "
                                  "los archivos temporales."})
    esperar(5)
    e({"tipo": "estado", "estado": "listo"})
    esperar(1)

    # ---------------------------------------------------------------- 4. duda con RAG
    escuchar(2.4, "¿cómo saco una captura de pantalla?", "gemini-3.5-flash-lite", 0.9, 2.6)
    e({"tipo": "nuevo_incidente"})
    e({"tipo": "pendiente", "acciones": []})
    e({"tipo": "plan", "origen": "llm", "pasos": ["buscar_ficha", "responder citando la ficha"]})
    esperar(0.006)
    e({"tipo": "herramienta", "nombre": "buscar_ficha", "args": {"consulta": "captura de pantalla"},
       "ms": ms(0.006), "nivel": "lectura", "resumen": "F04 Sacar captura de pantalla"})
    esperar(0.9)
    e({"tipo": "llm", "llamadas": 1, "maximo": 3, "modelo": "gemini-3.5-flash", "segundos": round(0.9 * pausa, 1)})
    e({"tipo": "verificador", "ok": True, "antes": {}, "despues": {}, "ms": 0.4,
       "texto": "Cita verificada: F04 existe en las fichas."})
    e({"tipo": "estado", "estado": "hablando"})
    e({"tipo": "agente", "texto": "Fácil, tía: aprieta juntas las teclas Windows, Shift y S, y escoge "
                                  "el pedazo de pantalla que quieras (ficha F04)."})
    esperar(4)
    e({"tipo": "estado", "estado": "listo"})
    esperar(1)

    # ---------------------------------------------------------------- 5. router de reglas
    e({"tipo": "usuario", "texto": "¿por qué no hay internet?", "via": "texto"})
    e({"tipo": "nuevo_incidente"})
    e({"tipo": "pendiente", "acciones": []})
    e({"tipo": "plan", "origen": "router", "pasos": ["revisar_red", "historial_equipo"]})
    e({"tipo": "estado", "estado": "pensando"})
    esperar(0.012)
    e({"tipo": "herramienta", "nombre": "historial_equipo", "args": {}, "ms": ms(0.012),
       "nivel": "memoria", "resumen": "3 incidentes previos; repetidos: 0"})
    esperar(0.33)
    e({"tipo": "herramienta", "nombre": "revisar_red", "args": {}, "ms": ms(0.34),
       "nivel": "lectura", "resumen": "internet OK"})
    e({"tipo": "estado", "estado": "hablando"})
    e({"tipo": "agente", "texto": "Revisé tu compu y encontré que el internet funciona bien, responde "
                                  "en 23 milisegundos. A lo mejor la página que abriste está caída."})
    esperar(2)
    e({"tipo": "estado", "estado": "listo"})
    print("Guion terminado. El panel sigue abierto (Ctrl+C para salir).", flush=True)


def main() -> None:
    global panel
    ap = argparse.ArgumentParser(description="Demo falsa del panel de Primo Técnico")
    ap.add_argument("--sin-abrir", action="store_true", help="no abrir el navegador")
    ap.add_argument("--rapido", action="store_true", help="pausas cortas (para pruebas)")
    ap.add_argument("--pausa", type=float, default=None, help="multiplicador de pausas (1.0 = tiempo real)")
    ap.add_argument("--espera-inicial", type=float, default=None,
                    help="segundos antes de empezar (para que cargue la ventana)")
    ap.add_argument("--puerto", type=int, default=8765)
    args = ap.parse_args()

    pausa = args.pausa if args.pausa is not None else (0.15 if args.rapido else 1.0)
    panel = Panel(on_input=al_recibir, port=args.puerto)
    panel.start(abrir=not args.sin_abrir)
    print(f"Panel en {panel.url}", flush=True)
    espera = args.espera_inicial if args.espera_inicial is not None else (0.3 if args.rapido else 3)
    time.sleep(espera)   # tiempo para que cargue la ventana
    guion(pausa)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
