"""Clasifica los archivos de un proceso y elige cuales descargar para obtener cantidades de acero.

Hecho que sostiene este modulo: los datasets 'SECOP II - Archivos Descarga' de datos.gov.co
listan TODOS los archivos de cada proceso (nombre, tamano, fecha y URL). Por eso el
presupuesto se puede ubicar sin navegar el portal: solo hace falta reconocerlo por su nombre.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

from src.extraction.text_utils import normalize_text

CATEGORIAS = (
    "presupuesto",            # Formulario 1 / presupuesto oficial / cantidades de obra
    "apu",                    # analisis de precios unitarios
    "propuesta_economica",    # formato de oferta (mismos items y cantidades)
    "modificacion_cantidades",  # actas de mayores/menores cantidades, items no previstos
    "comprimido",             # zip/rar que podria contener lo anterior
    "excluido",
    "otro",
)

_EXCLUIR = re.compile(
    r"disponibilidad presupuestal|registro presupuestal|\bcdp\b|cronograma|capacidad residual|"
    r"experiencia|glosario|pacto|minuta|carta|poliza|garantia|certificado|planilla|"
    r"orden de inicio|acta de inicio|resolucion|aviso|matriz|riesgo"
)
_MODIFICACION = re.compile(
    r"(modificacion|mayores|menores).{0,40}(cantidad|item)|items? no previsto|balance de (obra|cantidades)"
)
_PRESUPUESTO = re.compile(
    r"\bpresupuesto\b|\bppto\b|formulario (no )?1\b|formulario de presupuesto|cantidades de obra|"
    r"formulario de cantidades|lista de cantidades|\bpresupuesto oficial\b"
)
_APU = re.compile(r"\bapus?\b|analisis (de )?precios|precios unitarios|analisis unitarios")
_PROPUESTA = re.compile(r"(propuesta|ppta|oferta) economica|propuetsa economica")
_COMPRIMIDO_UTIL = re.compile(r"proceso|pliego|anexo|estudio|presupuesto|formulario|tecnic|soporte")
_LOTE = re.compile(r"\b(?:grupo|lote)\s*(?:no\.?\s*|n\s*)?(\d{1,2})\b|\bg(\d{1,2})\b")
_ADENDA = re.compile(r"adenda\s*(?:no\.?\s*|n\s*)?(\d{1,2})?")

PESO_CATEGORIA = {
    "presupuesto": 10.0, "apu": 6.0, "propuesta_economica": 5.0,
    "modificacion_cantidades": 4.0, "comprimido": 1.0, "otro": 0.0, "excluido": -100.0,
}
PESO_EXTENSION = {"xlsx": 3.0, "xlsm": 3.0, "xls": 2.5, "csv": 2.0, "pdf": 1.0, "zip": 0.5, "rar": 0.2, "7z": 0.2}
EXTENSIONES_COMPRIMIDAS = {"zip", "rar", "7z"}


@dataclass
class Documento:
    id_documento: str
    proceso: str
    nombre_archivo: str
    extension: str
    tamano_bytes: int
    fecha_carga: datetime | None
    url_descarga: str
    id_contrato_documento: str | None = None
    dataset_origen: str | None = None
    categoria: str = "otro"
    lote: str | None = None
    puntaje: float = 0.0
    motivos: list[str] = field(default_factory=list)


def _tokens(nombre: str) -> str:
    """Normaliza y separa por '_', '-' y '.', comunes en nombres de archivo ('H_FORMULARIO_PRESUPUESTO')."""
    return re.sub(r"[_\W]+", " ", normalize_text(nombre)).strip()


def classify_name(nombre: str, extension: str) -> str:
    n = _tokens(nombre)
    ext = (extension or "").lower().lstrip(".")
    if _MODIFICACION.search(n):
        return "modificacion_cantidades"
    if _PRESUPUESTO.search(n):
        return "presupuesto"
    if _APU.search(n):
        return "apu"
    if _PROPUESTA.search(n):
        return "propuesta_economica"
    if _EXCLUIR.search(n):
        return "excluido"
    if ext in EXTENSIONES_COMPRIMIDAS and _COMPRIMIDO_UTIL.search(n):
        return "comprimido"
    return "otro"


def detect_lote(nombre: str) -> str | None:
    m = _LOTE.search(_tokens(nombre))
    if not m:
        return None
    return str(int(m.group(1) or m.group(2)))


def score(doc: Documento) -> float:
    n = _tokens(doc.nombre_archivo)
    s = PESO_CATEGORIA[doc.categoria] + PESO_EXTENSION.get(doc.extension.lower(), 0.0)
    if "definitiv" in n:
        s += 1.0
        doc.motivos.append("version_definitiva")
    if m := _ADENDA.search(n):
        s += 1.0 + 0.1 * int(m.group(1) or 0)
        doc.motivos.append("version_adenda")
    if "propuesta" in n and doc.categoria == "presupuesto":
        s -= 0.5  # 'ppto oficial & ppta economica' sigue siendo util, pero el oficial puro gana
    return s


def enrich(doc: Documento) -> Documento:
    doc.categoria = classify_name(doc.nombre_archivo, doc.extension)
    doc.lote = detect_lote(doc.nombre_archivo)
    doc.puntaje = score(doc)
    return doc


def _dedupe(docs: list[Documento]) -> list[Documento]:
    """El mismo archivo suele subirse varias veces (aviso, borrador, definitivo): conserva el ultimo."""
    best: dict[tuple[str, int], Documento] = {}
    for d in docs:
        key = (normalize_text(d.nombre_archivo), d.tamano_bytes)
        prev = best.get(key)
        if prev is None or (d.fecha_carga or datetime.min) > (prev.fecha_carga or datetime.min):
            best[key] = d
    return list(best.values())


def _rank_key(d: Documento) -> tuple[float, datetime]:
    return (d.puntaje, d.fecha_carga or datetime.min)


def select_for_process(docs: list[Documento], incluir_apu: bool = True, max_modificaciones: int = 3) -> list[Documento]:
    """Elige los archivos a descargar de UN proceso.

    - Mejor 'presupuesto' por lote (si no hay, la mejor 'propuesta_economica' de ese lote).
    - Mejor 'apu' por lote (opcional).
    - Hasta `max_modificaciones` actas de cambio de cantidades (cantidades reales ejecutadas).
    - Comprimidos solo si el proceso no tiene ningun presupuesto ni propuesta suelta.
    """
    docs = _dedupe([enrich(d) for d in docs])
    by_cat: dict[str, list[Documento]] = {c: [] for c in CATEGORIAS}
    for d in docs:
        by_cat[d.categoria].append(d)

    def best_per_lote(items: list[Documento]) -> dict[str | None, Documento]:
        out: dict[str | None, Documento] = {}
        for d in sorted(items, key=_rank_key, reverse=True):
            out.setdefault(d.lote, d)
        return out

    elegidos: list[Documento] = []
    presup = best_per_lote(by_cat["presupuesto"])
    propuesta = best_per_lote(by_cat["propuesta_economica"])
    for lote, d in propuesta.items():
        presup.setdefault(lote, d)
    elegidos.extend(presup.values())
    if incluir_apu:
        elegidos.extend(best_per_lote(by_cat["apu"]).values())
    mods = sorted(by_cat["modificacion_cantidades"], key=lambda d: d.fecha_carga or datetime.min, reverse=True)
    elegidos.extend(mods[:max_modificaciones])
    if not presup:
        comp = sorted(by_cat["comprimido"], key=lambda d: d.tamano_bytes, reverse=True)
        elegidos.extend(comp[:2])
    return elegidos
