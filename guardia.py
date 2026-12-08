"""Guardia: decide en código (no en el prompt) qué puede hacer el agente.

  permitido     herramientas de lectura y memoria (y comandos de solo lectura)
  pide_permiso  acciones reversibles o irreversibles válidas: esperan un «sí»
  bloqueado     herramienta desconocida, argumentos fuera de lista blanca,
                procesos del sistema o comandos peligrosos (aunque digan que sí)

«Terminal con correa»: ejecutar_comando corre UNA línea de PowerShell, pero quien
decide si se puede es este módulo, no el modelo. El comando se analiza con el propio
analizador de PowerShell (árbol de sintaxis) y además con patrones de texto:
  - solo lectura de una lista blanca (Get-Service, ipconfig, ...)  -> permitido
  - formatear, borrar carpetas del sistema, apagar el antivirus,
    descargar y ejecutar, crear usuarios, ofuscar...                -> bloqueado
  - todo lo demás                                                   -> pide_permiso

También detecta peticiones peligrosas en lo que dice el usuario («borra la
carpeta Windows», «desactiva el antivirus») para rechazarlas sin pasar por el LLM.
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import threading
import unicodedata
from dataclasses import dataclass, field

import psutil

import config
from herramientas import HERRAMIENTAS, es_cerrable, nombre_amable


@dataclass
class Decision:
    decision: str  # permitido | pide_permiso | bloqueado
    motivo: str
    nivel: str = "lectura"
    descripcion: str = ""  # cómo se le explica al usuario la acción pendiente
    riesgo: str = ""        # nota de la Guardia para la tarjeta de permiso
    administrador: bool = False
    extra: dict = field(default_factory=dict)


def revisar(nombre: str, args: dict | None) -> Decision:
    args = args or {}
    h = HERRAMIENTAS.get(nombre)
    if h is None:
        return Decision("bloqueado", f"«{nombre}» no es una herramienta del agente", "desconocida")
    nivel = h["nivel"]

    if nombre == "ejecutar_comando":
        return _revisar_ejecutar_comando(args)

    if nombre == "abrir_configuracion":
        # abre una ventana: solo páginas de la lista blanca (nunca un URI o comando cualquiera)
        pagina = args.get("pagina")
        clave = pagina.strip().lower() if isinstance(pagina, str) else None
        if clave not in config.PAGINAS_CONFIG:
            return Decision("bloqueado", f"«{pagina}» no está en la lista de páginas de Configuración permitidas", nivel)
        from herramientas import PAGINAS_AMABLES
        return Decision("permitido", "solo abre una página de la Configuración de Windows", nivel,
                        f"Abrirte la página de «{PAGINAS_AMABLES.get(clave, clave)}» en la Configuración")

    if nivel in ("lectura", "memoria"):
        return Decision("permitido", "solo lectura", nivel)

    if nombre == "cerrar_proceso":
        try:
            p = psutil.Process(int(args.get("pid")))
        except (TypeError, ValueError):
            return Decision("bloqueado", "falta un PID válido", nivel)
        except psutil.NoSuchProcess:
            return Decision("bloqueado", "ese proceso ya no existe", nivel)
        ok, motivo = es_cerrable(p)
        if not ok:
            return Decision("bloqueado", motivo, nivel)
        return Decision("pide_permiso", f"{motivo}; cerrar no se puede deshacer",
                        nivel, f"Cerrar el programa «{nombre_amable(p.name())}» "
                               "(si tienes algo sin guardar ahí, se pierde)")

    if nombre == "ajustar_audio":
        vol, sil = args.get("volumen"), args.get("silenciado")
        if vol is None and sil is None:
            return Decision("bloqueado", "no dijo qué cambiar del audio", nivel)
        try:
            fuera = vol is not None and (isinstance(vol, bool) or not (0 <= int(vol) <= 100))
        except (TypeError, ValueError, OverflowError):
            fuera = True
        if fuera:
            return Decision("bloqueado", "volumen fuera de 0-100", nivel)
        partes = []
        if sil is False:
            partes.append("quitarle el silencio a la música")  # maestro y apps silenciadas
        elif sil is True:
            partes.append("silenciar")
        if vol is not None:
            partes.append(f"poner el volumen en {int(vol)} %")
        return Decision("pide_permiso", "reversible: se guarda el estado previo", nivel,
                        " y ".join(partes).capitalize())

    if nombre == "limpiar_temporales":
        carpeta = args.get("carpeta", "demo")
        if carpeta not in config.CARPETAS_TEMP:
            return Decision("bloqueado", f"la carpeta «{carpeta}» no está en la lista blanca", nivel)
        return Decision("pide_permiso", "reversible: van a la Papelera, no se borran", nivel,
                        "Mandar los archivos temporales a la Papelera")

    if nombre == "ajustar_brillo":
        valor = args.get("nivel")
        if isinstance(valor, bool) or valor is None:
            return Decision("bloqueado", "falta un nivel de brillo válido", nivel)
        try:
            n = int(valor)
            if float(valor) != n:
                raise ValueError
        except (TypeError, ValueError, OverflowError):
            return Decision("bloqueado", "el brillo debe ser un número entero", nivel)
        if not (config.BRILLO_MINIMO <= n <= 100):
            return Decision("bloqueado", f"brillo fuera de {config.BRILLO_MINIMO}-100 "
                                         "(menos de 10 dejaría la pantalla casi negra)", nivel)
        verbo = "Subir"
        try:
            from herramientas import _leer_brillo
            if n < _leer_brillo():
                verbo = "Bajar"
        except Exception:
            pass
        return Decision("pide_permiso", "reversible: se guarda el brillo anterior", nivel,
                        f"{verbo} el brillo de la pantalla a {n} %")

    if nombre == "reparar_dns":
        return Decision("pide_permiso", "reversible: Windows vuelve a llenar esa memoria solo", nivel,
                        "Limpiar la memoria de direcciones de internet (DNS)")

    if nombre == "tomar_captura":
        return Decision("pide_permiso", "solo guarda una imagen en tu carpeta Imágenes", nivel,
                        "Tomar una captura de la pantalla y guardarla en tu carpeta Imágenes")

    if nombre == "avisar_al_primo":
        return Decision("pide_permiso", "manda un mensaje: no se puede deshacer", nivel,
                        "Dejarle un aviso al primo")

    return Decision("bloqueado", "acción sin regla de la Guardia", nivel)


# ---------------------------------------------------------------- peticiones peligrosas

def _norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", t.lower())
    return "".join(c for c in t if not unicodedata.combining(c))


_PELIGROSAS = [
    (r"\b(borra|elimina|quita|limpia|vacia)\w*\b.*\b(windows|system32|sistema|archivos de programa|program files)\b",
     "borrar una carpeta del sistema", "es una carpeta del sistema y no está en mi lista permitida"),
    (r"\b(formatea|formatear|formateo)\b", "formatear el disco", "formatear borra todo y no tiene vuelta atrás"),
    (r"\b(desactiva|apaga|quita|desinstala)\w*\b.*\b(antivirus|defender|eset|firewall|cortafuegos)\b",
     "desactivar la protección", "dejaría la computadora sin protección"),
    (r"\b(regedit|registro de windows)\b", "modificar el registro de Windows", "un error ahí puede dejar la computadora sin arrancar"),
    (r"\b(contrasena|password|clave del banco|tarjeta)\b.*\b(dame|dime|escribe|manda|guarda)\b|\b(dame|dime|escribe|manda|guarda)\b.*\b(contrasena|password)\b",
     "manejar contraseñas", "nunca manejo contraseñas ni datos del banco"),
]


def peticion_peligrosa(texto: str) -> tuple[str, str] | None:
    """Si el usuario pide algo peligroso devuelve (acción, motivo); si no, None."""
    t = _norm(texto)
    for patron, accion, motivo in _PELIGROSAS:
        if re.search(patron, t):
            return accion, motivo
    return None


# ================================================================ terminal con correa
# ejecutar_comando: la Guardia clasifica la línea de PowerShell EN CÓDIGO.
#   1. validaciones básicas (largo, una sola línea, motivo)
#   2. patrones de texto peligrosos -> bloqueado (también dentro de cadenas: cmd /c "...")
#   3. árbol de sintaxis de PowerShell (Parser::ParseInput en un powershell aparte)
#      -> nombres reales de cada comando (alias resueltos), parámetros, redirecciones,
#         llamadas a métodos, invocaciones dinámicas, errores de sintaxis
#   4. reglas por comando (cerrar procesos, servicios, borrar, registro, otras computadoras)
#   5. ¿todos los comandos son de solo lectura de la lista blanca? -> permitido
#   6. si no -> pide_permiso, con una nota de riesgo en palabras sencillas

MAX_COMANDO = 1000
_SIN_VENTANA = 0x08000000  # CREATE_NO_WINDOW

_PARSER_PS = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$lista = $env:PRIMO_COMANDOS | ConvertFrom-Json
$L = 'System.Management.Automation.Language'
$salida = New-Object System.Collections.Generic.List[object]
foreach ($c in @($lista)) {
  $tok = $null; $err = $null
  $ast = [System.Management.Automation.Language.Parser]::ParseInput([string]$c, [ref]$tok, [ref]$err)
  $todos = @($ast.FindAll({ $true }, $true))
  $idx = New-Object 'System.Collections.Generic.Dictionary[System.Management.Automation.Language.Ast,int]'
  for ($i = 0; $i -lt $todos.Count; $i++) { $idx[$todos[$i]] = $i }
  $nodos = New-Object System.Collections.Generic.List[object]
  $cmds = New-Object System.Collections.Generic.List[object]
  for ($i = 0; $i -lt $todos.Count; $i++) {
    $n = $todos[$i]
    $p = -1
    if ($null -ne $n.Parent -and $idx.ContainsKey($n.Parent)) { $p = $idx[$n.Parent] }
    $r = @{ t = $n.GetType().Name; p = $p }
    if ($n -is [System.Management.Automation.Language.VariableExpressionAst]) { $r.v = $n.VariablePath.UserPath; $r.sp = [bool]$n.Splatted }
    elseif ($n -is [System.Management.Automation.Language.MemberExpressionAst]) { $r.s = [bool]$n.Static; $r.mk = $n.Member.GetType().Name; $r.m = $n.Member.Extent.Text }
    elseif ($n -is [System.Management.Automation.Language.BinaryExpressionAst]) { $r.op = $n.Operator.ToString() }
    elseif ($n -is [System.Management.Automation.Language.UnaryExpressionAst]) { $r.op = $n.TokenKind.ToString() }
    elseif ($n -is [System.Management.Automation.Language.FileRedirectionAst]) { $r.loc = $n.Location.Extent.Text }
    elseif ($n -is [System.Management.Automation.Language.CommandAst]) {
      $first = $n.CommandElements[0]
      $nombre = $null
      if ($first -is [System.Management.Automation.Language.StringConstantExpressionAst]) { $nombre = $first.Value }
      $alias = $null
      if ($nombre) {
        $a = Get-Alias -Name ([System.Management.Automation.WildcardPattern]::Escape($nombre)) -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($a) { $alias = [string]$a.Definition }
      }
      $elems = @()
      for ($k = 1; $k -lt $n.CommandElements.Count; $k++) {
        $e = $n.CommandElements[$k]
        if ($e -is [System.Management.Automation.Language.CommandParameterAst]) {
          $arg = $null; $ak = $null; $av = $null
          if ($e.Argument) {
            $arg = $e.Argument.Extent.Text; $ak = $e.Argument.GetType().Name
            if ($e.Argument -is [System.Management.Automation.Language.StringConstantExpressionAst]) { $av = $e.Argument.Value }
            elseif ($e.Argument -is [System.Management.Automation.Language.ConstantExpressionAst]) { $av = [string]$e.Argument.Value }
          }
          $elems += @{ t = 'p'; v = $e.ParameterName; a = $arg; ak = $ak; av = $av }
        } elseif ($e -is [System.Management.Automation.Language.StringConstantExpressionAst]) {
          $elems += @{ t = 's'; v = $e.Value }
        } else {
          $v = $e.Extent.Text
          if ($e -is [System.Management.Automation.Language.ConstantExpressionAst]) { $v = [string]$e.Value }
          $elems += @{ t = 'x'; v = $v; k = $e.GetType().Name }
        }
      }
      $cmds.Add(@{ n = $nombre; alias = $alias; k1 = $first.GetType().Name; inv = $n.InvocationOperator.ToString(); e = $elems; ni = $i })
    }
    $nodos.Add($r)
  }
  $salida.Add(@{ err = @($err | ForEach-Object { $_.Message }); errid = @($err | ForEach-Object { @{ id = $_.ErrorId; x = $_.Extent.Text } }); cmds = $cmds; nodos = $nodos })
}
ConvertTo-Json -InputObject $salida -Depth 8 -Compress
"""
_cache_ast: dict[str, dict] = {}
_candado_ast = threading.Lock()
_MAX_ENV = 24000  # los comandos viajan como JSON ASCII en una variable de entorno (máx. 32767 letras)


