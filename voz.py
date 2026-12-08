"""Oído y voz de Primo Técnico, todo local (sin internet).

- Oído: push-to-talk (mantener F9), graba el micrófono a 16 kHz y transcribe con
  faster-whisper en CPU (int8).
- Voz: Piper con voces en español de México. Habla frase por frase para que la
  primera frase suene rápido.

Prueba rápida (eco): mantén F9, habla, suelta, y la PC repite lo que entendió.
    python voz.py
    python voz.py --modelo small
"""
from __future__ import annotations

import argparse
import re
import threading
import time
from pathlib import Path

import numpy as np
import sounddevice as sd

import config


# ---------------------------------------------------------------- tonos

def tono(frec: float = 880, dur: float = 0.12, vol: float = 0.25) -> None:
    """Tono corto (earcon) para avisar que empezó o terminó de escuchar."""
    fs = 22050
    t = np.linspace(0, dur, int(fs * dur), endpoint=False)
    env = np.minimum(1, np.minimum(t / 0.01, (dur - t) / 0.03))
    sd.play((vol * env * np.sin(2 * np.pi * frec * t)).astype(np.float32), fs)
    sd.wait()


# ---------------------------------------------------------------- voz (TTS)

class Voz:
    """Síntesis de voz local. Motor Kokoro (natural, voz de hombre) o Piper (respaldo ligero).
    Dos voces: la del agente y la del Verificador."""

    def __init__(self, lento: float = 1.1, motor: str = config.MOTOR_VOZ):
        self.lento = lento
        self._callar = threading.Event()
        self.motor = motor
        self.voces: dict = {}
        if motor == "kokoro":
            try:
                from kokoro_onnx import Kokoro
                self.kokoro = Kokoro(str(config.KOKORO_MODELO), str(config.KOKORO_VOCES))
                return
            except Exception as e:  # sin Kokoro: Piper
                print(f"Kokoro no cargó ({type(e).__name__}: {e}); uso Piper.")
                self.motor = "piper"
        from piper import PiperVoice
        self._PiperVoice = PiperVoice
        self.voces["agente"] = PiperVoice.load(str(config.VOZ_AGENTE))

    def _voz(self, nombre: str):
        if self.motor == "kokoro":
            return config.KOKORO_VOZ_VERIFICADOR if nombre == "verificador" else config.KOKORO_VOZ_AGENTE
        if nombre not in self.voces:
            ruta = config.VOZ_VERIFICADOR if nombre == "verificador" else config.VOZ_AGENTE
            self.voces[nombre] = self._PiperVoice.load(str(ruta))
        return self.voces[nombre]

    def sintetizar(self, texto: str, voz: str = "agente") -> tuple[np.ndarray, int]:
        if self.motor == "kokoro":
            audio, fs = self.kokoro.create(texto, voice=self._voz(voz), speed=round(1.0 / self.lento, 2), lang="es")
        else:
            from piper import SynthesisConfig
            v = self._voz(voz)
            trozos, fs = [], v.config.sample_rate
            for chunk in v.synthesize(texto, syn_config=SynthesisConfig(length_scale=self.lento)):
                trozos.append(chunk.audio_float_array)
                fs = chunk.sample_rate
            audio = np.concatenate(trozos) if trozos else np.zeros(1, dtype=np.float32)
        audio = np.asarray(audio, dtype=np.float32)
        pico = float(np.abs(audio).max()) if audio.size else 0.0
        if pico > 0.01:  # volumen parejo y fuerte, sin saturar
            audio = audio * (config.VOLUMEN_VOZ / pico)
        return audio, fs

    # Mientras suena un trozo se sintetiza el siguiente; si el siguiente tarda más en
    # sintetizarse que lo que dura el que suena, queda un silencio a media frase.
    CORTA = 20       # un trozo más corto que esto («Comprobado:») se junta con el que sigue
    LARGA = 70       # una frase más larga que esto se parte en comas o antes de «y»/«pero»
    MIN_TROZO = 30   # ningún trozo partido queda más corto que esto

    @classmethod
    def frases(cls, texto: str) -> list[str]:
        partes = [p for p in re.split(r"(?<=[.!?¿¡;:])\s+", texto.strip()) if p]
        juntas, pendiente = [], ""
        for i, p in enumerate(partes):
            p = f"{pendiente} {p}" if pendiente else p
            pendiente = ""
            if len(p) < cls.CORTA and i + 1 < len(partes):
                pendiente = p
            else:
                juntas.append(p)
        salida: list[str] = []
        for f in juntas:
            salida.extend(cls._partir(f) if len(f) > cls.LARGA else [f])
        return salida

    @classmethod
    def _partir(cls, frase: str) -> list[str]:
        """Parte una frase larga para que el primer trozo suene pronto y cada trozo
        alcance a sintetizarse mientras suena el anterior."""
        piezas = re.split(r"(?<=,)\s+|\s+(?=(?:y|pero)\s)", frase)
        trozos: list[str] = []
        actual = ""
        for p in piezas:
            actual = f"{actual} {p}" if actual else p
            if len(actual) >= cls.MIN_TROZO:
                trozos.append(actual)
                actual = ""
        if actual:  # lo que sobra al final: aparte si no es una migaja, si no se pega
            if trozos and len(actual) < cls.CORTA:
                trozos[-1] = f"{trozos[-1]} {actual}"
            else:
                trozos.append(actual)
        return trozos

    def hablar(self, texto: str, voz: str = "agente") -> None:
        """Habla frase por frase sin huecos: mientras suena una frase ya se sintetiza la
        siguiente en otro hilo. callar() lo interrumpe."""
        from concurrent.futures import ThreadPoolExecutor

        self._callar.clear()
        frases = self.frases(texto)
        if not frases:
            return
        with ThreadPoolExecutor(max_workers=1) as hilo:
            siguiente = hilo.submit(self.sintetizar, frases[0], voz)
            for i in range(len(frases)):
                audio, fs = siguiente.result()
                if i + 1 < len(frases):
                    siguiente = hilo.submit(self.sintetizar, frases[i + 1], voz)
                if self._callar.is_set():
                    break
                # pausa natural al final de la frase y búfer grande para que no se trabe
                audio = np.concatenate([audio, np.zeros(int(fs * 0.12), dtype=np.float32)])
                sd.play(audio, fs, latency="high", blocksize=2048)
                while sd.get_stream().active:
                    if self._callar.is_set():
                        sd.stop()
                        break
                    time.sleep(0.02)

    def callar(self) -> None:
        self._callar.set()


