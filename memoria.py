"""Memoria de largo plazo en SQLite: incidentes, preferencias y avisos al primo."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta

import config

_ESQUEMA = """
CREATE TABLE IF NOT EXISTS incidentes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fecha TEXT NOT NULL,
    queja TEXT,
    causa TEXT,
    accion TEXT,
    medicion TEXT,
    resuelto INTEGER
);
CREATE TABLE IF NOT EXISTS preferencias (clave TEXT PRIMARY KEY, valor TEXT);
CREATE TABLE IF NOT EXISTS avisos (id INTEGER PRIMARY KEY AUTOINCREMENT, fecha TEXT, mensaje TEXT);
"""


def _con() -> sqlite3.Connection:
    con = sqlite3.connect(config.HISTORIAL_DB)
    con.row_factory = sqlite3.Row
    con.executescript(_ESQUEMA)
    return con


def registrar_incidente(queja: str, causa: str, accion: str, medicion: dict, resuelto: bool,
                        fecha: datetime | None = None) -> None:
    with _con() as con:
        con.execute("INSERT INTO incidentes (fecha, queja, causa, accion, medicion, resuelto) VALUES (?,?,?,?,?,?)",
                    ((fecha or datetime.now()).isoformat(timespec="seconds"), queja, causa, accion,
                     json.dumps(medicion, ensure_ascii=False), int(resuelto)))


def ultimos_incidentes(n: int = 5) -> list[dict]:
    with _con() as con:
        filas = con.execute("SELECT fecha, queja, causa, accion, resuelto FROM incidentes ORDER BY fecha DESC LIMIT ?",
                            (n,)).fetchall()
    return [dict(f) for f in filas]


def causas_repetidas(dias: int = 30) -> list[dict]:
    desde = (datetime.now() - timedelta(days=dias)).isoformat()
    with _con() as con:
        filas = con.execute(
            "SELECT causa, COUNT(*) AS veces, MIN(fecha) AS primera, MAX(fecha) AS ultima FROM incidentes "
            "WHERE fecha >= ? AND causa IS NOT NULL GROUP BY causa HAVING COUNT(*) >= 2", (desde,)).fetchall()
    return [dict(f) for f in filas]


def veces_causa(causa: str, dias: int = 30) -> list[str]:
    """Fechas en que ya pasó esta causa (para decir «esto ya pasó el ...»)."""
    desde = (datetime.now() - timedelta(days=dias)).isoformat()
    with _con() as con:
        filas = con.execute("SELECT fecha FROM incidentes WHERE causa = ? AND fecha >= ? ORDER BY fecha",
                            (causa, desde)).fetchall()
    return [f["fecha"] for f in filas]


def guardar_preferencia(clave: str, valor: str) -> None:
    with _con() as con:
        con.execute("INSERT OR REPLACE INTO preferencias (clave, valor) VALUES (?, ?)", (clave, valor))


def preferencias() -> dict:
    with _con() as con:
        return {f["clave"]: f["valor"] for f in con.execute("SELECT clave, valor FROM preferencias")}


def guardar_aviso(mensaje: str) -> None:
    with _con() as con:
        con.execute("INSERT INTO avisos (fecha, mensaje) VALUES (?, ?)", (datetime.now().isoformat(timespec="seconds"), mensaje))


def sembrar_historial() -> None:
    """Incidentes ficticios con fechas pasadas, para demostrar la memoria en la exposición."""
    hoy = datetime.now()
    registrar_incidente("la compu está lentísima", "programa «actualizador falso» consumiendo el procesador",
                        "cerrar_proceso", {"cpu_antes": 98, "cpu_despues": 14}, True, hoy - timedelta(days=12))
    registrar_incidente("no se oye nada", "audio silenciado", "ajustar_audio",
                        {"silenciado_antes": True, "silenciado_despues": False}, True, hoy - timedelta(days=20))


def borrar_todo() -> None:
    with _con() as con:
        con.executescript("DELETE FROM incidentes; DELETE FROM preferencias; DELETE FROM avisos;")


if __name__ == "__main__":
    import sys
    if "--sembrar" in sys.argv:
        borrar_todo()
        sembrar_historial()
        print("Historial de demo sembrado.")
    print(json.dumps({"incidentes": ultimos_incidentes(), "repetidos": causas_repetidas(),
                      "preferencias": preferencias()}, ensure_ascii=False, indent=2))