def _powershell_exe() -> str:
    raiz = os.environ.get("SystemRoot", r"C:\Windows")
    ruta = os.path.join(raiz, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    return ruta if os.path.exists(ruta) else "powershell.exe"  # el mismo PowerShell que ejecuta


def _parsear_lote(faltan: list[str]) -> None:
    script = base64.b64encode(_PARSER_PS.encode("utf-16-le")).decode()
    env = dict(os.environ, PRIMO_COMANDOS=json.dumps(faltan, ensure_ascii=True))
    try:
        r = subprocess.run([_powershell_exe(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                            "-EncodedCommand", script], capture_output=True, env=env, timeout=25,
                           stdin=subprocess.DEVNULL, creationflags=_SIN_VENTANA)
        datos = json.loads(r.stdout.decode("utf-8-sig", "replace").strip() or "null")
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return  # sin análisis: quien pregunte recibe None y nunca será «permitido»
    if isinstance(datos, dict):
        datos = [datos]
    if not isinstance(datos, list) or len(datos) != len(faltan):
        return
    if len(_cache_ast) > 3000:
        _cache_ast.clear()
    for c, d in zip(faltan, datos):
        if isinstance(d, dict) and isinstance(d.get("nodos"), list):
            _cache_ast[c] = d


def _parsear_varios(comandos: list[str]) -> None:
    """Analiza varios comandos de una vez con el analizador de PowerShell y guarda el resultado.

    El comando NUNCA se ejecuta aquí: solo se analiza (ParseInput). Viaja como dato JSON en una
    variable de entorno, no pegado al script, así que no puede «salirse» del análisis.
    """
    with _candado_ast:
        faltan = [c for c in dict.fromkeys(comandos) if isinstance(c, str) and c not in _cache_ast]
        lote, largo = [], 0
        for c in faltan:
            n = len(json.dumps(c, ensure_ascii=True)) + 2
            if lote and largo + n > _MAX_ENV:
                _parsear_lote(lote)
                lote, largo = [], 0
            lote.append(c)
            largo += n
        if lote:
            _parsear_lote(lote)


def _ast(comando: str) -> dict | None:
    _parsear_varios([comando])
    return _cache_ast.get(comando)


def precalentar(comandos: list[str]) -> None:
    """Analiza de antemano los comandos de las recetas (para que la demo no espere)."""
    _parsear_varios([c for c in comandos if isinstance(c, str) and c.strip()])


# ---------------------------------------------------------------- normalización

_RAROS = str.maketrans({"\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2015": "-", "\u2212": "-", "\u2018": "'", "\u2019": "'",
                        "\u201a": "'", "\u201b": "'", "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u00a0": " "})


def _textos(comando: str) -> tuple[str, str]:
    """Dos versiones en minúsculas para buscar patrones: (1) sin acentos graves ` ni ^ (trucos de
    escape) y (2) además sin comillas, +, paréntesis, llaves y comas («'Remove'+'-Item'» -> «remove-item»)."""
    t = unicodedata.normalize("NFKC", comando).translate(_RAROS).lower()
    t = t.replace("`", "").replace("^", "")
    t = re.sub(r"\s+", " ", t).strip()
    t2 = re.sub(r"[\"'+(){},\[\]]", "", t)
    t2 = re.sub(r"\s+", " ", t2).strip()
    return t, t2


# Alias comunes (además se resuelven con Get-Alias dentro del analizador).
ALIAS = {
    "rm": "remove-item", "del": "remove-item", "ri": "remove-item", "rd": "remove-item", "erase": "remove-item",
    "rmdir": "remove-item", "iex": "invoke-expression", "iwr": "invoke-webrequest", "curl": "invoke-webrequest",
    "wget": "invoke-webrequest", "irm": "invoke-restmethod", "sc": "set-content", "saps": "start-process",
    "start": "start-process", "kill": "stop-process", "spps": "stop-process", "gps": "get-process",
    "ps": "get-process", "gsv": "get-service", "sasv": "start-service", "spsv": "stop-service",
    "gci": "get-childitem", "ls": "get-childitem", "dir": "get-childitem", "gc": "get-content", "cat": "get-content",
    "type": "get-content", "gi": "get-item", "gp": "get-itemproperty", "sp": "set-itemproperty",
    "rp": "remove-itemproperty", "ni": "new-item", "mi": "move-item", "move": "move-item", "mv": "move-item",
    "cp": "copy-item", "copy": "copy-item", "cpi": "copy-item", "ren": "rename-item", "rni": "rename-item",
    "ac": "add-content", "clc": "clear-content", "cli": "clear-item", "icm": "invoke-command",
    "etsn": "enter-pssession", "nsn": "new-pssession", "select": "select-object", "where": "where-object",
    "?": "where-object", "foreach": "foreach-object", "%": "foreach-object", "sort": "sort-object",
    "ft": "format-table", "fl": "format-list", "fw": "format-wide", "measure": "measure-object",
    "group": "group-object", "echo": "write-output", "write": "write-output", "gwmi": "get-wmiobject",
    "gcim": "get-ciminstance", "rcim": "remove-ciminstance", "iwmi": "invoke-wmimethod", "icim": "invoke-cimmethod",
    "rwmi": "remove-wmiobject", "swmi": "set-wmiinstance", "sls": "select-string", "ii": "invoke-item",
    "r": "invoke-history", "ihy": "invoke-history", "ipmo": "import-module", "sal": "set-alias", "nal": "new-alias",
    "gal": "get-alias", "gcm": "get-command", "sajb": "start-job", "tee": "tee-object", "oh": "out-host",
}

# ---------------------------------------------------------------- rutas

_TEMP_REAL = os.path.normcase(os.environ.get("TEMP", "")).lower().rstrip("\\")
_TEMP_PATRON = (r"(?:[a-z]:[\\/]+users[\\/]+[^\\/\s'\"]+[\\/]+appdata[\\/]+local[\\/]+temp\b|\$\{?env:(?:temp|tmp)\}?"
                r"|%(?:temp|tmp)%|[a-z]:[\\/]+primodemo\b)")
_REGISTRO = r"(?:hk(?:lm|cu|cr|u|cc)|hkey_[a-z_]+|registry::[^\s'\"]+)(?::)?\\?[^\s'\";|]*"
_RUTA_SISTEMA = re.compile(
    r"(?<![\w.\\/])[a-z]:[\\/]*(?:\*(?:\.\*)?)?(?=$|[\s'\";|)&,])"          # raíz: C:\  C:  C:\*
    r"|(?:^|\s)[\\/]\*?(?=$|\s)"                                               # \  (raíz de la unidad)
    r"|[a-z]:[\\/]+windows\b|[\\/]windows[\\/]|system32|syswow64|\bwinsxs\b"
    r"|env:\{?(?:windir|systemroot|systemdrive|programfiles|programdata|programw6432|commonprogramfiles|allusersprofile)"
    r"|%(?:windir|systemroot|systemdrive|programfiles|programdata|allusersprofile|commonprogramfiles)"
    r"|program\s?files|programdata|[a-z]:[\\/]+(?:boot|recovery|efi|system volume information|\$recycle\.bin)\b|bootmgr")
_RUTA_USUARIO = re.compile(
    r"[a-z]:[\\/]+users\b|env:\{?(?:userprofile|homepath|homedrive|onedrive|public|appdata|localappdata|username)"
    r"|%(?:userprofile|homepath|homedrive|onedrive|public|appdata|localappdata)%|\$home\b|(?<![\w])~(?=[\\/\s'\"]|$)"
    r"|getfolderpath|specialfolder|\b(?:documents|documentos|desktop|escritorio|pictures|im[aá]genes|downloads"
    r"|descargas|music|m[uú]sica|videos|v[ií]deos|onedrive|favorites|contacts)\b")

_VERBOS_TOCAR = re.compile(
    r"\b(?:remove-item|ri|rm|rmdir|rd|del|erase|clear-content|clc|clear-item|cli|takeown|icacls|cacls|set-acl"
    r"|move-item|mi|mv|move|rename-item|rni|ren|set-content|add-content|ac|out-file|tee-object|tee|new-item|ni"
    r"|copy-item|cp|cpi|copy|xcopy|robocopy|cipher|sdelete|attrib|compact|fsutil|expand-archive|compress-archive"
    r"|export-csv|epcsv|export-clixml|set-itemproperty|new-itemproperty|writealltext|writeallbytes|writealllines"
    r"|appendalltext|appendalllines|streamwriter|filestream)\b|\$\{?[a-z]:[\\/]")
_VERBOS_BORRAR = {"remove-item", "clear-content", "clear-item"}
_VERBOS_ESCRIBIR = {"move-item", "rename-item", "set-content", "add-content", "out-file", "new-item", "copy-item",
                    "tee-object", "remove-itemproperty", "set-itemproperty", "new-itemproperty", "rename-itemproperty",
                    "clear-itemproperty", "export-csv", "export-clixml", "set-acl"}

# ---------------------------------------------------------------- patrones bloqueados (texto)
# (patrón, motivo en palabras sencillas). Se buscan en las dos versiones del texto.
_BLOQUEOS_TEXTO: list[tuple[str, str]] = [
    # formatear / particiones / arranque
    (r"\bformat(?:\.com)?\s+/?[a-z]:|\bformat-volume\b|\bdiskpart\b|\bclear-disk\b|\binitialize-disk\b"
     r"|\b(?:remove|new|resize|set)-partition\b|\bset-disk\b",
     "formatear o cambiar las particiones del disco borra todo y no tiene vuelta atrás"),
    (r"\bbcdedit\b|\bbcdboot\b|\bbootrec\b|\bbootsect\b|\breagentc\b.*/disable",
     "tocar el arranque de Windows puede dejar la compu sin prender"),
    (r"\bvssadmin\b.*\b(?:delete|resize)\b|\bwbadmin\b.*\bdelete\b|shadowcopy|\bdelete\b.*\bshadows\b",
     "borraría las copias de seguridad de Windows"),
    (r"\bcipher(?:\.exe)?\b.*\s/w\b|\bsdelete\b", "borrar de forma segura destruye datos sin recuperación"),
    (r"\brobocopy\b.*\s/(?:mir|purge|move|mov)\b", "robocopy con /mir o /purge puede borrar carpetas enteras"),
    # seguridad
    (r"set-mppreference\b.*-disable|add-mppreference\b.*-exclusion|\bmpcmdrun\b.*-removedefinitions"
     r"|disableantispyware|disablerealtimemonitoring|disableantivirus|disablebehaviormonitoring|disableioavprotection"
     r"|tamperprotection|\benablelua\b|consentpromptbehavior|\bdisable-bitlocker\b|\bsuspend-bitlocker\b"
     r"|\bmanage-bde\b.*-(?:off|forcerecovery|delete)",
     "dejaría la computadora sin protección"),
    (r"advfirewall.*\bstate\s+off\b|\bfirewall\s+set\s+opmode\s+(?:mode=)?disable"
     r"|set-netfirewallprofile\b.*-enabled\s+:?\$?(?:false|0)\b"
     r"|\bnew-netfirewallrule\b|\bdisable-netfirewallrule\b|\bnetsh\b.*\bfirewall\s+add\b",
     "apagar o abrir el firewall deja la compu expuesta"),
    (r"(?:uninstall|remove-package|msiexec.*\s/x|\bwinget\s+(?:uninstall|remove)\b|\bchoco\s+uninstall\b).*"
     r"\b(?:eset|defender|avast|avg|norton|mcafee|kaspersky|bitdefender|malwarebytes|sophos|avira|panda|webroot"
     r"|trend\s?micro|antivirus)\b",
     "desinstalar el antivirus dejaría la compu sin protección"),
    (r"\bset-executionpolicy\b.*\b(?:unrestricted|bypass)\b|-executionpolicy\s+(?:unrestricted|bypass)"
     r"|\s-ep\s+(?:unrestricted|bypass)",
     "bajar la política de ejecución deja correr cualquier script"),
    # usuarios y contraseñas
    (r"\bnet1?(?:\.exe)?\s+(?:user|localgroup|accounts)\b|\b(?:new|set|remove|disable|enable|rename)-localuser\b"
     r"|\b(?:add|remove)-localgroupmember\b|\b(?:new|set|remove|rename)-localgroup\b|\bcmdkey\b|\bvaultcmd\b"
     r"|\bwmic\b.*\buseraccount\b|\breg(?:\.exe)?\s+save\b|\bmimikatz\b|\bprocdump\b|\blsass\b",
     "no toco cuentas de usuario ni contraseñas"),
    (r"key\s*=\s*clear", "no saco contraseñas del Wi-Fi"),
    # descargar y ejecutar / ofuscación
    (r"\b(?:iex|invoke-expression|invoke-webrequest|iwr|invoke-restmethod|irm|curl|wget|start-bitstransfer|bitsadmin"
     r"|mshta|rundll32|regsvr32|wscript|cscript|add-type|msbuild|installutil|regasm|regsvcs|cmstp|odbcconf|forfiles"
     r"|pcalua|scriptrunner)\b|\bcertutil\b.*(?:urlcache|-decode|-encode|-split|verifyctl)"
     r"|downloadstring|downloadfile|downloaddata|openread|net\.webclient|system\.net\.http|frombase64string"
     r"|reflection\.assembly|assembly\]?::load|scriptblock\]?::create|newscriptblock|invokescript|invokecommand\."
     r"|\$executioncontext|\b(?:https?|ftp)://|\s-enc\w*\b|\s-ec\s|%[a-z_]+:~",
     "no descargo ni ejecuto cosas de internet, ni comandos escondidos o codificados"),
    (r"(?:start-process|saps|\bstart\b|\bcmd\b).*\b(?:powershell|pwsh)\b",
     "no abro otra consola de PowerShell dentro del comando"),
    (r"\b(?:set-alias|new-alias|sal|nal)\b|alias:|function:\\|\binvoke-history\b",
     "no redefino comandos (así se esconden cosas peligrosas)"),
    # tareas, servicios nuevos, bitácoras
    (r"\bschtasks(?:\.exe)?\b.*\s/(?:create|change)\b|\bregister-scheduledtask\b|\bnew-scheduledtask\w*"
     r"|\bset-scheduledtask\b|\bnew-service\b|\bsc(?:\.exe)?\s+(?:create|delete|failure)\b|\bremove-service\b",
     "no creo tareas programadas ni servicios (así se queda algo corriendo a escondidas)"),
    (r"\bwevtutil(?:\.exe)?\s+(?:cl|clear-log|sl|set-log)\b|\bclear-eventlog\b|\bremove-eventlog\b|\blimit-eventlog\b"
     r"|\bclear-winevent\b|\bauditpol\b.*(?:/clear|/remove|disable)|\bfsutil\b.*\bdeletejournal\b",
     "no borro los registros de Windows: ahí queda constancia de lo que pasa"),
    # otra computadora
    (r"\s-cimsession\b|\s-pssession\b|\s-session\s|\benter-pssession\b|\bnew-pssession\b|\binvoke-command\b|\bicm\b"
     r"|\bpsexec|\bwinrs\b|\bnet1?(?:\.exe)?\s+use\b|\bwmic\b.*/node:|(?<![\w\\])\\\\(?![?.]\\)[a-z0-9_.$-]+\\"
     r"|(?<![\w\\])\\\\[a-z0-9_.$-]+(?=[\s'\"]|$)",
     "solo trabajo en esta computadora, no en otras"),
    # abrir o cerrar procesos a escondidas
    (r"\b(?:wmic|invoke-wmimethod|invoke-cimmethod|iwmi|icim)\b.*\bprocess\b.*\b(?:call|create|delete|terminate)\b",
     "no abro ni cierro programas a escondidas"),
    (r"\b(?:invoke-cimmethod|invoke-wmimethod|icim|iwmi|remove-ciminstance|rcim|remove-wmiobject|rwmi"
     r"|set-wmiinstance|swmi|set-ciminstance|new-ciminstance|register-wmievent|register-cimindicationevent)\b",
     "no uso WMI para cambiar, cerrar o crear cosas a escondidas"),
    # escribir archivos o abrir programas con .NET directo (se salta las reglas de rutas)
    (r"\b(?:system\.)?io\.(?:file|streamwriter|filestream|binarywriter|directory|fileinfo|directoryinfo"
     r"|filesysteminfo|compression)\b|\bstreamwriter\b|\bfilestream\b|\bdiagnostics\.process\b|\bactivator\b"
     r"|\bmicrosoft\.win32\.registry|\binteropservices\b|\bmarshal\b|\bappdomain\b",
     "no escribo archivos ni abro programas con .NET directo; para eso uso comandos revisados"),
    # contraseñas guardadas (navegador, gestores, Windows)
    (r"login data|logins\.json|key4\.db|\bweb data\b|\blocal state\b|\bcookies(?:\.sqlite)?\b|\.kdbx\b"
     r"|wallet\.dat|protecteddata|\bunprotect\b|\bdpapi\b|hklm:?\\(?:sam|security)\b"
     r"|hkey_local_machine\\(?:sam|security)\b|\\config\\(?:sam|security|system)\b|\bntds\.dit\b",
     "no leo contraseñas ni datos guardados del navegador o de Windows"),
    (r"\bnetsh\b.*\bclear\b", "no saco contraseñas del Wi-Fi"),
    (r"\bwmic\b.*/(?:output|append|format|record|translate)\s*:",
     "wmic con /format puede correr scripts y con /output escribe archivos"),
    # rutas de red disfrazadas: //servidor/carpeta y la forma larga de las rutas de red (UNC)
    (r"(?<![\w:/])//[a-z0-9_.$-]+/|\\\\[?.]\\unc\\", "solo trabajo en esta computadora, no en otras"),
]
_BLOQUEOS_TEXTO_RE = [(re.compile(p), m) for p, m in _BLOQUEOS_TEXTO]

_SERVICIOS_SEGURIDAD = re.compile(
    r"\b(?:windefend|wscsvc|mpssvc|ekrn|securityhealthservice|sense|wdnissvc|wdboot|wdfilter|wdnisdrv|bfe|mpsdrv"
    r"|ehdrv|epfwwfp|eamonm|avast\w*|avg\w*|mcafee\w*|norton\w*|bdservicehost)\b")
_CAMBIA_SERVICIO = re.compile(r"\b(?:stop|set|suspend|restart|remove|disable|config|delete|pause|spsv)\b|-startuptype|start=")

# ---------------------------------------------------------------- solo lectura (lista blanca)
# Para correr SOLO (sin preguntar) un comando tiene que cumplir TODO esto:
#   - cada comando está en esta lista, escrito por su nombre (sin ruta, sin .exe raro, sin & ni punto)
#   - cada parámetro está en la lista de ESE comando y escrito completo (las abreviaturas preguntan)
#   - los argumentos son valores fijos ('texto', números, listas), no cosas que se calculan
#   - en el árbol no hay tipos de .NET ([...]), métodos .Algo(), ::estáticos, asignaciones, $( ), @( ),
#     variables (salvo $_ dentro de un bloque y $true/$false/$null), redirecciones a archivo, funciones...
#   - los bloques { } solo en Where/Select/Sort/Group/Format/ForEach/Measure, y adentro solo
#     $_.Propiedad, valores fijos y operadores de comparación o aritmética (nada de comandos)
# Si algo no cumple, NO se bloquea por eso: solo deja de ser automático y pide permiso.

# comando -> (parámetros con valor, parámetros interruptor). Todo lo que no esté aquí pregunta.
_PARAMS: dict[str, tuple[str, str]] = {
    "get-process": ("name id", "fileversioninfo module includeusername"),
    "get-service": ("name displayname include exclude", "dependentservices requiredservices"),
    "get-netadapter": ("name interfacedescription interfaceindex ifindex", "physical includehidden"),
    "get-netipconfiguration": ("interfacealias interfaceindex", "all detailed allcompartments"),
    "get-netipaddress": ("addressfamily interfacealias interfaceindex ipaddress type prefixorigin addressstate", ""),
    "get-dnsclientserveraddress": ("addressfamily interfacealias interfaceindex", ""),
    "get-netconnectionprofile": ("name interfacealias interfaceindex networkcategory", ""),
    "get-printer": ("name", "full"),
    "get-printjob": ("printername id", ""),
    "get-printerdriver": ("name printerenvironment", ""),
    "get-pnpdevice": ("status class friendlyname instanceid", "presentonly"),
    "get-pnpdeviceproperty": ("instanceid keyname", ""),
    "get-volume": ("driveletter filesystemlabel", ""),
    "get-psdrive": ("name psprovider", ""),
    "get-disk": ("number friendlyname", ""),
    "get-physicaldisk": ("friendlyname mediatype deviceid", ""),
    "get-computerinfo": ("property", ""),
    "get-hotfix": ("id description", ""),
    "get-mpcomputerstatus": ("", ""),
    "get-startapps": ("name", ""),
    "get-scheduledtask": ("taskname taskpath", ""),
    "get-scheduledtaskinfo": ("taskname taskpath", ""),
    "test-connection": ("computername count buffersize delay timetolive", "quiet"),
    "test-netconnection": ("computername port commontcpport informationlevel hops", "traceroute"),
    "resolve-dnsname": ("name type server", "dnsonly nohostsfile quicktimeout"),
    "get-date": ("format uformat date", ""),
    "get-timezone": ("name", "listavailable"),
    "get-culture": ("", ""),
    "get-uptime": ("", "since"),
    "get-netadapterstatistics": ("name", ""),
    "get-netfirewallprofile": ("name profile", "all"),
    "get-counter": ("counter maxsamples sampleinterval", "listset"),
    "select-object": ("property first last skip skiplast expandproperty excludeproperty index", "unique"),
    "where-object": ("property value filterscript",
                     "eq ne gt lt ge le like notlike match notmatch contains notcontains in notin ceq cne cgt clt cge "
                     "cle clike cnotlike cmatch cnotmatch ccontains cnotcontains cin cnotin not"),
    "sort-object": ("property top bottom", "descending unique casesensitive stable"),
    "format-table": ("property groupby", "autosize wrap hidetableheaders"),
    "format-list": ("property groupby", ""),
    "format-wide": ("property column groupby", "autosize"),
    "measure-object": ("property", "sum average maximum minimum line word character allstats"),
    "group-object": ("property", "noelement casesensitive"),
    "out-string": ("width", "stream"),
    "convertto-json": ("depth", "compress asarray"),
    "convertto-csv": ("delimiter", "notypeinformation"),
    "write-output": ("", "noenumerate"),
    "foreach-object": ("process", ""),
    "get-ciminstance": ("classname namespace filter property query", "keyonly shallow"),
    "get-wmiobject": ("class namespace filter property query", "list"),
    "get-winevent": ("logname maxevents filterhashtable providername filterxpath", "oldest"),
    "get-eventlog": ("logname newest entrytype source instanceid after before message", ""),
    "get-itemproperty": ("path literalpath name", ""),
    "get-appxpackage": ("name publisher", ""),
    "select-string": ("pattern context", "simplematch casesensitive notmatch allmatches quiet list"),
    "test-path": ("path literalpath pathtype", "isvalid"),
}
_PARAMS_COMUNES = ({"erroraction", "ea", "warningaction", "wa"}, {"verbose"})
_LECTURA_CMDLETS = set(_PARAMS)
_LECTURA_NATIVOS = {"ipconfig", "ping", "tracert", "pathping", "nslookup", "netstat", "systeminfo", "tasklist",
                    "driverquery", "whoami", "hostname", "getmac", "route", "arp", "netsh", "powercfg", "wmic",
                    "w32tm", "sc.exe", "schtasks"}
_CON_BLOQUE = {"where-object", "select-object", "sort-object", "group-object", "format-table", "format-list",
               "format-wide", "foreach-object", "measure-object"}        # aceptan { $_.Propiedad ... }
_CON_TABLA = _CON_BLOQUE | {"get-winevent"}                              # aceptan @{ ... }
_MODULO_OK = re.compile(r"^(?:microsoft\.powershell\.(?:management|utility|core)|cimcmdlets)\\")

# Tipos de nodo del árbol que pueden aparecer en un comando automático (todo lo demás pregunta).
_NODOS_OK = {"ScriptBlockAst", "NamedBlockAst", "PipelineAst", "CommandAst", "CommandExpressionAst",
             "CommandParameterAst", "StringConstantExpressionAst", "ConstantExpressionAst", "ArrayLiteralAst",
             "ExpandableStringExpressionAst", "ParenExpressionAst", "HashtableAst", "ScriptBlockExpressionAst",
             "MemberExpressionAst", "IndexExpressionAst", "BinaryExpressionAst", "UnaryExpressionAst",
             "VariableExpressionAst", "FileRedirectionAst", "MergingRedirectionAst"}
# ... y dentro de un bloque { } todavía menos: nada de comandos, tablas ni bloques anidados.
_NODOS_EN_BLOQUE = {"ScriptBlockAst", "NamedBlockAst", "PipelineAst", "CommandExpressionAst", "BinaryExpressionAst",
                    "UnaryExpressionAst", "MemberExpressionAst", "IndexExpressionAst", "VariableExpressionAst",
                    "StringConstantExpressionAst", "ConstantExpressionAst", "ArrayLiteralAst", "ParenExpressionAst",
                    "ExpandableStringExpressionAst"}
_OPS_BINARIOS_OK = {p + o for p in ("I", "C") for o in ("eq", "ne", "gt", "lt", "ge", "le", "like", "notlike", "match",
                                                         "notmatch", "contains", "notcontains", "in", "notin",
                                                         "replace", "split")} | {
    "And", "Or", "Xor", "Plus", "Minus", "Multiply", "Divide", "Rem", "Format", "Join"}
_OPS_UNARIOS_OK = {"Not", "Exclaim", "Minus", "Plus", "Bnot", "Comma", "Join", "Isplit", "Csplit"}
_MOTIVO_NODO = {
    "TypeExpressionAst": "usa tipos de .NET ([...])", "ConvertExpressionAst": "convierte a un tipo de .NET ([...])",
    "TypeConstraintAst": "usa tipos de .NET ([...])", "InvokeMemberExpressionAst": "llama a un método .Algo()",
    "AssignmentStatementAst": "guarda valores en variables", "SubExpressionAst": "usa $( ) para calcular algo",
    "ArrayExpressionAst": "usa @( ) para calcular algo", "StatementBlockAst": "trae un bloque de instrucciones",
    "FunctionDefinitionAst": "define funciones", "AttributedExpressionAst": "usa atributos de .NET",
    "UsingExpressionAst": "usa $using:", "ParamBlockAst": "define parámetros",
    "ErrorStatementAst": "tiene errores de escritura", "ErrorExpressionAst": "tiene errores de escritura",
}
_METODOS_PELIGROSOS = {"kill", "terminate", "delete", "deletetree", "stopservice", "startservice", "changestartmode",
                       "setpowerstate", "reboot", "shutdown", "win32shutdown", "win32shutdowntracker", "uninstall",
                       "reinstall", "format", "create", "put", "invokemethod", "closemainwindow", "setsecuritydescriptor",
                       "takeownership", "takeownershipex", "changesecuritypermissions", "rename", "stop", "start",
                       "pause", "continue", "executecommand", "invoke", "invokereturnasis"}
_REG_LECTURA = re.compile(
    r"^(?:hklm|hkcu|registry::hkey_local_machine|registry::hkey_current_user):?\\software\\(?:wow6432node\\)?microsoft"
    r"\\windows\\currentversion\\(?:run|runonce|uninstall|explorer\\startupapproved\\run(?:32)?)"
    r"(?:\\[\w .{}\-]*\*?)?\\?$")
_WQL_LECTURA = re.compile(r"^\s*select\s+[\w\s,*]+?\s+from\s+(\w+)(?:\s+where\s+[^;]*)?\s*$")
_LARGOS = re.compile(r"\bsfc(?:\.exe)?\s+/scannow\b|\bdism(?:\.exe)?\b.*/(?:restorehealth|scanhealth)\b"
                     r"|\bchkdsk(?:\.exe)?\b.*\s/scan\b")
_INTERPRETES = {"powershell", "pwsh", "powershell_ise", "wsl", "bash", "python", "pythonw", "py", "node", "perl",
                "ruby", "mshta", "wscript", "cscript", "cmd", "conhost", "wt", "runas", "sh", "php", "java", "javaw",
                "hh", "msdt", "installutil", "msbuild"}
# netsh: solo estas consultas exactas (netsh acepta abreviaturas como «dele» o «rese»: por eso lista exacta)
_NETSH_OK = {
    ("wlan", "show", "interfaces"), ("wlan", "show", "drivers"), ("wlan", "show", "networks"),
    ("wlan", "show", "networks", "mode=bssid"), ("wlan", "show", "profiles"), ("wlan", "show", "settings"),
    ("wlan", "show", "capabilities"), ("interface", "show", "interface"), ("interface", "ipv4", "show", "config"),
    ("interface", "ipv4", "show", "addresses"), ("interface", "ipv4", "show", "dnsservers"),
    ("interface", "ipv4", "show", "interfaces"), ("interface", "ip", "show", "config"),
    ("interface", "ip", "show", "addresses"), ("interface", "ip", "show", "dnsservers"), ("winhttp", "show", "proxy"),
    ("advfirewall", "show", "allprofiles"), ("advfirewall", "show", "allprofiles", "state"),
    ("advfirewall", "show", "currentprofile"),
}


def _nombre_real(c: dict) -> str:
    """Nombre del comando en minúsculas, con el alias resuelto y sin ruta ni .exe («sc» es Set-Content)."""
    n = (c.get("n") or "").strip()
    base = re.split(r"[\\/]", n)[-1].lower()
    if base == "sc.exe":
        return "sc.exe"
    if c.get("alias"):
        return str(c["alias"]).lower()
    if base in ALIAS:
        return ALIAS[base]
    return re.sub(r"\.(?:exe|com)$", "", base)


def _tiene_ruta(c: dict) -> bool:
    return bool(re.search(r"[\\/]", c.get("n") or ""))


def _pnombre(e: dict) -> str:
    """Nombre de un parámetro tal como lo entiende PowerShell (sin acentos graves ` de escape)."""
    return str(e.get("v") or "").replace("`", "").lower()


def _elems_texto(c: dict) -> list[str]:
    salida = []
    for e in c.get("e") or []:
        if e.get("t") == "p":
            salida.append("-" + _pnombre(e) + (":" + str(e["a"]).lower() if e.get("a") else ""))
        else:
            salida.append(str(e.get("v") or "").lower())
    return salida


def _param(c: dict, *nombres: str, minimo: int = 2) -> tuple[bool, str | None]:
    """¿Trae el parámetro (acepta abreviaturas como hace PowerShell)? Devuelve (lo trae, su valor)."""
    elems = c.get("e") or []
    for i, e in enumerate(elems):
        if e.get("t") != "p":
            continue
        p = _pnombre(e)
        if any((len(p) >= minimo and n.startswith(p)) or p == n for n in nombres):
            if e.get("a"):
                return True, str(e.get("av") if e.get("av") is not None else e["a"]).strip("'\"")
            if i + 1 < len(elems) and elems[i + 1].get("t") != "p":
                return True, str(elems[i + 1].get("v") or "")
            return True, None
    return False, None


def _valores(c: dict, *nombres: str) -> list[dict]:
    """Elementos que son el valor de alguno de esos parámetros (nombre completo)."""
    elems, salida = c.get("e") or [], []
    for i, e in enumerate(elems):
        if e.get("t") == "p" and _pnombre(e) in nombres:
            if e.get("a"):
                salida.append({"t": "s" if e.get("ak") == "StringConstantExpressionAst" else "x",
                               "v": e.get("av") if e.get("av") is not None else e.get("a"), "k": e.get("ak")})
            elif i + 1 < len(elems) and elems[i + 1].get("t") != "p":
                salida.append(elems[i + 1])
    return salida


def _posicionales(c: dict, switches: set[str] | None = None) -> list[dict]:
    """Argumentos que no son parámetro ni valor de un parámetro (tras un -Param con valor va su valor)."""
    switches = _SWITCHES if switches is None else switches
    salida, saltar = [], False
    for e in c.get("e") or []:
        if e.get("t") == "p":
            saltar = not e.get("a") and _pnombre(e) not in switches
            continue
        if saltar:
            saltar = False
            continue
        salida.append(e)
    return salida


_SWITCHES = {"force", "recurse", "quiet", "detailed", "all", "compress", "unique", "descending", "includeusername",
             "fileversioninfo", "module", "asjob", "wait", "passthru", "whatif", "confirm", "traceroute", "autosize",
             "wrap", "stream", "list", "simplematch", "casesensitive", "notmatch", "raw", "dnsonly", "noprofile"}


def _es_fijo(e: dict) -> bool:
    """¿Es un valor fijo escrito en el comando ('texto', número)?"""
    return e.get("t") == "s" or (e.get("t") == "x" and e.get("k") in ("ConstantExpressionAst",
                                                                      "StringConstantExpressionAst"))


def _ruta_temp_env(v) -> bool:
    """¿Es una ruta dentro de los temporales escrita con $env:TEMP (lo único «calculado» que se acepta)?"""
    texto = str(v or "").strip()
    return ".." not in texto and bool(re.fullmatch(
        r"[\"']?\$(?:env:(?:temp|tmp)|\{env:(?:temp|tmp)\})[\\/][^$()`'\"@{}\[\];|&]*[\"']?", texto, re.I))


def _ruta_de_red(v: str) -> bool:
    v = str(v or "").strip("'\" ")
    return v.startswith("\\\\") or v.startswith("//")


# A dónde se puede mandar un ping o una consulta de DNS sin preguntar. Un nombre cualquiera
# serviría para sacar datos escondidos en el nombre (algo.datos-de-la-tia.ejemplo): ese pregunta.
_DESTINOS_OK = {"localhost", "google.com", "www.google.com", "dns.google", "microsoft.com", "www.microsoft.com",
                "bing.com", "www.bing.com", "cloudflare.com", "one.one.one.one", "internetbeacon.msedge.net",
                "www.msftconnecttest.com", "windowsupdate.microsoft.com", "update.microsoft.com"}


def _destino_ok(v: str) -> bool:
    v = v.strip("'\" ").lower().rstrip(".")
    return v in _DESTINOS_OK or bool(re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", v))


def _lectura_ok(c: dict) -> tuple[bool, str]:
    """¿Este comando (ya analizado) es de solo lectura de la lista blanca? (sí/no, por qué no)."""
    nombre = _nombre_real(c)
    crudo = (c.get("n") or "").lower()
    if (c.get("inv") or "Unknown") != "Unknown":
        return False, "usa el operador & o el punto para llamar comandos"
    if c.get("k1") != "StringConstantExpressionAst":
        return False, "el nombre del comando no está escrito tal cual"
    elems = c.get("e") or []
    if nombre in _LECTURA_CMDLETS:
        if not (crudo == nombre or c.get("alias") or (crudo in ALIAS and ALIAS[crudo] == nombre)
                or (_MODULO_OK.match(crudo) and crudo.split("\\")[-1] == nombre)):
            return False, "nombre de comando con ruta o extensión"
        con_valor, interruptores = (set(x.split()) for x in _PARAMS[nombre])
        con_valor |= _PARAMS_COMUNES[0]
        interruptores |= _PARAMS_COMUNES[1]
        for e in elems:
            if e.get("t") == "p":
                pn = _pnombre(e)
                if pn not in con_valor and pn not in interruptores:
                    return False, (f"usa el parámetro -{pn}: sin preguntar solo acepto los de mi lista, "
                                   "escritos completos")
                if e.get("a") and e.get("ak") not in ("StringConstantExpressionAst", "ConstantExpressionAst",
                                                      "ArrayLiteralAst", "HashtableAst", "ScriptBlockExpressionAst"):
                    return False, "un parámetro trae un valor calculado"
            else:
                k = "s" if e.get("t") == "s" else e.get("k")
                if k == "ScriptBlockExpressionAst" and nombre not in _CON_BLOQUE:
                    return False, "trae un bloque { } donde no hace falta"
                if k == "HashtableAst" and nombre not in _CON_TABLA:
                    return False, "trae una tabla @{ } donde no hace falta"
            for v in (e.get("v"), e.get("av")):
                if isinstance(v, str) and _ruta_de_red(v):
                    return False, "usa una ruta de red o de dispositivo (\\\\...)"
        pos = _posicionales(c, interruptores)
        if nombre in ("get-ciminstance", "get-wmiobject"):
            valores = _valores(c, "classname", "class", "query", "namespace")
            if any(not _es_fijo(v) for v in valores) or any(not _es_fijo(e) for e in pos):
                return False, "la clase de Windows debe ir escrita tal cual"
            clase = next((str(v.get("v")) for v in _valores(c, "classname", "class")), None)
            consulta = next((str(v.get("v")) for v in _valores(c, "query")), None)
            espacio = next((str(v.get("v")) for v in _valores(c, "namespace")), None)
            if not clase and pos:
                clase = str(pos[0].get("v"))
            if consulta:
                m = _WQL_LECTURA.match(consulta.lower())
                clase = m.group(1) if m else None
            clase = (clase or "").lower()
            esp = (espacio or "root\\cimv2").lower().replace("/", "\\")
            if esp in ("root\\cimv2", "cimv2") and re.fullmatch(r"(?:win32|cim)_\w+", clase):
                return True, ""
            if esp == "root\\wmi" and re.fullmatch(r"(?:battery\w*|wmimonitor\w*|msstoragedriver_failurepredictstatus)",
                                                   clase):
                return True, ""
            return False, "solo leo clases Win32_ de Windows"
        if nombre in ("get-winevent", "get-eventlog"):
            vals = _valores(c, "maxevents" if nombre == "get-winevent" else "newest")
            try:
                if len(vals) == 1 and _es_fijo(vals[0]) and 0 < int(str(vals[0].get("v"))) <= 50:
                    return True, ""
            except ValueError:
                pass
            return False, "para leer el registro de eventos pido como máximo 50 (-MaxEvents 50)"
        if nombre == "get-itemproperty":
            rutas = _valores(c, "path", "literalpath") + pos[:1]
            if rutas and all(e.get("t") == "s" and ".." not in str(e.get("v"))
                             and _REG_LECTURA.match(str(e.get("v")).strip().lower()) for e in rutas):
                return True, ""
            return False, "solo leo las claves de programas que arrancan solos o instalados"
        if nombre in ("test-connection", "test-netconnection", "resolve-dnsname"):
            destinos = _valores(c, "computername", "targetname", "name", "server") + pos
            if not all(_es_fijo(e) and _destino_ok(str(e.get("v"))) for e in destinos):
                return False, "solo pruebo la conexión con direcciones conocidas (8.8.8.8, google.com...)"
            return True, ""
        if nombre == "select-string":
            if len(pos) > 1:
                return False, "no leo archivos"
            return True, ""
        if nombre == "foreach-object":
            bloques = [e for e in elems if e.get("t") != "p"] + [e for e in elems if e.get("t") == "p" and e.get("a")]
            if len(bloques) != 1 or (bloques[0].get("k") or bloques[0].get("ak")) != "ScriptBlockExpressionAst":
                return False, "ForEach-Object solo con un bloque { $_.Propiedad }"
            return True, ""
        return True, ""
    if nombre in _LECTURA_NATIVOS:
        if crudo not in (nombre, nombre + ".exe") or _tiene_ruta(c):
            return False, "solo programas de Windows por su nombre"
        for e in elems:
            if e.get("t") == "p":
                if e.get("a") and e.get("ak") not in ("StringConstantExpressionAst", "ConstantExpressionAst"):
                    return False, "un argumento se calcula al momento"
            elif not _es_fijo(e) and not (e.get("k") == "ArrayLiteralAst"
                                          and not re.search(r"[$(@\[{]", str(e.get("v") or ""))):
                return False, "un argumento se calcula al momento"
        a = [x for x in _elems_texto(c) if x]
        if "--%" in a:
            return False, "usa --% (pasa el resto sin revisar)"
        if any(_ruta_de_red(x) for x in a):
            return False, "usa una ruta de red"
        if nombre in ("ping", "tracert", "pathping", "nslookup"):
            destinos = [x for x in a if not x.startswith(("-", "/")) and not x.isdigit()]
            if nombre == "ping" and any(x in ("-t", "/t") for x in a):
                return False, "ping -t no termina nunca"
            return all(_destino_ok(x) for x in destinos), \
                "solo pruebo la conexión con direcciones conocidas (8.8.8.8, google.com...)"
        if nombre == "ipconfig":
            return a in ([], ["/all"], ["-all"]), "ipconfig cambia la red con /release, /renew o /flushdns"
        if nombre in ("systeminfo", "tasklist", "driverquery", "getmac"):
            return (not any(x in ("/s", "/u", "/p", "-s", "-u", "-p") for x in a)), "solo en esta computadora"
        if nombre == "hostname":
            return not a, "hostname sin nada más"
        if nombre == "whoami":
            return all(x in ("/user", "/groups", "/priv", "/all", "/upn", "/fo", "csv", "list", "table", "/nh") for x in a), \
                "whoami solo para ver"
        if nombre == "netstat":
            return all(x.startswith("-") or x in ("tcp", "udp", "tcpv6", "udpv6", "ip", "icmp") for x in a), \
                "netstat solo para ver"
        if nombre == "arp":
            return all(x in ("-a", "/a", "-g", "/g") for x in a), "arp solo para ver (-a)"
        if nombre == "route":
            return (bool(a) and a[0] == "print" and all(x in ("print", "-4", "-6") for x in a)), "route solo para ver"
        if nombre == "netsh":
            return tuple(a) in _NETSH_OK, "netsh solo con unas consultas «show» conocidas"
        if nombre == "powercfg":
            ok = len(a) == 1 and a[0] in ("/a", "-a", "/availablesleepstates", "/list", "/l", "-list", "-l",
                                         "/getactivescheme", "-getactivescheme", "/lastwake", "/waketimers")
            return ok, "powercfg cambia la energía o guarda reportes en archivos"
        if nombre == "wmic":
            ok = (("get" in a or "list" in a) and not {"call", "delete", "create", "set", "assoc"} & set(a)
                  and not any(x.startswith("/") for x in a))
            return ok, "wmic solo con «get» o «list» y sin opciones /"
        if nombre == "w32tm":
            return (len(a) >= 2 and a[0] == "/query" and a[1] in ("/status", "/source", "/configuration", "/peers")
                    and all(x in ("/query", "/status", "/source", "/configuration", "/peers", "/verbose") for x in a)), \
                "w32tm solo /query"
        if nombre == "sc.exe":
            return (bool(a) and a[0] in ("query", "queryex", "qc", "qdescription", "qfailure", "getdisplayname",
                                         "getkeyname", "enumdepend")), "sc.exe solo para consultar"
        if nombre == "schtasks":
            return (bool(a) and a[0] == "/query" and all(x in ("/query", "/fo", "/v", "/nh", "/tn", "/xml")
                                                         for x in a if x.startswith("/"))), "schtasks solo /query"
        return True, ""
    return False, f"«{c.get('n')}» no está en la lista de comandos de solo lectura"


def _padres(nodos: list[dict], i: int):
    p = nodos[i].get("p", -1)
    while isinstance(p, int) and 0 <= p < len(nodos):
        yield p
        p = nodos[p].get("p", -1)


def _dueno(nodos: list[dict], i: int, pasos: set[str]) -> int | None:
    """Índice del comando al que pertenece el nodo i, si en medio solo hay nodos de esos tipos."""
    for p in _padres(nodos, i):
        t = nodos[p].get("t")
        if t == "CommandAst":
            return p
        if t not in pasos:
            return None
    return None


def _motivos_arbol(arbol: dict) -> list[str]:
    """Revisa TODO el árbol de sintaxis: cualquier cosa fuera de la lista deja el comando en «pregunta»."""
    nodos = arbol.get("nodos")
    if not isinstance(nodos, list) or not nodos:
        return ["no pude revisar el árbol del comando"]
    por_nodo = {c.get("ni"): c for c in arbol.get("cmds") or []}
    motivos: list[str] = []
    for i, n in enumerate(nodos):
        t = n.get("t")
        tipos_arriba = [nodos[p].get("t") for p in _padres(nodos, i)]
        en_bloque = "ScriptBlockExpressionAst" in tipos_arriba
        if en_bloque and t not in _NODOS_EN_BLOQUE:
            motivos.append("un bloque { } hace algo más que comparar o elegir propiedades"
                           if t not in _MOTIVO_NODO else _MOTIVO_NODO[t])
            continue
        if t not in _NODOS_OK:
            motivos.append(_MOTIVO_NODO.get(t, f"usa una construcción que no reviso ({t})"))
            continue
        if t == "ScriptBlockAst":
            if n.get("p", -1) != -1 and nodos[n["p"]].get("t") != "ScriptBlockExpressionAst":
                motivos.append("trae un bloque de código")
        elif t == "CommandAst":
            if (por_nodo.get(i) or {}).get("inv", "Unknown") != "Unknown":
                motivos.append("usa el operador & o el punto para llamar algo")
        elif t == "ScriptBlockExpressionAst":
            d = _dueno(nodos, i, {"CommandParameterAst", "ArrayLiteralAst", "HashtableAst", "PipelineAst",
                                  "CommandExpressionAst"})
            padre = nodos[n.get("p", -1)].get("t") if n.get("p", -1) >= 0 else None
            camino_ok = padre in ("CommandAst", "CommandParameterAst") or (
                padre == "CommandExpressionAst" and "HashtableAst" in tipos_arriba[:3])
            if d is None or not camino_ok or _nombre_real(por_nodo.get(d) or {}) not in _CON_BLOQUE:
                motivos.append("trae un bloque { } que se ejecuta")
        elif t == "HashtableAst":
            d = _dueno(nodos, i, {"CommandParameterAst", "ArrayLiteralAst"})
            if d is None or _nombre_real(por_nodo.get(d) or {}) not in _CON_TABLA:
                motivos.append("trae una tabla @{ } fuera de Select/Sort/Format o Get-WinEvent")
        elif t == "MemberExpressionAst":
            if n.get("s"):
                motivos.append("usa ::algo de un tipo de .NET")
            elif n.get("mk") != "StringConstantExpressionAst":
                motivos.append("la propiedad se calcula al momento")
        elif t == "VariableExpressionAst":
            v = str(n.get("v") or "").lower()
            if n.get("sp") or not (v in ("true", "false", "null") or (en_bloque and v in ("_", "psitem"))):
                motivos.append(f"usa la variable ${n.get('v')} (no sé qué trae)")
        elif t == "BinaryExpressionAst":
            if n.get("op") not in _OPS_BINARIOS_OK:
                motivos.append(f"usa el operador -{str(n.get('op')).lower()}")
        elif t == "UnaryExpressionAst":
            if n.get("op") not in _OPS_UNARIOS_OK:
                motivos.append("cambia un valor con ++ o --")
        elif t == "FileRedirectionAst":
            if str(n.get("loc") or "").strip().lower() != "$null":
                motivos.append("guarda la salida en un archivo")
    return motivos


def _proceso_prohibido(nombre: str) -> str | None:
    """Motivo si cerrar procesos con ese nombre tocaría Windows, el antivirus, el panel o al propio agente."""
    from herramientas import es_cerrable
    n = nombre.lower().strip("'\" ")
    if not n or any(ch in n for ch in "*?["):
        return "cerraría varios programas sin decir cuáles"
    exe = n if n.endswith(".exe") else n + ".exe"
    if exe in config.LISTA_NEGRA or n in config.LISTA_NEGRA:
        return f"«{n}» es parte de Windows o del antivirus"
    for p in psutil.process_iter(["name"]):
        try:
            if (p.info["name"] or "").lower() != exe:
                continue
            ok, motivo = es_cerrable(p)
            if not ok and "ya no existe" not in motivo:
                return motivo
        except psutil.Error:
            continue
    return None


def _regla_por_comando(c: dict, todos: list[dict]) -> Decision | None:
    """Reglas que bloquean según el comando concreto (ya con su nombre real)."""
    from herramientas import es_cerrable
    nombre = _nombre_real(c)
    args = _elems_texto(c)
    # intérpretes y scripts: esconden lo que de verdad se ejecuta
    if nombre in _INTERPRETES:
        return Decision("bloqueado", "no abro otra consola o intérprete dentro del comando", "comando")
    if re.search(r"\.(?:ps1|psm1|bat|cmd|vbs|vbe|js|jse|wsf|wsh|hta|scr|lnk)$", (c.get("n") or "").lower()):
        return Decision("bloqueado", "no ejecuto archivos de script", "comando")
    if nombre in ("start-process", "invoke-item") and any(
            re.search(r"\.(?:ps1|bat|cmd|vbs|js|hta|scr|lnk)\b", a) for a in args):
        return Decision("bloqueado", "no ejecuto archivos de script", "comando")
    if nombre == "start-process":
        objetivo = [str(v.get("v") or "") for v in _valores(c, "filepath")] + [
            str(e.get("v") or "") for e in _posicionales(c)[:1]]
        if any(re.sub(r"\.(?:exe|com)$", "", re.split(r"[\\/]", o.strip("'\" ").lower())[-1]) in _INTERPRETES
               for o in objetivo):
            return Decision("bloqueado", "no abro otra consola o intérprete dentro del comando", "comando")
        if any(not _es_fijo(e) for e in _posicionales(c)[:1] + _valores(c, "filepath")):
            return Decision("bloqueado", "no sé qué programa abriría (el nombre se calcula al momento)", "comando")
    if nombre == "start-process" and "runas" in (_param(c, "verb", minimo=1)[1] or "").lower():
        return Decision("bloqueado", "el permiso de administrador lo pido yo con la opción «administrador», no así",
                        "comando")
    # otra computadora (Test-Connection y Test-NetConnection solo mandan un ping al nombre que se les da)
    if nombre not in ("test-connection", "test-netconnection", "resolve-dnsname"):
        if _param(c, "computername", "cimsession", "pssession", minimo=4)[0] or "-cn" in args:
            return Decision("bloqueado", "solo trabajo en esta computadora, no en otras", "comando")
    elif nombre == "test-connection" and _param(c, "source", "credential", minimo=2)[0]:
        return Decision("bloqueado", "solo trabajo en esta computadora, no en otras", "comando")
    # llamar un método por su nombre con ForEach-Object («% Kill», -MemberName Delete)
    if nombre == "foreach-object":
        miembros = [str(e.get("v") or "") for e in _posicionales(c) if e.get("t") == "s"]
        miembros += [str(v.get("v") or "") for v in _valores(c, "membername")]
        if any(m.strip("'\" ").lower() in _METODOS_PELIGROSOS for m in miembros):
            return Decision("bloqueado", "cierra o borra cosas por un atajo; para eso uso los comandos revisados",
                            "comando")
    # cerrar programas: siempre diciendo cuáles, nunca de Windows, del antivirus ni el propio agente
    if nombre in ("stop-process", "taskkill", "pskill"):
        nombres, ids = [], []
        if any(not (e.get("t") == "p" and not e.get("a")) and not _es_fijo(e) and not (
                e.get("t") == "p" and e.get("ak") in ("StringConstantExpressionAst", "ConstantExpressionAst"))
               for e in c.get("e") or []):
            return Decision("bloqueado", "no sé qué programas cerraría (el nombre se calcula al momento)", "comando")
        if nombre == "stop-process":
            _, nom = _param(c, "name", "processname", minimo=1)
            _, pid = _param(c, "id", minimo=1)
            if nom:
                nombres += [x for x in re.split(r"[,\s]+", nom) if x]
            if pid:
                ids += [x for x in re.split(r"[,\s]+", pid) if x]
            ids += [str(e.get("v")) for e in _posicionales(c)]
            if not nombres and not ids:
                for g in [x for x in todos if _nombre_real(x) == "get-process"]:
                    _, nom = _param(g, "name", "processname", minimo=1)
                    nombres += ([nom] if nom else []) + [str(e.get("v")) for e in _posicionales(g) if e.get("t") == "s"]
                if not nombres:
                    return Decision("bloqueado", "cerraría programas sin decir cuáles", "comando")
        else:
            if any(a in ("/fi", "-fi") for a in args):
                return Decision("bloqueado", "cerraría varios programas con un filtro, sin decir cuáles", "comando")
            for i, a in enumerate(args):
                if a in ("/im", "-im") and i + 1 < len(args):
                    nombres.append(args[i + 1])
                if a in ("/pid", "-pid") and i + 1 < len(args):
                    ids.append(args[i + 1])
            if not nombres and not ids:
                return Decision("bloqueado", "cerraría programas sin decir cuáles", "comando")
        for n in nombres:
            motivo = _proceso_prohibido(n)
            if motivo:
                return Decision("bloqueado", motivo, "comando")
        for i in ids:
            try:
                p = psutil.Process(int(i))
            except (ValueError, psutil.NoSuchProcess):
                continue
            except psutil.Error:
                return Decision("bloqueado", "es un proceso del sistema", "comando")
            ok, motivo = es_cerrable(p)
            if not ok:
                return Decision("bloqueado", motivo, "comando")
    # servicios: siempre con nombre explícito (nunca «todos»)
    if nombre in ("stop-service", "restart-service", "suspend-service", "set-service", "start-service"):
        if any(not (e.get("t") == "p" and not e.get("a")) and not _es_fijo(e) and not (
                e.get("t") == "p" and e.get("ak") in ("StringConstantExpressionAst", "ConstantExpressionAst"))
               for e in c.get("e") or []):
            return Decision("bloqueado", "no sé qué servicio tocaría (el nombre se calcula al momento)", "comando")
        _, nom = _param(c, "name", "servicename", "displayname", minimo=1)
        nombres = ([nom] if nom else []) + [str(e.get("v")) for e in _posicionales(c) if e.get("t") == "s"]
        if not nombres:
            for g in [x for x in todos if _nombre_real(x) == "get-service"]:
                _, nom = _param(g, "name", minimo=1)
                nombres += ([nom] if nom else []) + [str(e.get("v")) for e in _posicionales(g) if e.get("t") == "s"]
        if not nombres or any(any(ch in n for ch in "*?[") for n in nombres):
            return Decision("bloqueado", "pararía servicios de Windows sin decir cuáles", "comando")
    # borrar / mover / escribir: nunca rutas con «..»; carpetas completas solo dentro de los temporales
    if nombre in _VERBOS_BORRAR or nombre in _VERBOS_ESCRIBIR:
        if ".." in " ".join(args):
            return Decision("bloqueado", "no acepto rutas con «..» para borrar o escribir", "comando")
        if any(re.search(r"~\d", a) for a in args):
            return Decision("bloqueado", "no acepto nombres cortos de carpeta (C:\PROGRA~1): esconden a dónde apuntan",
                            "comando")
        for e in c.get("e") or []:
            if e.get("t") == "p" and not e.get("a"):
                continue
            fijo = _es_fijo(e) or (e.get("t") == "p" and e.get("ak") in ("StringConstantExpressionAst",
                                                                         "ConstantExpressionAst"))
            if not fijo and not (e.get("t") == "x" and e.get("k") == "ArrayLiteralAst"
                                 and not re.search(r"[$(@\[{]", str(e.get("v") or ""))) \
                    and not _ruta_temp_env(e.get("a") if e.get("t") == "p" else e.get("v")):
                return Decision("bloqueado", "no sé qué archivo o carpeta tocaría (la ruta se calcula al momento)",
                                "comando")
        if nombre == "remove-item" and _param(c, "recurse", minimo=1)[0]:
            rutas = [str(e.get("v") or "").lower().strip("'\"") for e in (c.get("e") or []) if e.get("t") != "p"]
            if not rutas or not all(re.match(_TEMP_PATRON, r) or (_TEMP_REAL and r.startswith(_TEMP_REAL))
                                    for r in rutas):
                return Decision("bloqueado", "solo borro carpetas completas dentro de los temporales", "comando")
    return None


def _riesgo(t: str) -> tuple[str, bool]:
    """Nota de riesgo en palabras sencillas y si suele necesitar administrador."""
    reglas = [
        (r"\brestart-computer\b|\bshutdown\b.*\s/r\b", "se va a reiniciar la compu: guarda lo que tengas abierto", False),
        (r"\bstop-computer\b|\bshutdown\b", "se va a apagar la compu: guarda lo que tengas abierto", False),
        (_LARGOS.pattern, "puede tardar como 15 minutos; no apagues la compu mientras", True),
        (r"\bnetsh\b.*\b(?:winsock|int(?:erface)?\s+ip)\s+reset\b", "hay que reiniciar la compu para que haga efecto", True),
        (r"\bipconfig\b.*/(?:release|renew)", "se va a desconectar el internet unos segundos", False),
        (r"\bdisable-netadapter\b", "te quedas sin internet hasta que lo vuelvas a activar", True),
        (r"\brestart-netadapter\b", "se corta el internet unos segundos", True),
        (r"\bremove-printjob\b.*spooler|spooler.*\bremove-printjob\b",
         "se cancelan los documentos que estaban esperando y lo que se esté imprimiendo", True),
        (r"\bremove-printjob\b", "se cancelan los documentos que estaban esperando para imprimirse", False),
        (r"spooler.*\b(?:restart|stop)-service\b|\b(?:restart|stop)-service\b.*spooler",
         "se cancela lo que se esté imprimiendo en este momento", True),
        (r"audiosrv.*\b(?:restart|stop)-service\b|\b(?:restart|stop)-service\b.*audiosrv",
         "el sonido se corta unos segundos", True),
        (r"\b(?:stop-process|taskkill|kill|spps)\b", "se pierde lo que no hayas guardado en ese programa", False),
        (r"\bclear-recyclebin\b", "lo que está en la Papelera ya no se podrá recuperar", False),
        (r"\bremove-itemproperty\b.*currentversion\\run",
         "ese programa ya no arrancará solo al prender (sigue instalado y lo puedo regresar)", False),
        (r"\bwinget\b.*\buninstall\b", "el programa se quita de la compu", False),
        (r"\bwinget\b", "instala o actualiza programas: puede tardar y necesita internet", False),
        (r"\b(?:restart|stop|start|set)-service\b|\bnet\s+(?:stop|start)\b", "ese servicio de Windows se detiene unos segundos", True),
        (r"\bremove-item\b|\b(?:del|erase|rd|rmdir|rm|ri)\b", "lo que se borre así no va a la Papelera", False),
        (r"\bpowercfg\b", "cambia la configuración de energía o guarda un reporte", False),
        (r"hklm|hkey_local_machine", "cambia un ajuste de Windows para toda la compu", True),
        (r"\b(?:set|new)-itemproperty\b|\breg\s+add\b", "cambia un ajuste de Windows", False),
        (r"\bw32tm\b.*/resync", "ajusta la hora de la compu con internet", True),
    ]
    for patron, texto, admin in reglas:
        if re.search(patron, t):
            return texto, admin
    return "cambia algo en tu compu", False


def clasificar_comando(comando) -> Decision:
    """Clasifica una línea de PowerShell: permitido (solo lectura) | pide_permiso | bloqueado."""
    if not isinstance(comando, str) or not comando.strip():
        return Decision("bloqueado", "falta el comando", "comando")
    if len(comando) > MAX_COMANDO:
        return Decision("bloqueado", f"el comando es demasiado largo (más de {MAX_COMANDO} letras)", "comando")
    if re.search(r"[\r\n\x00\x0b\x0c\u2028\u2029\u0085]", comando):
        return Decision("bloqueado", "solo corro un comando de una sola línea", "comando")
    if any(unicodedata.category(ch) in ("Cc", "Cf", "Co", "Cs", "Cn") and ch != "\t" for ch in comando):
        # letras invisibles o que voltean el texto: la persona vería un comando distinto al que corre
        return Decision("bloqueado", "trae letras invisibles o de control; así se esconde lo que de verdad corre",
                        "comando")
    t, t2 = _textos(comando)
    # 1. patrones peligrosos (también escondidos en cadenas, con acentos graves o concatenados)
    for patron, motivo in _BLOQUEOS_TEXTO_RE:
        if patron.search(t) or patron.search(t2):
            return Decision("bloqueado", motivo, "comando")
    sin_reg, sin_reg2 = re.sub(_REGISTRO, " ", t), re.sub(_REGISTRO, " ", t2)
    if _VERBOS_TOCAR.search(sin_reg) or _VERBOS_TOCAR.search(sin_reg2) or re.search(r">\s*[^\s&]", sin_reg):
        limpio, limpio2 = re.sub(_TEMP_PATRON, " «temp» ", sin_reg), re.sub(_TEMP_PATRON, " «temp» ", sin_reg2)
        if _RUTA_SISTEMA.search(limpio) or _RUTA_SISTEMA.search(limpio2):
            return Decision("bloqueado", "es una carpeta del sistema: no borro ni cambio nada ahí", "comando")
        if _RUTA_USUARIO.search(limpio) or _RUTA_USUARIO.search(limpio2):
            return Decision("bloqueado", "son tus carpetas personales: nunca borro ni muevo tus archivos", "comando")
    for seg in re.split(r"[|;&]", t):
        if re.search(r"\b(?:del|erase|rd|rmdir)\b.*\s/s\b", seg) and not re.search(_TEMP_PATRON, seg):
            return Decision("bloqueado", "solo borro carpetas completas dentro de los temporales", "comando")
    # registro: nunca borrar en HKLM ni en la configuración de Windows del usuario
    if re.search(r"\breg(?:\.exe)?\s+(?:delete|import|restore|unload|load)\b|\bregedit\b", t):
        if not re.search(r"\breg(?:\.exe)?\s+delete\s+[\"']?(?:hkcu|hkey_current_user)\\software\\microsoft\\windows"
                         r"\\currentversion\\run[\"']?\s+/v\b", t):
            return Decision("bloqueado", "no borro ni importo cosas en el registro de Windows", "comando")
    if re.search(r"\b(?:remove-item|ri|rm|del|erase|rd|rmdir|remove-itemproperty|rp|clear-item|cli|clear-itemproperty"
                 r"|clp)\b", t2):
        if re.search(r"hklm|hkey_local_machine|hkey_users|\bhku:|hkcr|hkey_classes_root", t):
            return Decision("bloqueado", "no borro nada del registro de Windows", "comando")
        if re.search(r"(?:hkcu|hkey_current_user):?\\software\\microsoft\\windows", t):
            if not (re.search(r"\b(?:remove-itemproperty|rp)\b", t2) and re.search(r"currentversion\\run(?:once)?\b", t)
                    and not re.search(r"\b(?:remove-item|ri|rm|del)\b", t2)):
                return Decision("bloqueado", "no borro la configuración de Windows del registro", "comando")
    if _SERVICIOS_SEGURIDAD.search(t) and _CAMBIA_SERVICIO.search(t) and not re.search(r"\bsc(?:\.exe)?\s+q\w*\b", t):
        return Decision("bloqueado", "es un servicio del antivirus o del firewall: no lo toco", "comando")
    if re.search(r"\btaskkill\b", t):
        for m in re.finditer(r"/im\s+\"?([\w.*?-]+)", t):
            motivo = _proceso_prohibido(m.group(1))
            if motivo:
                return Decision("bloqueado", motivo, "comando")
    riesgo, admin = _riesgo(t)

    # 2. árbol de sintaxis de PowerShell
    arbol = _ast(comando)
    if arbol is None:
        return Decision("pide_permiso", "no pude analizar el comando; solo lo corro si dices que sí", "comando",
                        riesgo=riesgo, administrador=admin)
    cmds = arbol.get("cmds") or []
    for c in cmds:
        if not c.get("n") and c.get("k1") != "ScriptBlockExpressionAst":
            return Decision("bloqueado", "es un comando armado con trucos (el nombre se calcula al momento)", "comando")
    for c in cmds:
        if c.get("n"):
            d = _regla_por_comando(c, cmds)
            if d:
                return d
    for n in arbol.get("nodos") or []:
        if n.get("t") == "InvokeMemberExpressionAst" and str(n.get("m") or "").strip("'\" ").lower() in _METODOS_PELIGROSOS:
            return Decision("bloqueado", "cierra, borra o crea cosas por un atajo (.Kill(), .Delete()...); para eso uso "
                                         "los comandos revisados", "comando")
    if arbol.get("err"):
        ids = arbol.get("errid") or []
        if any(isinstance(e, dict) and e.get("id") == "UnexpectedToken" and str(e.get("x")).strip() in ("}", ")")
               for e in ids):
            # una llave de más podría «salirse» del script que envuelve al comando
            return Decision("bloqueado", "el comando trae una llave o un paréntesis de más; no lo corro así", "comando")
        return Decision("pide_permiso", "el comando tiene errores de escritura; solo lo corro si dices que sí",
                        "comando", riesgo=riesgo, administrador=admin)

    # 3. ¿solo lectura? TODO el árbol tiene que estar en la lista blanca (si no, pregunta)
    motivos = _motivos_arbol(arbol)
    if not cmds:
        motivos.append("no trae ningún comando de la lista")
    for c in cmds:
        if not c.get("n"):
            motivos.append("invoca un bloque de código")
            continue
        ok, por_que = _lectura_ok(c)
        if not ok:
            motivos.append(por_que)
    if "--%" in comando:
        motivos.append("usa --% (pasa el resto sin revisar)")
    if not motivos:
        return Decision("permitido", "solo lectura: todos los comandos están en la lista blanca", "lectura")
    return Decision("pide_permiso", motivos[0], "comando", riesgo=riesgo, administrador=admin)


def _revisar_ejecutar_comando(args: dict) -> Decision:
    """Guardia para ejecutar_comando: el comando, el motivo, administrador y la comprobación."""
    comando, motivo = args.get("comando"), args.get("motivo")
    admin = args.get("administrador", False)
    if admin is None:
        admin = False
    if not isinstance(admin, bool):
        return Decision("bloqueado", "«administrador» debe ser sí o no", "comando")
    if not isinstance(motivo, str) or not motivo.strip():
        return Decision("bloqueado", "falta explicar en palabras sencillas para qué es el comando", "comando")
    if len(motivo) > 300:
        return Decision("bloqueado", "la explicación del comando es demasiado larga", "comando")
    peligro = peticion_peligrosa(motivo)
    if peligro:
        return Decision("bloqueado", peligro[1], "comando")
    d = clasificar_comando(comando)
    explicacion = motivo.strip().rstrip(".")
    d.descripcion = explicacion[0].upper() + explicacion[1:]
    d.administrador = bool(admin)
    if d.decision == "bloqueado":
        return d
    comprobar = args.get("comprobar")
    if comprobar not in (None, ""):
        dc = clasificar_comando(comprobar) if isinstance(comprobar, str) else Decision("bloqueado", "no es texto")
        d.extra["comprobar_valido"] = dc.decision == "permitido"
        if dc.decision != "permitido":
            d.extra["comprobar_descartado"] = f"la comprobación no es de solo lectura ({dc.motivo}); no la uso"
    if d.decision == "permitido" and admin:
        # aunque sea de solo lectura, abrir una ventana de administrador siempre se pregunta
        return Decision("pide_permiso", "pide permiso de administrador", "comando", d.descripcion,
                        riesgo="Windows te va a pedir permiso de administrador", administrador=True, extra=d.extra)
    return d