# ---------------------------------------------------------------- oído (STT)

class Oido:
    """Graba con la tecla y transcribe: Gemini Flash-Lite en la nube, Whisper local de respaldo."""

    def __init__(self, modelo: str = config.WHISPER_MODELO, nube: bool = True):
        import os

        from faster_whisper import WhisperModel

        self.modelo_nombre = modelo
        self.modelo = WhisperModel(modelo, device="cpu", compute_type="int8")  # respaldo sin red
        from dotenv import load_dotenv
        load_dotenv(config.RAIZ / ".env")
        self.nube = nube and bool(os.getenv("GEMINI_API_KEY"))
        self._cliente = None
        self.ultimo_motor = "-"

    def grabar_mientras(self, tecla: str = config.TECLA_HABLAR, maximo_s: float = 20,
                        al_empezar=None, al_nivel=None) -> np.ndarray:
        """Espera la tecla y graba. Funciona de dos formas:

        - mantenerla presionada: graba hasta que se suelta;
        - tocarla una vez (o teclados que mandan «presionar y soltar» de golpe, como la
          F9 de muchas laptops): graba hasta volver a tocarla o hasta 1.2 s de silencio
          después de que la persona habló.

        al_nivel (opcional): función que recibe el nivel del micrófono de 0 a 1, unas
        12 veces por segundo, para el medidor del panel. Se llama desde el hilo del
        audio; si falla, se ignora (nunca tumba la grabación).
        """
        import keyboard

        keyboard.wait(tecla)
        if al_empezar:
            al_empezar()
        bloques: list[np.ndarray] = []
        estado = {"voz_vista": False, "ultima_voz": 0.0, "piso": None, "rms": [],
                  "pico": 0.0, "ultimo_nivel": 0.0}

        def avisar_nivel(rms: float) -> None:
            """Manda el nivel (pico desde el último aviso) como máximo ~12 veces por segundo."""
            if al_nivel is None:
                return
            try:
                estado["pico"] = max(estado["pico"], rms)
                ahora = time.monotonic()
                if ahora - estado["ultimo_nivel"] < 0.08:
                    return
                estado["ultimo_nivel"] = ahora
                al_nivel(nivel_mic(estado["pico"]))
                estado["pico"] = 0.0
            except Exception:
                pass  # el medidor es decoración: jamás debe romper el audio

        def al_llegar(d, *_):
            bloques.append(d.copy())
            rms = float(np.sqrt(np.mean(d ** 2)))
            avisar_nivel(rms)
            if estado["piso"] is None:  # primeros ~0.3 s: ruido de fondo
                estado["rms"].append(rms)
                if len(estado["rms"]) >= 6:
                    estado["piso"] = float(np.median(estado["rms"]))
                return
            if rms > max(0.012, estado["piso"] * 4):
                estado["voz_vista"] = True
                estado["ultima_voz"] = time.time()

        otra_vez = threading.Event()
        gancho = None
        with sd.InputStream(samplerate=config.FRECUENCIA_MIC, channels=1, dtype="float32",
                            blocksize=800, callback=al_llegar):
            inicio = time.time()
            tono(880)
            time.sleep(0.25)
            if keyboard.is_pressed(tecla):  # modo «mantener»
                while keyboard.is_pressed(tecla) and time.time() - inicio < maximo_s:
                    time.sleep(0.02)
            else:  # modo «tocar»: termina con otro toque o con silencio
                ultimo = {"t": time.time()}

                def toque(_e):
                    # solo cuenta un toque aislado (no la repetición de una tecla mantenida)
                    ahora = time.time()
                    if ahora - ultimo["t"] > 0.5 and ahora - inicio > 1.0:
                        otra_vez.set()
                    ultimo["t"] = ahora
                gancho = keyboard.on_press_key(tecla, toque)
                try:
                    while time.time() - inicio < maximo_s and not otra_vez.is_set():
                        ahora = time.time()
                        if estado["voz_vista"] and ahora - estado["ultima_voz"] > 1.2:
                            break
                        if not estado["voz_vista"] and ahora - inicio > 7:
                            break  # no dijo nada
                        time.sleep(0.03)
                finally:
                    keyboard.unhook(gancho)
        tono(660)
        return np.concatenate(bloques)[:, 0] if bloques else np.zeros(0, dtype=np.float32)

    def transcribir(self, audio: np.ndarray) -> str:
        """Gemini Flash-Lite (exacto, ~1 s) y, si no hay red o cuota, Whisper local."""
        self.ultimo_motor = "-"
        if audio.size < config.FRECUENCIA_MIC * 0.3:  # menos de 0.3 s: nada que oír
            return ""
        audio = audio - float(audio.mean())
        pico = float(np.abs(audio).max())
        if pico < 0.004:  # puro silencio
            return ""
        audio = (audio * min(0.9 / pico, 40)).astype(np.float32)  # el micrófono de la laptop graba bajito
        wav = _wav_bytes(audio, config.FRECUENCIA_MIC)
        try:
            config.ULTIMA_GRABACION.write_bytes(wav)  # para revisar qué se oyó
        except OSError:
            pass
        if self.nube:
            for modelo in config.MODELOS_OIDO_NUBE:
                try:
                    texto = self._gemini(wav, modelo)
                    self.ultimo_motor = modelo
                    return texto
                except Exception as e:
                    print(f"[oído] {modelo} falló ({type(e).__name__}); pruebo el siguiente.")
        self.ultimo_motor = f"whisper-{self.modelo_nombre}"
        segmentos, _ = self.modelo.transcribe(
            audio, language="es", beam_size=5, vad_filter=True,
            initial_prompt=config.WHISPER_PROMPT,
        )
        return " ".join(s.text.strip() for s in segmentos).strip()

    def _gemini(self, wav: bytes, modelo: str) -> str:
        from google.genai import types
        if self._cliente is None:
            from google import genai
            self._cliente = genai.Client(http_options=types.HttpOptions(timeout=10000))
        r = self._cliente.models.generate_content(
            model=modelo,
            contents=[types.Part.from_bytes(data=wav, mime_type="audio/wav"), config.PROMPT_OIDO],
            config=types.GenerateContentConfig(temperature=0,
                                               thinking_config=types.ThinkingConfig(thinking_level="minimal")),
        )
        texto = (r.text or "").strip().strip('"“”«»\'').strip()
        return "" if texto.lower() in ("", "(silencio)", "silencio", "[silencio]") else texto


