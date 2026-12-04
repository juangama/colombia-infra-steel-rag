"""Carga de documentos del corpus verificado (.md con front-matter, .pdf y .txt con .meta.yaml)."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from src.rag.schemas import DocumentMetadata, SourceDocument

PLANTILLA_NOMBRE = "PLANTILLA_DOCUMENTO.md"
EXTENSIONES_SOPORTADAS = (".md", ".pdf", ".txt")
SUFIJO_META = ".meta.yaml"
CAMPOS_FECHA = ("fecha_publicacion", "fecha_ingesta")

_FRONT_MATTER = re.compile(r"\A﻿?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)


class CorpusError(Exception):
    """Error de carga o de metadatos de un documento del corpus."""


def es_ignorado(path: Path) -> bool:
    """True para la plantilla, archivos ocultos/privados, sidecars .meta.yaml y extensiones no soportadas."""
    nombre = path.name
    if nombre == PLANTILLA_NOMBRE or nombre.startswith(("_", ".")):
        return True
    if nombre.endswith(SUFIJO_META):
        return True
    return path.suffix.lower() not in EXTENSIONES_SOPORTADAS


def iter_document_paths(root: Path) -> Iterator[Path]:
    """Recorre `root` recursivamente en orden determinista y omite carpetas ocultas o con '_'."""
    root = Path(root)
    for path in sorted(root.rglob("*")):
        relativas = path.relative_to(root).parts[:-1]
        if any(p.startswith(("_", ".")) for p in relativas):
            continue
        if path.is_file() and not es_ignorado(path):
            yield path


def sha256_archivo(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for bloque in iter(lambda: f.read(1 << 16), b""):
            h.update(bloque)
    return h.hexdigest()


def split_front_matter(texto: str, origen: str = "") -> tuple[dict[str, Any], str]:
    """Separa el front-matter YAML (entre '---') del cuerpo markdown."""
    m = _FRONT_MATTER.match(texto)
    if not m:
        raise CorpusError(f"{origen}: falta el front-matter YAML entre lineas '---' al inicio del archivo")
    try:
        datos = yaml.safe_load(m.group(1))
    except yaml.YAMLError as exc:
        raise CorpusError(f"{origen}: front-matter YAML invalido: {exc}") from exc
    if not isinstance(datos, dict):
        raise CorpusError(f"{origen}: el front-matter debe ser un mapeo clave: valor")
    return datos, texto[m.end():]


def _limpiar_crudo(datos: dict[str, Any]) -> dict[str, Any]:
    """Fechas vacias ('' o null) -> None; el resto lo valida pydantic."""
    limpio = dict(datos)
    for campo in CAMPOS_FECHA:
        valor = limpio.get(campo)
        if isinstance(valor, str) and not valor.strip():
            limpio[campo] = None
    return limpio


def build_metadata(datos: dict[str, Any], origen: str = "") -> DocumentMetadata:
    """Valida un diccionario de metadatos; traduce errores de pydantic a CorpusError."""
    try:
        return DocumentMetadata.model_validate(_limpiar_crudo(datos))
    except ValidationError as exc:
        detalles = "; ".join(
            f"{'.'.join(str(x) for x in e['loc']) or '?'}: {e['msg']}" for e in exc.errors()
        )
        raise CorpusError(f"{origen}: metadatos invalidos -> {detalles}") from exc


def ruta_meta(path: Path) -> Path:
    """Ruta del sidecar de metadatos: informe.pdf -> informe.meta.yaml."""
    return path.with_name(path.stem + SUFIJO_META)


def _leer_meta_sidecar(path: Path) -> dict[str, Any]:
    meta = ruta_meta(path)
    if not meta.exists():
        raise CorpusError(f"{path}: falta el archivo de metadatos {meta.name}")
    try:
        datos = yaml.safe_load(meta.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise CorpusError(f"{meta}: YAML invalido: {exc}") from exc
    if not isinstance(datos, dict):
        raise CorpusError(f"{meta}: debe contener un mapeo clave: valor")
    return datos


def extraer_texto_pdf(path: Path) -> str:
    """Texto de un PDF con marcadores '[pagina N]' (1-indexado) antes de cada pagina."""
    from pypdf import PdfReader

    try:
        reader = PdfReader(str(path))
        paginas = [(page.extract_text() or "").strip() for page in reader.pages]
    except Exception as exc:  # pypdf lanza varios tipos segun el dano del archivo
        raise CorpusError(f"{path}: no se pudo leer el PDF: {exc}") from exc
    return "\n\n".join(f"[pagina {i}]\n{t}".rstrip() for i, t in enumerate(paginas, start=1))


def _leer_texto(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig")


def load_document(path: Path) -> SourceDocument:
    """Carga un documento del corpus y sus metadatos. Lanza CorpusError si algo falta."""
    path = Path(path)
    if not path.is_file():
        raise CorpusError(f"{path}: el archivo no existe")
    ext = path.suffix.lower()
    if ext == ".md":
        datos, texto = split_front_matter(_leer_texto(path), str(path))
    elif ext == ".pdf":
        datos, texto = _leer_meta_sidecar(path), extraer_texto_pdf(path)
    elif ext == ".txt":
        datos, texto = _leer_meta_sidecar(path), _leer_texto(path)
    else:
        raise CorpusError(f"{path}: extension no soportada ({ext})")
    metadata = build_metadata(datos, str(path))
    return SourceDocument(
        metadata=metadata,
        texto=texto.strip(),
        ruta_origen=str(path),
        sha256=sha256_archivo(path),
    )
