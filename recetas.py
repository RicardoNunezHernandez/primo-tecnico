"""Recetas: arreglos reales ya escritos que el router de reglas propone SIN Gemini.

Cada receta es solo un ejecutar_comando con su explicación (motivo), un comando de
solo lectura para comprobar antes y después (comprobar) y lo que el Verificador espera
ver. Igual que cualquier comando, pasan por la Guardia y esperan el «sí».

  impresora  «la impresora no imprime»   -> lee el servicio y las impresoras (solo lectura)
                                          -> propone reiniciar la cola de impresión (admin)
  red        «sigue sin internet»         -> renovar la conexión; si tampoco, winsock reset
  audio      «no suena nada» sin silencio -> reiniciar el servicio de sonido (admin)
  arranque   «tarda en prender»           -> lee lo que arranca solo -> quitar UNO de HKCU\\Run
  sistema    «Windows está dañado»        -> lee errores del sistema -> sfc /scannow (admin)
"""
from __future__ import annotations

import json
import re

RUN_HKCU = r"HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"

# ---------------------------------------------------------------- diagnósticos (solo lectura)
DIAGNOSTICOS = {
    "imp_servicio": {"comando": "Get-Service -Name Spooler | Select-Object -ExpandProperty Status",
                     "motivo": "Ver si la cola de impresión de Windows está funcionando"},
    "imp_impresoras": {"comando": "Get-Printer | Select-Object Name,PrinterStatus,WorkOffline,JobCount | ConvertTo-Json -Compress",
                       "motivo": "Ver las impresoras instaladas y si tienen documentos atorados"},
    "arr_usuario": {"comando": f"Get-ItemProperty -Path '{RUN_HKCU}' | Select-Object -Property * -ExcludeProperty PS* | ConvertTo-Json -Compress",
                    "motivo": "Ver qué programas de tu cuenta arrancan solos al prender"},
    "arr_todos": {"comando": "Get-CimInstance Win32_StartupCommand | Select-Object Name,Location | ConvertTo-Json -Compress",
                  "motivo": "Ver todos los programas que arrancan solos"},
    "sis_eventos": {"comando": "Get-WinEvent -FilterHashtable @{LogName='System'; Level=1,2} -MaxEvents 30 | "
                               "Select-Object @{n='Fecha';e={'{0:yyyy-MM-dd}' -f $_.TimeCreated}},ProviderName,Id | ConvertTo-Json -Compress",
                    "motivo": "Ver los errores recientes que registró Windows"},
}
PLAN = {  # síntoma -> claves de DIAGNOSTICOS que se corren en paralelo
    "impresora": ["imp_servicio", "imp_impresoras"],
    "arranque": ["arr_usuario", "arr_todos"],
    "sistema": ["sis_eventos"],
}

COMPROBAR_SPOOLER = "Get-Service -Name Spooler | Select-Object -ExpandProperty Status"
COMPROBAR_AUDIO = "Get-Service -Name Audiosrv | Select-Object -ExpandProperty Status"
COMPROBAR_INTERNET = "Test-Connection -ComputerName 8.8.8.8 -Count 1 -Quiet"

SIGUE = r"sigue sin|todavia (no|sin)|aun (no|sin)|ya (lo )?intente|sigue igual|otra vez sin|sigue fallando"
NO_SUENA = r"no se oye|no suena|sin sonido|no escucho|ya no se escucha|no hay sonido"
# programas que no conviene quitar del arranque (antivirus, controladores de audio/video/touchpad)
NO_QUITAR = re.compile(r"defender|securityhealth|eset|egui|avast|avg|norton|mcafee|kaspersky|bitdefender|malware"
                       r"|realtek|rtk|nvidia|amd|radeon|intel|igfx|synaptics|elan|audio|sound|primo", re.I)


def _cmd(args: dict, receta: dict) -> dict:
    return {"nombre": "ejecutar_comando", "args": args, "receta": receta}


