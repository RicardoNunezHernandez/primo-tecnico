"""Panel web en vivo de Primo Técnico (lo que se proyecta en la exposición).

Servidor FastAPI + uvicorn que corre en un hilo aparte:
  - GET /   -> panel/index.html (HTML+CSS+JS en un solo archivo, sin CDN).
  - WS  /ws -> canal en tiempo real con el navegador.

Uso desde el agente:
    from panel import Panel
    panel = Panel(on_input=mi_funcion)   # mi_funcion(dict) recibe lo que manda el navegador
    panel.start()                        # levanta el servidor y abre Edge en modo app
    panel.emit({"tipo": "agente", "texto": "Hola, tía"})

Detalles:
  - emit() se puede llamar desde cualquier hilo.
  - Se guardan los últimos 200 eventos y se reenvían a cada navegador que se
    conecta (si recargas la página no se pierde la conversación).
  - Cada segundo el servidor manda solo {"tipo":"metricas","cpu","ram","t"}.
  - Eventos efímeros (por ahora {"tipo":"mic","nivel":0..1}, ~12 por segundo
    mientras se graba) se reparten en vivo pero NO se guardan en el historial
    ni se reenvían al reconectar.
  - Cuando el navegador contesta un "pendiente" (confirmar), el servidor oculta
    la tarjeta en todos los navegadores con {"tipo":"pendiente","acciones":[]}.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import threading
import time
import traceback
import webbrowser
from collections import deque
from pathlib import Path
from typing import Callable, Optional

import psutil
import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse

INDEX_HTML = Path(__file__).resolve().parent / "panel" / "index.html"
MAX_HISTORIAL = 200
# Eventos que solo sirven en vivo (no se guardan ni se repiten al reconectar).
EFIMEROS = frozenset({"mic"})


def _buscar_edge() -> Optional[str]:
    """Devuelve la ruta de msedge.exe si existe en las carpetas típicas."""
    bases = [
        os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        os.environ.get("ProgramFiles", r"C:\Program Files"),
        os.environ.get("LOCALAPPDATA", ""),
    ]
    for base in bases:
        if not base:
            continue
        ruta = Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
        if ruta.exists():
            return str(ruta)
    return None


class Panel:
    """Servidor del panel. Ver docstring del módulo."""

    def __init__(self, on_input: Optional[Callable[[dict], None]] = None, port: int = 8765):
        self.on_input = on_input
        self.port = port
        self.url = f"http://127.0.0.1:{port}"
        # Historial de eventos (ya convertidos a JSON). Solo se toca desde el loop
        # del servidor, salvo antes de arrancar (ver emit), por eso el candado.
        self._historial: deque[str] = deque(maxlen=MAX_HISTORIAL)
        self._candado = threading.Lock()
        # Una cola por navegador conectado: así cada uno recibe los eventos en orden.
        self._clientes: set[asyncio.Queue] = set()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._server: Optional[uvicorn.Server] = None
        self._hilo: Optional[threading.Thread] = None
        self.app = self._crear_app()

    # ------------------------------------------------------------ API pública

    def start(self, abrir: bool = True) -> None:
        """Arranca el servidor en un hilo daemon y espera a que esté sirviendo."""
        if self._hilo and self._hilo.is_alive():
            return
        config = uvicorn.Config(self.app, host="127.0.0.1", port=self.port,
                                log_level="warning", access_log=False)
        self._server = uvicorn.Server(config)
        self._loop = asyncio.new_event_loop()
        self._hilo = threading.Thread(target=self._correr, name="panel-web", daemon=True)
        self._hilo.start()

        # Esperamos hasta 10 s a que uvicorn diga que ya escucha en el puerto.
        limite = time.time() + 10
        while not self._server.started:
            if not self._hilo.is_alive():
                raise RuntimeError(f"El panel no pudo arrancar (¿el puerto {self.port} está ocupado?)")
            if time.time() > limite:
                raise RuntimeError("El panel tardó demasiado en arrancar")
            time.sleep(0.05)

        if abrir:
            self._abrir_navegador()

    def emit(self, evento: dict) -> None:
        """Manda un evento a todos los navegadores. Seguro desde cualquier hilo."""
        efimero = evento.get("tipo") in EFIMEROS
        if "ts" not in evento:
            # Marca de tiempo para que el panel muestre la hora real del evento.
            evento = {**evento, "ts": time.time()}
        texto = json.dumps(evento, ensure_ascii=False, default=str)
        loop = self._loop
        if loop is not None and loop.is_running():
            # El reparto (y el guardado en historial) se hace dentro del loop del
            # servidor, así no hay carreras con los navegadores que se conectan.
            # call_soon_threadsafe es seguro desde cualquier hilo (también el del audio).
            try:
                loop.call_soon_threadsafe(self._repartir, texto, not efimero)
            except RuntimeError:
                pass  # el loop se está cerrando (Ctrl+C): no pasa nada
        elif not efimero:
            # Todavía no arranca: solo lo guardamos para reenviarlo después.
            with self._candado:
                self._historial.append(texto)

    def stop(self) -> None:
        """Pide al servidor que se detenga (opcional; el hilo es daemon)."""
        if self._server is not None:
            self._server.should_exit = True

    # ------------------------------------------------------------ interno

    def _correr(self) -> None:
        """Cuerpo del hilo del servidor: su propio event loop."""
        asyncio.set_event_loop(self._loop)
        self._loop.create_task(self._bucle_metricas())
        try:
            self._loop.run_until_complete(self._server.serve())
        except SystemExit:
            # uvicorn hace sys.exit(1) si no puede abrir el puerto.
            pass
        except Exception:
            traceback.print_exc()

    def _repartir(self, texto: str, guardar: bool) -> None:
        """Corre en el loop del servidor: guarda y encola el evento a cada cliente."""
        if guardar:
            with self._candado:
                self._historial.append(texto)
        for cola in list(self._clientes):
            cola.put_nowait(texto)

    async def _bucle_metricas(self) -> None:
        """Cada segundo manda CPU y RAM. cpu_percent(interval=None) no bloquea."""
        psutil.cpu_percent(interval=None)  # la primera lectura siempre da 0, la descartamos
        while True:
            await asyncio.sleep(1)
            try:
                evento = {
                    "tipo": "metricas",
                    "cpu": float(psutil.cpu_percent(interval=None)),
                    "ram": float(psutil.virtual_memory().percent),
                    "t": time.time(),
                }
                # Las métricas NO se guardan en el historial (serían demasiadas).
                self._repartir(json.dumps(evento), False)
            except Exception:
                traceback.print_exc()

    def _llamar_on_input(self, mensaje: dict) -> None:
        """Llama on_input en un hilo nuevo para no bloquear el servidor.

        Un hilo por mensaje (y no una sola cola) para que un on_input que tarde
        mucho (por ejemplo, un turno completo del agente esperando confirmación)
        no impida que llegue el mensaje de "confirmar".
        """
        if self.on_input is None:
            return

        def trabajo():
            try:
                self.on_input(mensaje)
            except Exception:
                traceback.print_exc()

        threading.Thread(target=trabajo, name="panel-on-input", daemon=True).start()

    def _abrir_navegador(self) -> None:
        """Abre Edge en modo app (ventana sin barras); si no hay Edge, el navegador normal."""
        edge = _buscar_edge()
        if edge:
            try:
                subprocess.Popen([edge, f"--app={self.url}", "--window-size=1280,800"])
                return
            except OSError:
                pass
        webbrowser.open(self.url)

    async def _enviar(self, ws: WebSocket, cola: asyncio.Queue) -> None:
        """Saca eventos de la cola de un cliente y se los manda, en orden."""
        try:
            while True:
                texto = await cola.get()
                await ws.send_text(texto)
        except Exception:
            # El navegador se desconectó; el lector de mensajes se encarga de limpiar.
            pass

    def _crear_app(self) -> FastAPI:
        app = FastAPI(title="Primo Técnico - panel")

        @app.get("/")
        async def inicio():
            # Se lee en cada petición: si editas el HTML basta con recargar.
            try:
                html = INDEX_HTML.read_text(encoding="utf-8")
            except OSError:
                html = "<h1>Falta panel/index.html</h1>"
            return HTMLResponse(html, headers={"Cache-Control": "no-store"})

        @app.websocket("/ws")
        async def canal(ws: WebSocket):
            await ws.accept()
            cola: asyncio.Queue = asyncio.Queue()
            # Primero el historial (para reconstruir la pantalla) y una marca de fin.
            with self._candado:
                for texto in self._historial:
                    cola.put_nowait(texto)
            cola.put_nowait(json.dumps({"tipo": "replay_fin"}))
            self._clientes.add(cola)
            envio = asyncio.create_task(self._enviar(ws, cola))
            try:
                while True:
                    crudo = await ws.receive_text()
                    try:
                        mensaje = json.loads(crudo)
                    except ValueError:
                        continue
                    if not isinstance(mensaje, dict):
                        continue
                    if mensaje.get("tipo") == "confirmar":
                        # Ocultar la tarjeta de confirmación en todos los navegadores.
                        self._repartir(json.dumps({"tipo": "pendiente", "acciones": []}), True)
                    self._llamar_on_input(mensaje)
            except WebSocketDisconnect:
                pass
            except Exception:
                pass
            finally:
                self._clientes.discard(cola)
                envio.cancel()

        return app


if __name__ == "__main__":
    # Prueba mínima: python panel.py  (para la demo completa usa demo_panel.py)
    p = Panel(on_input=lambda m: print("Del navegador:", m))
    p.start()
    print(f"Panel en {p.url}  (Ctrl+C para salir)")
    p.emit({"tipo": "agente", "texto": "Hola, soy Primo Técnico. ¿Qué le pasa a tu compu?"})
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
