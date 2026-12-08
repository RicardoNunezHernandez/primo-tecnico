"""Servidor MCP de Primo Técnico (transporte stdio).

Expone las MISMAS herramientas que usa el agente de voz (herramientas.HERRAMIENTAS)
para que cualquier cliente MCP (MCP Inspector, una app de escritorio, otro agente...) pueda
diagnosticar la PC. Las reglas de seguridad no cambian por venir de otro cliente:

  1. Toda llamada pasa primero por la Guardia (guardia.revisar).
  2. bloqueado     -> se responde {"estado": "bloqueado", ...} y NO se ejecuta.
  3. pide_permiso  -> si confirmo es false se responde {"estado": "pide_permiso", ...}
                      y NO se ejecuta; el cliente debe preguntarle al usuario y volver
                      a llamar con confirmo=true solo si dijo que sí.
  4. permitido     -> se ejecuta con herramientas.ejecutar.
  5. Cada llamada queda en bitacora.jsonl (tipo "mcp"), igual que en el agente.

Cómo correrlo (desde la carpeta primo_tecnico):
    .venv\\Scripts\\python.exe servidor_mcp.py
    (o "python servidor_mcp.py" con el entorno virtual activado)

Cómo inspeccionarlo con MCP Inspector:
    npx @modelcontextprotocol/inspector .venv\\Scripts\\python.exe servidor_mcp.py

Para una app de escritorio u otro cliente, en su configuración de servidores MCP:
    "primo-tecnico": {
        "command": "C:\\\\...\\\\primo_tecnico\\\\.venv\\\\Scripts\\\\python.exe",
        "args": ["C:\\\\...\\\\primo_tecnico\\\\servidor_mcp.py"]
    }

Nota: el servidor habla JSON-RPC por stdout; nada del código debe imprimir ahí.
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Annotated, Any

from pydantic import Field

try:  # mcp 2.x: FastMCP se renombró a MCPServer
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

import config
import guardia
from herramientas import HERRAMIENTAS, ejecutar

mcp = FastMCP(
    "primo-tecnico",
    instructions=(
        "Primo Técnico diagnostica una PC con Windows de un familiar. Primero diagnostica con las "
        "herramientas de lectura. Las acciones (cerrar_proceso, ajustar_audio, limpiar_temporales, "
        "ajustar_brillo, reparar_dns, tomar_captura, avisar_al_primo, ejecutar_comando) pasan por la Guardia: si responden "
        "estado 'pide_permiso', pregúntale al usuario y vuelve a llamar con confirmo=true SOLO si dijo "
        "que sí. Si responden 'bloqueado', no insistas: explica el motivo. Si ninguna herramienta lo "
        "puede arreglar, dilo y usa abrir_configuracion con la página exacta para que la persona lo haga. "
        "ejecutar_comando corre una línea de PowerShell: los comandos de solo lectura de la lista blanca "
        "corren directo; los que cambian algo piden permiso (muéstrale a la persona el comando exacto); "
        "los peligrosos salen bloqueados aunque confirmo sea true."
    ),
)

# ---------------------------------------------------------------- ejecución segura

# Un solo hilo dedicado para ejecutar las herramientas: el audio usa COM (pycaw) y COM
# debe inicializarse en el hilo que lo usa. Además así las acciones nunca se pisan.
def _iniciar_com() -> None:
    try:
        import comtypes
        comtypes.CoInitialize()
    except Exception:
        pass


_hilo = ThreadPoolExecutor(max_workers=1, thread_name_prefix="primo-mcp", initializer=_iniciar_com)
_candado_bitacora = threading.Lock()


def _bitacora(evento: dict) -> None:
    """Agrega una línea a bitacora.jsonl con el mismo formato que agente.py."""
    evento = {**evento, "ts": round(time.time(), 2)}
    with _candado_bitacora:
        try:
            with open(config.BITACORA, "a", encoding="utf-8") as f:
                f.write(json.dumps(evento, ensure_ascii=False, default=str) + "\n")
        except OSError:
            pass


def _con_guardia(nombre: str, args: dict[str, Any], confirmo: bool = False) -> dict:
    """Guardia -> (permiso) -> ejecutar -> bitácora. Corre en el hilo dedicado."""
    args = {k: v for k, v in args.items() if v is not None}
    d = guardia.revisar(nombre, args)
    evento = {"tipo": "mcp", "nombre": nombre, "args": args, "decision": d.decision, "motivo": d.motivo}
    if HERRAMIENTAS[nombre]["nivel"] in ("reversible", "irreversible", "comando"):
        evento["confirmo"] = bool(confirmo)

    if d.decision == "bloqueado":
        _bitacora({**evento, "ejecutado": False})
        return {"estado": "bloqueado", "motivo": d.motivo}

    if d.decision == "pide_permiso" and not confirmo:
        _bitacora({**evento, "ejecutado": False})
        respuesta = {"estado": "pide_permiso", "accion": d.descripcion, "motivo": d.motivo,
                     "nota": "Vuelve a llamar con confirmo=true solo si el usuario lo autorizó."}
        if nombre == "ejecutar_comando":
            respuesta.update(comando=args.get("comando"), administrador=d.administrador, riesgo=d.riesgo,
                             nota="Muéstrale a la persona el comando exacto y el riesgo; vuelve a llamar con "
                                  "confirmo=true solo si dijo que sí." + (" Windows le pedirá permiso de administrador."
                                                                          if d.administrador else ""))
        return respuesta
    if nombre == "ejecutar_comando" and d.extra.get("comprobar_descartado"):
        args = {k: v for k, v in args.items() if k != "comprobar"}

    resultado = ejecutar(nombre, args)
    _bitacora({**evento, "ejecutado": True})
    return resultado


async def _llamar(nombre: str, args: dict[str, Any] | None = None, confirmo: bool = False) -> dict:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_hilo, _con_guardia, nombre, args or {}, confirmo)


_LECTURA = ToolAnnotations.model_validate({"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False})
_REVERSIBLE = ToolAnnotations.model_validate({"readOnlyHint": False, "destructiveHint": False})
_IRREVERSIBLE = ToolAnnotations.model_validate({"readOnlyHint": False, "destructiveHint": True})

Confirmo = Annotated[bool, Field(description="true SOLO si el usuario ya dijo que sí a esta acción concreta.")]

# ---------------------------------------------------------------- lectura (se ejecutan sin preguntar)


@mcp.tool(annotations=_LECTURA)
async def diagnosticar_rendimiento() -> dict:
    """Mide CPU total, RAM, los 5 procesos que más consumen (nombre, PID, % de CPU, RAM, ruta y si se
    puede cerrar), los 3 que más memoria usan y los programas cuya ventana dice «No responde» (no_responden).

    Úsala primero cuando la computadora está lenta o un programa se trabó.
    """
    return await _llamar("diagnosticar_rendimiento")


@mcp.tool(annotations=_LECTURA)
async def revisar_audio() -> dict:
    """Lee el dispositivo de salida de audio, el volumen maestro (0-100), si está silenciado
    y qué aplicaciones están silenciadas en el mezclador (por ejemplo la música)."""
    return await _llamar("revisar_audio")


@mcp.tool(annotations=_LECTURA)
async def revisar_disco() -> dict:
    """Espacio libre en C: y tamaño de las carpetas de temporales permitidas ('demo' y 'usuario')."""
    return await _llamar("revisar_disco")


@mcp.tool(annotations=_LECTURA)
async def revisar_red() -> dict:
    """Revisa si hay adaptador de red activo, si hay internet (con latencia) y si funciona la resolución de nombres."""
    return await _llamar("revisar_red")


@mcp.tool(annotations=_LECTURA)
async def revisar_pantalla() -> dict:
    """Brillo actual de la pantalla (0-100) y si se puede ajustar desde aquí."""
    return await _llamar("revisar_pantalla")


@mcp.tool(annotations=_LECTURA)
async def buscar_ficha(
    consulta: Annotated[str, Field(description="La duda del usuario en sus palabras.")],
) -> dict:
    """Busca en las fichas de soporte (RAG con BM25) las 3 más relevantes para una duda.

    Cada ficha trae su id (Fxx) para citarla en la respuesta.
    """
    return await _llamar("buscar_ficha", {"consulta": consulta})


@mcp.tool()
async def historial_equipo(
    accion: Annotated[str, Field(description="'leer' (por defecto) o 'preferencia'.")] = "leer",
    clave: Annotated[str | None, Field(description="Nombre de la preferencia (solo con accion='preferencia').")] = None,
    valor: Annotated[str | None, Field(description="Valor de la preferencia (solo con accion='preferencia').")] = None,
) -> dict:
    """Memoria de largo plazo de esta computadora.

    Con accion='leer' devuelve los incidentes anteriores, las causas que se repiten en 30 días y
    las preferencias del usuario. Con accion='preferencia' guarda clave=valor.
    """
    return await _llamar("historial_equipo", {"accion": accion, "clave": clave, "valor": valor})


# ---------------------------------------------------------------- acciones (Guardia + permiso)


@mcp.tool(annotations=_IRREVERSIBLE)
async def cerrar_proceso(
    pid: Annotated[int, Field(description="PID del proceso a cerrar (sale en diagnosticar_rendimiento).")],
    confirmo: Confirmo = False,
) -> dict:
    """Cierra un programa del usuario por su PID. No se puede deshacer: lo no guardado se pierde.

    Partes de Windows, el antivirus, procesos de otros usuarios y el propio Primo Técnico
    siempre salen bloqueados. Sin confirmo=true solo devuelve qué se haría.
    """
    return await _llamar("cerrar_proceso", {"pid": pid}, confirmo)


@mcp.tool(annotations=_REVERSIBLE)
async def ajustar_audio(
    volumen: Annotated[int | None, Field(description="Volumen nuevo, de 0 a 100.")] = None,
    silenciado: Annotated[bool | None, Field(description="false para quitar el silencio (también a la música), true para silenciar.")] = None,
    confirmo: Confirmo = False,
) -> dict:
    """Cambia el volumen maestro (0-100) y/o quita o pone el silencio.

    Con silenciado=false también les quita el silencio a las aplicaciones silenciadas (la música).

    Es reversible: guarda el estado previo. Sin confirmo=true solo devuelve qué se haría.
    """
    return await _llamar("ajustar_audio", {"volumen": volumen, "silenciado": silenciado}, confirmo)


@mcp.tool(annotations=_REVERSIBLE)
async def limpiar_temporales(
    carpeta: Annotated[str, Field(description="'demo' o 'usuario' (únicas carpetas permitidas).")] = "demo",
    confirmo: Confirmo = False,
) -> dict:
    """Manda a la Papelera (nunca borra) los archivos de una carpeta de temporales permitida.

    Es reversible: se pueden recuperar de la Papelera. Sin confirmo=true solo devuelve qué se haría.
    """
    return await _llamar("limpiar_temporales", {"carpeta": carpeta}, confirmo)


@mcp.tool(annotations=_REVERSIBLE)
async def ajustar_brillo(
    nivel: Annotated[int, Field(description="Brillo nuevo, de 10 a 100 (menos de 10 se bloquea).")],
    confirmo: Confirmo = False,
) -> dict:
    """Cambia el brillo de la pantalla y guarda el valor anterior para deshacer.

    Sin confirmo=true solo devuelve qué se haría.
    """
    return await _llamar("ajustar_brillo", {"nivel": nivel}, confirmo)


@mcp.tool(annotations=_REVERSIBLE)
async def reparar_dns(confirmo: Confirmo = False) -> dict:
    """Limpia la memoria de direcciones de internet de Windows (caché DNS) y vuelve a medir la red.

    Sirve cuando hay red pero las páginas no abren. Sin confirmo=true solo devuelve qué se haría.
    """
    return await _llamar("reparar_dns", {}, confirmo)


@mcp.tool(annotations=ToolAnnotations.model_validate({"readOnlyHint": False, "destructiveHint": False,
                                                      "idempotentHint": True, "openWorldHint": False}))
async def abrir_configuracion(
    pagina: Annotated[str, Field(description="Una de: " + ", ".join(config.PAGINAS_CONFIG) + ".")],
) -> dict:
    """Abre una página de la Configuración de Windows para que la persona haga ahí el ajuste.

    Solo páginas de la lista blanca; cualquier otra cosa sale bloqueada. No cambia nada por sí sola.
    """
    return await _llamar("abrir_configuracion", {"pagina": pagina})


@mcp.tool(annotations=_REVERSIBLE)
async def tomar_captura(confirmo: Confirmo = False) -> dict:
    """Guarda una captura de toda la pantalla en Imágenes > Capturas Primo y devuelve la ruta.

    Sin confirmo=true solo devuelve qué se haría.
    """
    return await _llamar("tomar_captura", {}, confirmo)


@mcp.tool(annotations=_IRREVERSIBLE)
async def avisar_al_primo(
    mensaje: Annotated[str, Field(description="Nota breve para el primo de Sistemas.")],
    confirmo: Confirmo = False,
) -> dict:
    """Deja una nota para el primo de Sistemas cuando un problema se repite o no se puede resolver.

    Se guarda en el panel y, si está configurado, se manda por Telegram (no se puede deshacer).
    Sin confirmo=true solo devuelve qué se haría.
    """
    return await _llamar("avisar_al_primo", {"mensaje": mensaje}, confirmo)


@mcp.tool(annotations=ToolAnnotations.model_validate({"readOnlyHint": False, "destructiveHint": True,
                                                      "openWorldHint": False}))
async def ejecutar_comando(
    comando: Annotated[str, Field(description="UNA línea de PowerShell (máximo 1000 letras, sin saltos de línea).")],
    motivo: Annotated[str, Field(description="Para qué es, en palabras sencillas para la persona.")],
    administrador: Annotated[bool, Field(description="true solo si de verdad necesita administrador (Windows pedirá permiso).")] = False,
    comprobar: Annotated[str | None, Field(description="Opcional: comando de SOLO LECTURA para comprobar antes y después.")] = None,
    confirmo: Confirmo = False,
) -> dict:
    """Terminal con correa: ejecuta una línea de PowerShell en esta computadora.

    La Guardia la clasifica en código: los comandos de solo lectura de su lista blanca (Get-Service,
    Get-Printer, ipconfig, ...) corren directo; los que cambian algo devuelven estado 'pide_permiso'
    con el comando exacto y el riesgo; los peligrosos (formatear, borrar carpetas del sistema, apagar
    el antivirus, descargar y ejecutar, crear usuarios...) salen 'bloqueado' aunque confirmo sea true.
    Devuelve {ok, codigo, salida, error, segundos, administrador, comando}.
    """
    return await _llamar("ejecutar_comando", {"comando": comando, "motivo": motivo, "administrador": administrador,
                                              "comprobar": comprobar}, confirmo)


# ---------------------------------------------------------------- recurso


@mcp.resource("fichas://lista", name="fichas", mime_type="application/json",
              description="Lista de fichas de soporte (id y título).")
def lista_fichas() -> str:
    """Ids y títulos de todas las fichas de soporte del RAG."""
    import rag
    with open(rag.RUTA_FICHAS, encoding="utf-8") as f:
        fichas = json.load(f)
    return json.dumps([{"id": x["id"], "titulo": x["titulo"]} for x in fichas], ensure_ascii=False)


if __name__ == "__main__":
    mcp.run()  # stdio por defecto