def reiniciar_cola(atorados: int = 0) -> dict:
    if atorados:
        comando = "Get-Printer | Get-PrintJob | Remove-PrintJob; Restart-Service -Name Spooler -Force"
        motivo = (f"Cancelar {'el documento atorado' if atorados == 1 else f'los {atorados} documentos atorados'} "
                  "y reiniciar la cola de impresión")
    else:
        comando, motivo = "Restart-Service -Name Spooler -Force", "Reiniciar la cola de impresión de Windows"
    return _cmd({"comando": comando, "motivo": motivo, "administrador": True, "comprobar": COMPROBAR_SPOOLER},
                {"id": "impresora", "esperado": r"^running\b",
                 "frase_ok": "el comando terminó sin errores y la cola de impresión está funcionando (Running)",
                 "frase_mal": "la cola de impresión no quedó funcionando"})


def renovar_conexion() -> dict:
    return _cmd({"comando": "ipconfig /release; ipconfig /renew",
                 "motivo": "Renovar la conexión a internet (pedirle al módem una dirección nueva)",
                 "administrador": False, "comprobar": COMPROBAR_INTERNET},
                {"id": "red_renovar", "sintomas": ["red"], "siguiente": "red_winsock"})


def reparar_winsock() -> dict:
    return _cmd({"comando": "netsh winsock reset", "motivo": "Reparar la configuración de red de Windows",
                 "administrador": True},
                {"id": "red_winsock", "sintomas": ["red"],
                 "nota": "el cambio se nota hasta que reinicies la compu"})


def reiniciar_audio() -> dict:
    return _cmd({"comando": "Restart-Service -Name Audiosrv -Force", "motivo": "Reiniciar el servicio de sonido de Windows",
                 "administrador": True, "comprobar": COMPROBAR_AUDIO},
                {"id": "audio_servicio", "esperado": r"^running\b",
                 "frase_ok": "el comando terminó sin errores y el servicio de sonido está funcionando (Running)",
                 "frase_mal": "el servicio de sonido no quedó funcionando"})


def quitar_del_arranque(nombre: str) -> dict:
    esc = nombre.replace("'", "''")
    return _cmd({"comando": f"Remove-ItemProperty -Path '{RUN_HKCU}' -Name '{esc}'",
                 "motivo": f"Quitar «{nombre}» de los programas que arrancan solos (sigue instalado)",
                 "administrador": False, "comprobar": DIAGNOSTICOS["arr_usuario"]["comando"]},
                {"id": "arranque", "no_contiene": nombre,
                 "frase_ok": f"«{nombre}» ya no arranca solo al prender; sigue instalado y lo puedo regresar",
                 "frase_mal": f"«{nombre}» sigue en la lista de arranque"})


def revisar_windows() -> dict:
    return _cmd({"comando": "sfc /scannow", "motivo": "Revisar y reparar los archivos de Windows",
                 "administrador": True},
                {"id": "sfc", "sfc": True})


RECETAS = {"red_renovar": renovar_conexion, "red_winsock": reparar_winsock}


def todos_los_comandos() -> list[str]:
    """Para que la Guardia los analice de antemano (la demo no espera)."""
    cmds = [d["comando"] for d in DIAGNOSTICOS.values()]
    for p in (reiniciar_cola(0), reiniciar_cola(2), renovar_conexion(), reparar_winsock(), reiniciar_audio(),
              revisar_windows()):
        cmds.append(p["args"]["comando"])
        if p["args"].get("comprobar"):
            cmds.append(p["args"]["comprobar"])
    return cmds


# ---------------------------------------------------------------- lectura de los diagnósticos

def _json(res: dict | None):
    if not isinstance(res, dict) or not res.get("ok"):
        return None
    texto = (res.get("salida") or "").strip()
    if not texto:
        return []
    try:
        return json.loads(texto)
    except ValueError:
        return None


