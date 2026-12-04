"""Chunking consciente de estructura: encabezados markdown, tablas y paginas de PDF."""

from __future__ import annotations

import re
from dataclasses import dataclass

from src.rag.schemas import Chunk, SourceDocument

PAGE_MARKER = re.compile(r"^[ \t]*\[pagina (\d+)\][ \t]*$", re.MULTILINE)
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_TABLE_SEP = re.compile(r"^\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?$")
_SENTENCE_END = re.compile(r"(?<=[.;:!?])\s+")
SEPARADOR_SECCION = " > "


@dataclass(frozen=True)
class _Bloque:
    """Unidad atomica de contenido: un parrafo de prosa o una tabla completa."""

    tipo: str  # 'prosa' | 'tabla'
    texto: str
    seccion: str


# ------------------------------------------------------------------ parseo en bloques
def _es_fila_tabla(linea: str) -> bool:
    return linea.lstrip().startswith("|")


def _ruta_seccion(encabezados: list[tuple[int, str]], pagina: int | None) -> str:
    partes = [titulo for _, titulo in encabezados]
    if pagina is not None:
        partes.append(f"pagina {pagina}")
    return SEPARADOR_SECCION.join(partes)


class _Parser:
    """Recorre las lineas y acumula bloques con su ruta de seccion vigente."""

    def __init__(self) -> None:
        self.bloques: list[_Bloque] = []
        self.encabezados: list[tuple[int, str]] = []
        self.pagina: int | None = None
        self.buffer: list[str] = []
        self.tipo_buffer: str | None = None

    def seccion(self) -> str:
        return _ruta_seccion(self.encabezados, self.pagina)

    def flush(self) -> None:
        texto = "\n".join(self.buffer).strip()
        if texto and self.tipo_buffer:
            self.bloques.append(_Bloque(self.tipo_buffer, texto, self.seccion()))
        self.buffer, self.tipo_buffer = [], None

    def agregar(self, linea: str, tipo: str) -> None:
        if self.tipo_buffer != tipo:
            self.flush()
            self.tipo_buffer = tipo
        self.buffer.append(linea.rstrip())

    def encabezado(self, nivel: int, titulo: str) -> None:
        self.flush()
        self.encabezados = [(n, t) for n, t in self.encabezados if n < nivel]
        self.encabezados.append((nivel, titulo.strip()))

    def procesar(self, linea: str) -> None:
        pagina = PAGE_MARKER.match(linea)
        heading = _HEADING.match(linea)
        if pagina:
            self.flush()
            self.pagina = int(pagina.group(1))
        elif heading:
            self.encabezado(len(heading.group(1)), heading.group(2))
        elif not linea.strip():
            self.flush()
        elif _es_fila_tabla(linea):
            self.agregar(linea.strip(), "tabla")
        else:
            self.agregar(linea, "prosa")


def parse_blocks(texto: str) -> list[_Bloque]:
    parser = _Parser()
    for linea in texto.splitlines():
        parser.procesar(linea)
    parser.flush()
    return parser.bloques


# ------------------------------------------------------------------ division de piezas grandes
def _cortar_por(texto: str, max_chars: int, patron: re.Pattern[str] | None) -> list[str]:
    """Empaqueta fragmentos (frases o palabras) hasta max_chars; corte duro como ultimo recurso."""
    if patron is None:
        return [texto[i:i + max_chars] for i in range(0, len(texto), max_chars)]
    piezas, actual = [], ""
    for frag in patron.split(texto):
        frag = frag.strip()
        if not frag:
            continue
        candidato = f"{actual} {frag}".strip()
        if len(candidato) <= max_chars:
            actual = candidato
            continue
        if actual:
            piezas.append(actual)
        actual = frag
    if actual:
        piezas.append(actual)
    return piezas


def split_long_text(texto: str, max_chars: int) -> list[str]:
    """Divide un parrafo largo por frases, luego por palabras y, si hace falta, por caracteres."""
    if len(texto) <= max_chars:
        return [texto]
    salida: list[str] = []
    for frase in _cortar_por(texto, max_chars, _SENTENCE_END):
        if len(frase) <= max_chars:
            salida.append(frase)
            continue
        for palabra_pack in _cortar_por(frase, max_chars, re.compile(r"\s+")):
            salida.extend(_cortar_por(palabra_pack, max_chars, None))
    return salida


