"""Verificador: mide antes y después de cada acción y decide si de verdad quedó.

El agente nunca dice «ya quedó» por su cuenta: esa frase la arma este módulo a
partir de mediciones. Además revisa que cada porcentaje que diga el LLM salga de
alguna medición real (tolerancia de ±2 puntos).

Para ejecutar_comando nunca dice «arreglado» solo porque el código de salida fue 0:
dice «el comando terminó sin errores» y lo compara con su comprobación (un comando de
solo lectura que se corre antes y después) y, si la queja era de red, rendimiento,
disco o audio, vuelve a medir con el diagnóstico de ese síntoma.
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

import psutil

from audio_sistema import apps_silenciadas, leer_audio
from herramientas import _tam_carpeta, medir_cpu, nombre_amable
import config


def _foto_audio() -> dict:
    """Volumen maestro, su silencio y si queda alguna app en silencio (como la música)."""
    a = leer_audio()
    return {"volumen": a["volumen"], "silenciado": a["silenciado"],
            "musica_silenciada": bool(apps_silenciadas())}


def antes(acciones: list[dict]) -> dict:
    """Foto del estado antes de ejecutar las acciones pendientes."""
    foto: dict = {}
    nombres = {a["nombre"] for a in acciones}
    if "cerrar_proceso" in nombres:
        # cuánto procesador usa cada programa que se va a cerrar (con sus hijos), en la misma ventana
        objetivos = {}
        for a in acciones:
            if a["nombre"] != "cerrar_proceso":
                continue
            try:
                from herramientas import _raiz_programa
                raiz = _raiz_programa(psutil.Process(int(a["args"].get("pid"))))
                procs = [raiz] + raiz.children(recursive=True)
                for q in procs:
                    q.cpu_percent(None)
                objetivos[int(a["args"]["pid"])] = procs
            except (psutil.Error, TypeError, ValueError):
                pass
        foto["cpu"] = medir_cpu(1.0)
        foto["cpu_proceso"] = {}
        for pid, procs in objetivos.items():
            total = 0.0
            for q in procs:
                try:
                    total += q.cpu_percent(None)
                except psutil.Error:
                    pass
            foto["cpu_proceso"][pid] = round(total / (psutil.cpu_count() or 1), 1)
    if "ajustar_audio" in nombres:
        foto["audio"] = _foto_audio()
    if "ajustar_brillo" in nombres:
        foto["brillo"] = _leer_brillo_seguro()
    if "reparar_dns" in nombres:
        foto["red"] = _foto_red()
    if "limpiar_temporales" in nombres:
        for a in acciones:
            if a["nombre"] == "limpiar_temporales":
                carpeta = config.CARPETAS_TEMP.get(a["args"].get("carpeta", "demo"))
                foto["temporales_mb"] = round(_tam_carpeta(carpeta)[0] / 2**20) if carpeta else None
    comandos = [a for a in acciones if a["nombre"] == "ejecutar_comando"]
    for i, a in enumerate(comandos):
        if a["args"].get("comprobar"):
            foto[_clave_comprobacion(i, len(comandos))] = _comprobar(a["args"]["comprobar"])
        foto.update(_foto_sintomas(_sintomas(a), foto))
    return foto


def _clave_comprobacion(i: int, total: int) -> str:
    return "comprobacion" if total == 1 else f"comprobacion_{i + 1}"


def _sintomas(accion: dict) -> list[str]:
    return list((accion.get("receta") or {}).get("sintomas") or [])


def _comprobar_completo(comando: str) -> tuple[str, bool] | None:
    """Corre la comprobación (solo si la Guardia la ve de solo lectura). Devuelve (texto COMPLETO, corrió bien).

    El veredicto se decide con el texto completo: si solo se mirara un pedazo, algo que sigue ahí
    (por ejemplo, el programa que se quería quitar del arranque) podría quedar fuera del pedazo."""
    import guardia
    from herramientas import _correr_powershell, _limpiar
    if guardia.clasificar_comando(comando).decision != "permitido":
        return None
    try:
        r = _correr_powershell(comando, 60)
    except Exception:
        return None
    bien = r.get("codigo") == 0 and not r.get("tiempo_agotado")
    texto = _limpiar(r.get("salida") or "") or _limpiar(r.get("error") or "")
    return re.sub(r"\s+", " ", texto).strip(), bien


def _comprobar(comando: str) -> str | None:
    """La comprobación resumida en una línea (para mostrarla)."""
    r = _comprobar_completo(comando)
    return r[0][:160] if r else None


def _foto_sintomas(sintomas: list[str], ya: dict) -> dict:
    """Mediciones del síntoma original (las mismas herramientas de diagnóstico de siempre)."""
    foto = {}
    if "red" in sintomas and "red" not in ya:
        foto["red"] = _foto_red()
    if "rendimiento" in sintomas and "cpu" not in ya:
        foto["cpu"] = medir_cpu(1.0)
    if "disco" in sintomas and "libre_gb" not in ya:
        import shutil
        foto["libre_gb"] = round(shutil.disk_usage("C:\\").free / 2**30, 1)
    if "audio" in sintomas and "audio" not in ya:
        foto["audio"] = _foto_audio()
    return foto


def _primer_renglon(texto: str) -> str:
    for linea in (texto or "").splitlines():
        if linea.strip():
            return linea.strip()[:140]
    return ""


def _verificar_comando(i: int, total: int, accion: dict, res: dict, foto_antes: dict, ahora: dict,
                       frases_ok: list, frases_mal: list, frases_info: list) -> None:
    """Veredicto honesto de un comando: código de salida + comprobación + síntoma original."""
    receta = accion.get("receta") or {}
    if res.get("bloqueado"):
        frases_mal.append(f"la Guardia no dejó correr el comando ({res.get('error', '')})")
        return
    if res.get("cancelado"):
        frases_mal.append("cancelaste el permiso de administrador, así que no hice nada")
        return
    if res.get("tiempo_agotado"):
        frases_mal.append("el comando tardó demasiado y lo detuve; no sé si alcanzó a hacer el cambio")
        return
    if res.get("necesita_admin"):
        frases_mal.append("Windows no me dejó hacerlo sin permiso de administrador")
        return
    if not res.get("ok"):
        error = _primer_renglon(res.get("error")) or _primer_renglon(res.get("salida"))
        if res.get("codigo") is None:  # ni siquiera arrancó (falló al abrirlo): sin nombres de Python en la voz
            error = re.sub(r"^\w+(Error|Exception)\s*:\s*(\[\w+ \d+\]\s*)?", "", error)
            frases_mal.append("no pude ni arrancar el comando" + (f" (Windows dijo: {error})" if error else ""))
        elif res.get("administrador") and re.search(r"acceso denegado|access is denied", error, re.I):
            frases_mal.append("Windows no me dejó hacerlo ni con permiso de administrador; eso mejor lo revisa el primo")
        else:
            frases_mal.append(f"el comando terminó con error (código {res.get('codigo')})" + (f": {error}" if error else ""))
        return
    clave = _clave_comprobacion(i, total)
    comprobar = accion["args"].get("comprobar")
    completo = _comprobar_completo(comprobar) if comprobar else None
    c0, c1 = foto_antes.get(clave), (completo[0][:160] if completo else None)
    texto_ok = completo[0] if completo and completo[1] else None  # solo se juzga con una comprobación que corrió bien
    if comprobar:
        ahora[clave] = c1
    medido = False
    if receta.get("esperado") and texto_ok is not None:
        medido = True
        if re.search(receta["esperado"], texto_ok, re.I):
            frases_ok.append(receta.get("frase_ok") or f"el comando terminó sin errores y la comprobación dice «{c1}»")
        else:
            frases_mal.append((receta.get("frase_mal") or "la comprobación no salió como se esperaba") + f" (dice «{c1}»)")
    elif receta.get("no_contiene") and texto_ok is not None:
        medido = True
        if receta["no_contiene"].lower() not in texto_ok.lower():
            frases_ok.append(receta.get("frase_ok") or "el comando terminó sin errores")
        else:
            frases_mal.append(receta.get("frase_mal") or "la comprobación dice que no cambió")
    if receta.get("sfc"):
        salida = (res.get("salida") or "").lower()
        if re.search(r"no encontr\w* ninguna infracci|did not find any integrity", salida):
            frases_ok.append("Windows revisó sus archivos y no encontró ninguno dañado"); medido = True
        elif re.search(r"(encontr\w* archivos da[nñ]ados y (los )?repar)|successfully repaired", salida):
            frases_ok.append("Windows encontró archivos dañados y los reparó"); medido = True
        elif re.search(r"no pudo reparar|unable to fix", salida):
            frases_mal.append("Windows encontró archivos dañados que no pudo reparar; eso necesita al primo"); medido = True
    sintomas = _sintomas(accion)
    if "red" in sintomas:
        r = _foto_red()
        ahora["red"] = r
        r0 = foto_antes.get("red") or {}
        medido = True
        if r["internet"] and r["dns"]:
            frases_ok.append("ya hay internet" if r0 and not r0.get("internet") else "el internet funciona")
        else:
            frases_mal.append("el comando terminó, pero sigue sin internet")
    if "rendimiento" in sintomas and foto_antes.get("cpu") is not None:
        ahora["cpu"] = medir_cpu(1.0)
    if "disco" in sintomas and foto_antes.get("libre_gb") is not None:
        import shutil
        ahora["libre_gb"] = round(shutil.disk_usage("C:\\").free / 2**30, 1)
    if "audio" in sintomas and foto_antes.get("audio") is not None:
        ahora["audio"] = _foto_audio()
    if not medido:
        info = "el comando terminó sin errores (código 0)"
        if comprobar and c1 is not None:
            info += (f"; la comprobación sigue diciendo «{c1}»" if c0 == c1 else
                     f"; la comprobación antes decía «{c0}» y ahora dice «{c1}»" if c0 is not None else
                     f"; la comprobación dice «{c1}»")
        frases_info.append(info)
    if receta.get("nota"):
        frases_info.append(receta["nota"])


def _pid_de(accion: dict) -> int | None:
    try:
        return int(accion["args"].get("pid"))
    except (KeyError, TypeError, ValueError):
        return None


def _leer_brillo_seguro() -> int | None:
    try:
        from herramientas import _leer_brillo
        return _leer_brillo()
    except Exception:
        return None


def _foto_red() -> dict:
    from herramientas import revisar_red
    r = revisar_red()
    return {"internet": r["internet"], "dns": r["dns"], "latencia_ms": r["latencia_ms"]}


def _relanzado(res: dict) -> bool:
    """¿Apareció otro proceso con el mismo ejecutable que no estaba antes de cerrar?

    Solo cuenta si su padre no es otro proceso del mismo programa (un navegador abre
    pestañas nuevas solo; eso no es «volverse a abrir»). Así se detecta un programa que
    se relanza solo, sea el de la demo o uno real.
    """
    exe = os.path.normcase(res.get("exe") or "")
    if not exe:
        return False
    previos = set(res.get("pids_previos") or [])
    mismos = {}
    for p in psutil.process_iter(["exe", "ppid"]):
        try:
            if p.info["exe"] and os.path.normcase(p.info["exe"]) == exe:
                mismos[p.pid] = p.info["ppid"]
        except (OSError, ValueError):
            pass
    for pid, ppid in mismos.items():
        if pid in previos or pid == res.get("pid"):
            continue
        if ppid in mismos or ppid in previos:
            continue  # lo abrió el mismo programa (otra pestaña o ventana interna)
        return True
    return False


def _sigue_vivo(res: dict) -> bool:
    """¿El mismo proceso (mismo PID y misma hora de inicio) sigue abierto?"""
    try:
        p = psutil.Process(int(res["pid"]))
        return res.get("creado") is None or abs(p.create_time() - res["creado"]) < 0.01
    except (psutil.Error, KeyError, TypeError, ValueError):
        return False


def _configuracion_abierta(espera: float = 4.0) -> bool:
    """¿Está abierta la app Configuración de Windows (SystemSettings.exe)?"""
    limite = time.time() + espera
    while True:
        for p in psutil.process_iter(["name"]):
            if (p.info["name"] or "").lower() == "systemsettings.exe":
                return True
        if time.time() >= limite:
            return False
        time.sleep(0.3)


def despues(acciones: list[dict], resultados: list[dict], foto_antes: dict) -> dict:
    """Mide otra vez y arma el veredicto en palabras sencillas."""
    nombres = [a["nombre"] for a in acciones]
    frases_ok, frases_mal, ahora = [], [], {}
    frases_info: list[str] = []  # hechos ciertos que no prueban que se arregló (p. ej. «terminó sin errores»)
    comandos = [a for a in acciones if a["nombre"] == "ejecutar_comando"]
    if "cerrar_proceso" in nombres:
        time.sleep(2.0)  # que el sistema se asiente
    for accion, res in zip(acciones, resultados):
        n = accion["nombre"]
        if n == "cerrar_proceso":
            prog = nombre_amable(res.get("nombre", "el programa"))
            if not res.get("ok"):
                frases_mal.append(f"no pude cerrar «{prog}»: {res.get('error', 'error desconocido')}")
                continue
            relanzado = _relanzado(res)
            vivo = _sigue_vivo(res)
            cpu = medir_cpu(1.5)
            ahora["cpu"] = cpu
            cpu0 = foto_antes.get("cpu")
            if vivo:
                frases_mal.append(f"«{prog}» sigue abierto; Windows no lo dejó cerrar")
            elif relanzado:
                frases_mal.append(f"cerré «{prog}», pero se volvió a abrir solo; eso necesita al primo")
            elif cpu0 is not None and cpu0 >= 50 and (foto_antes.get("cpu_proceso") or {}).get(
                    _pid_de(accion), 100) >= 8:
                # se cerró porque se comía el procesador: el CPU tiene que bajar de verdad
                # (un programa trabado casi no usa procesador: ahí basta con que ya no esté)
                if cpu <= max(cpu0 - 25, 40):
                    frases_ok.append(f"el procesador bajó de {cpu0:.0f} a {cpu:.0f} por ciento")
                else:
                    frases_mal.append(f"cerré «{prog}», pero el procesador sigue en {cpu:.0f} por ciento")
            else:
                frases_ok.append(f"«{prog}» ya está cerrado y no se volvió a abrir")
        elif n == "ajustar_audio":
            a = _foto_audio()
            ahora["audio"] = a
            a0 = foto_antes.get("audio") or {}
            pedido = accion["args"]
            bien = True
            if pedido.get("silenciado") is not None and a["silenciado"] != pedido["silenciado"]:
                bien = False
            musica_sigue = pedido.get("silenciado") is False and a["musica_silenciada"]
            if pedido.get("volumen") is not None and abs(a["volumen"] - int(pedido["volumen"])) > 2:
                bien = False
            if bien and not musica_sigue:
                if pedido.get("silenciado") is False:
                    if a0.get("musica_silenciada") and not a0.get("silenciado"):
                        frases_ok.append("la música ya no está en silencio")
                    elif a0.get("musica_silenciada"):
                        frases_ok.append("el sonido y la música ya no están en silencio")
                    else:
                        frases_ok.append("el sonido ya no está silenciado")
                if pedido.get("volumen") is not None:
                    frases_ok.append(f"el volumen quedó en {a['volumen']} por ciento")
            elif bien:
                frases_mal.append("la música sigue en silencio")
            else:
                frases_mal.append("el audio no quedó como se pidió")
        elif n == "limpiar_temporales":
            carpeta = config.CARPETAS_TEMP.get(accion["args"].get("carpeta", "demo"))
            mb = round(_tam_carpeta(carpeta)[0] / 2**20) if carpeta else None
            ahora["temporales_mb"] = mb
            mb0 = foto_antes.get("temporales_mb")
            if res.get("ok") and mb is not None and mb0 is not None and mb < mb0:
                frases_ok.append(f"los temporales bajaron de {mb0} a {mb} megas; están en la Papelera por si acaso")
            else:
                frases_mal.append("no se liberó espacio de temporales")
        elif n == "ajustar_brillo":
            pedido = int(accion["args"].get("nivel"))
            b = _leer_brillo_seguro()
            ahora["brillo"] = b
            b0 = foto_antes.get("brillo")
            if res.get("ok") and b is not None and abs(b - pedido) <= 5:
                desde = f"de {b0} a {b}" if b0 is not None else f"a {b}"
                verbo = "bajó" if b0 is not None and b < b0 else "subió"
                frases_ok.append(f"el brillo de la pantalla {verbo} {desde} por ciento")
            elif b is None:
                frases_mal.append("no pude volver a leer el brillo de la pantalla")
            else:
                frases_mal.append(f"el brillo no cambió como se pidió: está en {b} por ciento")
        elif n == "reparar_dns":
            r = _foto_red()
            ahora["red"] = r
            r0 = foto_antes.get("red") or {}
            if not res.get("ok"):
                frases_mal.append(f"no pude limpiar la memoria de direcciones: {res.get('error', 'error desconocido')}")
            elif r["internet"] and r["dns"]:
                if r0 and not (r0.get("internet") and r0.get("dns")):
                    frases_ok.append("limpié la memoria de direcciones y ya hay internet: las páginas se encuentran")
                else:
                    frases_ok.append("limpié la memoria de direcciones y el internet sigue funcionando bien")
            elif not r["internet"]:
                frases_mal.append("limpié la memoria de direcciones, pero sigue sin internet; puede ser el módem")
            else:
                frases_mal.append("limpié la memoria de direcciones, pero las páginas siguen sin encontrarse")
        elif n == "abrir_configuracion":
            from herramientas import PAGINAS_AMABLES
            pag = PAGINAS_AMABLES.get(accion["args"].get("pagina"), "la Configuración")
            abierta = res.get("ok") and _configuracion_abierta()
            ahora["configuracion_abierta"] = bool(abierta)
            if abierta:
                frases_ok.append(f"te abrí la página de «{pag}» en la Configuración")
            else:
                frases_mal.append(f"no se abrió la página de «{pag}»")
        elif n == "tomar_captura":
            ruta = Path(res.get("archivo") or "")
            existe = bool(res.get("ok")) and ruta.is_file() and ruta.stat().st_size > 0
            ahora["captura_kb"] = round(ruta.stat().st_size / 1024) if existe else 0
            if existe:
                frases_ok.append("guardé la captura en tu carpeta Imágenes, en «Capturas Primo»")
            else:
                frases_mal.append("no se guardó la captura")
        elif n == "avisar_al_primo":
            if res.get("ok"):
                frases_ok.append("le dejé el aviso al primo")
            else:
                frases_mal.append("no pude dejar el aviso al primo")
        elif n == "ejecutar_comando":
            i = next(k for k, a in enumerate(comandos) if a is accion)
            _verificar_comando(i, len(comandos), accion, res, foto_antes, ahora, frases_ok, frases_mal, frases_info)

    ok = bool(frases_ok or frases_info) and not frases_mal
    if ok and frases_ok:
        texto = "Comprobado: " + _unir(frases_ok) + ("; además, " + _unir(frases_info) if frases_info else "") + "."
    elif ok:
        # solo hechos (código 0, la comprobación): se dicen tal cual, sin «Comprobado»
        primero = _unir(frases_info)
        texto = primero[0].upper() + primero[1:] + "."
    elif frases_ok or frases_info:
        texto = "Comprobé a medias: " + _unir(frases_ok + frases_info) + ", pero " + _unir(frases_mal) + "."
    else:
        texto = "Ojo, no quedó: " + _unir(frases_mal) + "."
    return {"ok": ok, "texto": texto, "antes": foto_antes, "despues": ahora}


def _unir(frases: list[str]) -> str:
    return frases[0] if len(frases) == 1 else ", ".join(frases[:-1]) + " y " + frases[-1]


# ---------------------------------------------------------------- cifras del LLM

def _numeros(obj) -> list[float]:
    """Todos los números que aparecen en los resultados de las herramientas."""
    if isinstance(obj, bool):
        return []
    if isinstance(obj, (int, float)):
        return [float(obj)]
    if isinstance(obj, dict):
        return [n for v in obj.values() for n in _numeros(v)]
    if isinstance(obj, (list, tuple)):
        return [n for v in obj for n in _numeros(v)]
    return []


_PCT = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:%|por\s*ciento)", re.IGNORECASE)


def _numeros_de_comandos(obj) -> list[float]:
    """Números que aparecen en la salida de los comandos, y los porcentajes que se pueden sacar de ellos
    (por ejemplo capacidad actual / capacidad de fábrica para el desgaste de la batería)."""
    textos = []

    def juntar(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if k == "salida" and isinstance(v, str):
                    textos.append(v)
                else:
                    juntar(v)
        elif isinstance(x, (list, tuple)):
            for v in x:
                juntar(v)
    juntar(obj)
    nums = []
    for t in textos:
        nums += [float(n.replace(",", ".")) for n in re.findall(r"\d+(?:[.,]\d+)?", t)][:80]
    derivados = []
    for a in nums[:60]:
        for b in nums[:60]:
            if a and b and a < b:
                derivados += [a / b * 100, 100 - a / b * 100]
    return nums + derivados


def revisar_cifras(texto: str, resultados: list[dict], tolerancia: float = 2.0) -> list[str]:
    """Porcentajes del texto que no salen de ninguna medición (lista vacía = todo cuadra)."""
    medidos = _numeros(resultados) + _numeros_de_comandos(resultados)
    malos = []
    for m in _PCT.finditer(texto):
        valor = float(m.group(1).replace(",", "."))
        if not any(abs(valor - x) <= tolerancia for x in medidos):
            malos.append(m.group(0))
    return malos