def _lista(x) -> list:
    if x is None:
        return []
    return x if isinstance(x, list) else [x]


def analizar(resultados: dict, queja: str = "") -> tuple[list[str], list[str], list[dict]]:
    """Hallazgos, causas y propuestas a partir de los diagnósticos de las recetas."""
    hallazgos, causas, propuestas = [], [], []
    # ---- impresora
    serv = resultados.get("imp_servicio")
    imps = resultados.get("imp_impresoras")
    if serv is not None or imps is not None:
        estado = ((serv or {}).get("salida") or "").strip().splitlines()[:1]
        estado = estado[0].strip().lower() if estado else ""
        lista = [x for x in _lista(_json(imps)) if isinstance(x, dict)]
        atorados = sum(int(x.get("JobCount") or 0) for x in lista)
        fuera = [x.get("Name") for x in lista if x.get("WorkOffline")]
        if estado and estado != "running":
            hallazgos.append("la cola de impresión de Windows está detenida")
            causas.append("cola de impresión detenida")
        elif estado == "running":
            hallazgos.append("la cola de impresión de Windows está prendida")
        if imps is not None and _json(imps) is not None and not lista:
            hallazgos.append("no veo ninguna impresora instalada; hay que agregarla en la Configuración")
            causas.append("sin impresora instalada")
            propuestas.append({"nombre": "abrir_configuracion", "args": {"pagina": "impresoras"}})
        else:
            if lista:
                hallazgos.append(f"hay {len(lista)} impresora{'s' if len(lista) != 1 else ''} instalada"
                                 f"{'s' if len(lista) != 1 else ''}")
            if fuera:
                hallazgos.append(f"«{fuera[0]}» está marcada como «sin conexión»: revisa que esté prendida y conectada")
            if atorados:
                hallazgos.append(f"hay {atorados} documento{'s' if atorados != 1 else ''} atorado{'s' if atorados != 1 else ''} esperando")
                causas.append("documentos atorados en la cola de impresión")
            elif lista:
                hallazgos.append("no hay documentos atorados")
            if not causas:
                causas.append("la impresora no imprime")
            propuestas.append(reiniciar_cola(atorados))
    # ---- arranque
    usuario = resultados.get("arr_usuario")
    todos = resultados.get("arr_todos")
    if usuario is not None or todos is not None:
        propios = _json(usuario)
        propios = propios if isinstance(propios, dict) else {}
        nombres = [k for k in propios if not str(k).lower().startswith("ps")]
        total = len([x for x in _lista(_json(todos)) if isinstance(x, dict)]) or len(nombres)
        if total:
            muestra = ", ".join(nombres[:3]) if nombres else ""
            hallazgos.append(f"arrancan solos {total} programas al prender" + (f" (de tu cuenta: {muestra})" if muestra else ""))
            causas.append("muchos programas al arrancar")
        else:
            hallazgos.append("casi no hay programas que arranquen solos")
        candidatos = [n for n in nombres if not NO_QUITAR.search(f"{n} {propios.get(n, '')}")]
        if candidatos:
            propuestas.append(quitar_del_arranque(candidatos[0]))
        elif total:
            hallazgos.append("los que arrancan solos son de Windows o del antivirus; esos mejor no los toco")
            propuestas.append({"nombre": "abrir_configuracion", "args": {"pagina": "inicio"}})
    # ---- sistema
    eventos = resultados.get("sis_eventos")
    if eventos is not None:
        lista = [x for x in _lista(_json(eventos)) if isinstance(x, dict)]
        if lista:
            hallazgos.append(f"Windows registró {len(lista)} errores del sistema hace poco")
        elif (eventos or {}).get("ok") is False and re.search(r"no se encontraron|no events", (eventos or {}).get("error", ""), re.I):
            hallazgos.append("Windows no registró errores graves últimamente")
        causas.append("posibles archivos de Windows dañados")
        propuestas.append(revisar_windows())
    return hallazgos, causas, propuestas