def split_table(tabla: str, max_chars: int) -> list[str]:
    """Divide una tabla por filas repitiendo encabezado y separadora; nunca parte una fila."""
    if len(tabla) <= max_chars:
        return [tabla]
    filas = tabla.splitlines()
    cabecera = filas[:2] if len(filas) > 1 and _TABLE_SEP.match(filas[1].strip()) else []
    cuerpo = filas[len(cabecera):]
    partes: list[str] = []
    actual: list[str] = []
    for fila in cuerpo:
        candidato = "\n".join([*cabecera, *actual, fila])
        if actual and len(candidato) > max_chars:
            partes.append("\n".join([*cabecera, *actual]))
            actual = []
        actual.append(fila)
    if actual:
        partes.append("\n".join([*cabecera, *actual]))
    return partes


# ------------------------------------------------------------------ empaquetado
def _cola_overlap(texto: str, overlap_chars: int) -> str:
    """Ultimos `overlap_chars` del texto, empezando en limite de palabra."""
    if overlap_chars <= 0 or len(texto) <= overlap_chars:
        return texto if overlap_chars > 0 else ""
    cola = texto[-overlap_chars:]
    espacio = cola.find(" ")
    return cola[espacio + 1:] if 0 <= espacio < len(cola) - 1 else cola


class _Empaquetador:
    """Agrupa bloques de una misma seccion en piezas de hasta max_chars."""

    def __init__(self, max_chars: int, overlap_chars: int) -> None:
        self.max_chars = max_chars
        self.overlap_chars = overlap_chars
        self.salida: list[tuple[str, str]] = []  # (seccion, texto)
        self.actual: list[str] = []
        self.seccion = ""
        self.tiene_tabla = False
        self.cola_prosa = ""  # texto para overlap; vacio si el ultimo chunk no fue prosa pura

    def emitir(self) -> None:
        if not self.actual:
            return
        texto = "\n\n".join(self.actual)
        self.salida.append((self.seccion, texto))
        self.cola_prosa = "" if self.tiene_tabla else _cola_overlap(texto, self.overlap_chars)
        self.actual, self.tiene_tabla = [], False

    def cambiar_seccion(self, seccion: str) -> None:
        if seccion != self.seccion:
            self.emitir()
            self.seccion, self.cola_prosa = seccion, ""

    def cabe(self, texto: str) -> bool:
        return len("\n\n".join([*self.actual, texto])) <= self.max_chars

    def agregar_prosa(self, texto: str) -> None:
        for pieza in split_long_text(texto, self.max_chars):
            if not self.cabe(pieza):
                self.emitir()
            if not self.actual and self.cola_prosa:
                con_overlap = f"{self.cola_prosa} {pieza}"
                if len(con_overlap) <= self.max_chars:
                    pieza = con_overlap
            self.actual.append(pieza)

    def agregar_tabla(self, texto: str) -> None:
        if self.cabe(texto):
            self.actual.append(texto)
            self.tiene_tabla = True
            return
        self.emitir()
        partes = split_table(texto, self.max_chars)
        for parte in partes[:-1]:
            self.actual, self.tiene_tabla = [parte], True
            self.emitir()
        self.actual, self.tiene_tabla = [partes[-1]], True


def pack_blocks(bloques: list[_Bloque], max_chars: int, overlap_chars: int) -> list[tuple[str, str]]:
    emp = _Empaquetador(max_chars, overlap_chars)
    for b in bloques:
        emp.cambiar_seccion(b.seccion)
        if b.tipo == "tabla":
            emp.agregar_tabla(b.texto)
        else:
            emp.agregar_prosa(b.texto)
    emp.emitir()
    return emp.salida


def chunk_document(doc: SourceDocument, max_chars: int = 1200, overlap_chars: int = 150) -> list[Chunk]:
    """Divide un documento en chunks deterministas con posiciones 0..n-1."""
    if max_chars <= 0:
        raise ValueError("max_chars debe ser positivo")
    if not 0 <= overlap_chars < max_chars:
        raise ValueError("overlap_chars debe estar en [0, max_chars)")
    piezas = pack_blocks(parse_blocks(doc.texto), max_chars, overlap_chars)
    return [
        Chunk(doc_id=doc.metadata.doc_id, posicion=i, texto=texto, seccion=seccion, metadata=doc.metadata)
        for i, (seccion, texto) in enumerate(piezas)
    ]