def nivel_mic(rms: float) -> float:
    """RMS del micrófono -> nivel 0..1 para el medidor (escala en decibeles).

    -55 dB (silencio de cuarto) da 0 y -20 dB (voz fuerte cerca del micrófono) da 1.
    """
    if not rms or rms <= 0 or rms != rms:  # cero o NaN
        return 0.0
    db = 20.0 * float(np.log10(rms + 1e-12))
    return round(min(1.0, max(0.0, (db + 55.0) / 35.0)), 3)


def _wav_bytes(x: np.ndarray, fs: int) -> bytes:
    import io
    import wave
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(fs)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
    return b.getvalue()


# ---------------------------------------------------------------- prueba de eco

def main() -> None:
    ap = argparse.ArgumentParser(description="Prueba de eco: la PC repite lo que entendió.")
    ap.add_argument("--modelo", default=config.WHISPER_MODELO, help="tiny, base o small")
    args = ap.parse_args()

    t0 = time.time()
    print(f"Cargando Whisper '{args.modelo}' y la voz de Piper...")
    oido, voz = Oido(args.modelo), Voz()
    print(f"Listo en {time.time() - t0:.1f} s.")
    voz.hablar("Hola, soy el Primo Técnico. Mantén F9 y dime qué le pasa a tu compu.")

    import keyboard

    print("\nMantén F9 mientras hablas y suéltala al terminar. Esc para salir.\n")
    salir = threading.Event()
    keyboard.add_hotkey("esc", salir.set)
    while not salir.is_set():
        audio = oido.grabar_mientras()
        if salir.is_set():
            break
        t1 = time.time()
        texto = oido.transcribir(audio)
        t_stt = time.time() - t1
        print(f"[{audio.size / config.FRECUENCIA_MIC:.1f} s de audio, transcrito en {t_stt:.2f} s] {texto or '(no entendí)'}")
        t2 = time.time()
        voz.hablar(f"Escuché: {texto}" if texto else "No te entendí, ¿me lo repites?")
        print(f"   (voz terminada en {time.time() - t2:.2f} s)")


if __name__ == "__main__":
    main()
