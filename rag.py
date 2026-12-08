"""RAG de fichas de soporte: búsqueda BM25 sobre fichas/fichas.json.

Uso desde otro módulo:
    import rag
    rag.buscar("no se oye la compu", k=3)   # -> lista de fichas con score
    rag.ficha_por_id("F09")                # -> dict o None
    rag.ids_validos()                      # -> {"F01", ..., "F20"}

Uso desde consola:
    python rag.py "me salió un aviso de virus"   (una consulta)
    python rag.py                                (modo interactivo)
"""

import json
import re
import sys
import unicodedata
from pathlib import Path

from rank_bm25 import BM25Okapi

# Ruta del archivo de fichas, relativa a este módulo (no al directorio actual).
RUTA_FICHAS = Path(__file__).resolve().parent / "fichas" / "fichas.json"

# Palabras muy comunes que no ayudan a distinguir una ficha de otra.
# Van sin acentos porque se comparan después de normalizar.
STOPWORDS = {
    "a", "al", "algo", "como", "con", "de", "del", "el", "ella", "en", "es",
    "esta", "este", "esto", "eso", "ha", "hay", "la", "las", "le", "les",
    "lo", "los", "me", "mi", "mis", "muy", "no", "nos", "o", "para", "pero",
    "por", "que", "se", "si", "su", "sus", "te", "tu", "un", "una", "y", "ya",
    "yo", "oye", "pues", "nomas", "ahi", "asi",
}

# Caché del índice: se llena la primera vez que alguien busca.
_fichas = None   # lista de dicts tal como vienen del JSON
_por_id = None   # {"F01": ficha, ...}
_bm25 = None     # índice BM25Okapi


def normalizar(texto: str) -> list[str]:
    """Convierte un texto en lista de palabras limpias.

    minúsculas -> sin acentos -> sin puntuación -> sin stopwords -> sin plural "s".
    """
    texto = texto.lower()
    # NFKD separa la letra de su acento; luego tiramos los acentos sueltos.
    texto = unicodedata.normalize("NFKD", texto)
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    # Todo lo que no sea letra o número se vuelve espacio.
    texto = re.sub(r"[^a-z0-9]+", " ", texto)
    palabras = []
    for p in texto.split():
        if p in STOPWORDS:
            continue
        # Raíz muy sencilla: "fotos" y "foto" cuentan igual.
        if len(p) > 3 and p.endswith("s"):
            p = p[:-1]
        palabras.append(p)
    return palabras


def _texto_indexable(ficha: dict) -> list[str]:
    """Une título + palabras clave (dos veces, para que pesen más) + pasos."""
    claves = " ".join(ficha.get("palabras_clave", []))
    partes = [ficha.get("titulo", ""), claves, claves, " ".join(ficha.get("pasos", []))]
    return normalizar(" ".join(partes))


def _cargar():
    """Lee el JSON y arma el índice una sola vez."""
    global _fichas, _por_id, _bm25
    if _bm25 is not None:
        return
    with open(RUTA_FICHAS, encoding="utf-8") as f:
        _fichas = json.load(f)
    _por_id = {f["id"]: f for f in _fichas}
    _bm25 = BM25Okapi([_texto_indexable(f) for f in _fichas])


def buscar(consulta: str, k: int = 3) -> list[dict]:
    """Regresa hasta k fichas ordenadas por relevancia (score > 0)."""
    _cargar()
    palabras = normalizar(consulta or "")
    if not palabras or k <= 0:
        return []
    scores = _bm25.get_scores(palabras)
    orden = sorted(range(len(_fichas)), key=lambda i: scores[i], reverse=True)
    resultados = []
    for i in orden[:k]:
        if scores[i] <= 0:
            break
        f = _fichas[i]
        resultados.append({
            "id": f["id"],
            "titulo": f["titulo"],
            "pasos": list(f["pasos"]),
            "nota": f["nota"],
            "score": round(float(scores[i]), 2),
        })
    return resultados


def ficha_por_id(id: str) -> dict | None:
    """Regresa la ficha completa con ese id (por ejemplo "F09"), o None."""
    _cargar()
    ficha = _por_id.get((id or "").strip().upper())
    return dict(ficha) if ficha else None


def ids_validos() -> set[str]:
    """Conjunto de ids que existen en fichas.json."""
    _cargar()
    return set(_por_id)


def _imprimir(consulta: str):
    resultados = buscar(consulta)
    if not resultados:
        print("  (ninguna ficha coincide)")
    for r in resultados:
        print(f"  [{r['id']}] {r['titulo']}  (score {r['score']})")
        for n, paso in enumerate(r["pasos"], 1):
            print(f"      {n}. {paso}")
        print(f"      Nota: {r['nota']}")


if __name__ == "__main__":
    # En Windows la consola a veces no es UTF-8; esto evita errores con acentos.
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    if len(sys.argv) > 1:
        _imprimir(" ".join(sys.argv[1:]))
    else:
        print("Escribe tu duda (Enter vacío para salir).")
        while True:
            try:
                consulta = input("> ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if not consulta:
                break
            _imprimir(consulta)
