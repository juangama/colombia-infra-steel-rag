"""Importa archivos descargados a mano (navegador) y los asigna a su proceso/contrato.

El indice oficial trae nombre y tamano exacto de cada archivo: con eso se identifica
sin ambiguedad que archivo es, aunque el navegador lo renombre ('archivo (1).xlsx').
"""

from __future__ import annotations

import hashlib
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from src.acquisition.downloader import EXPECTED, safe_filename, sniff
from src.acquisition.selector import Documento
from src.extraction.text_utils import normalize_text

_COPY_SUFFIX = re.compile(r"\s*\(\d+\)(?=\.[^.]+$)")


def _norm_name(name: str) -> str:
    return normalize_text(_COPY_SUFFIX.sub("", name))


@dataclass
class Importado:
    archivo: Path
    documento: Documento | None
    destino: Path | None
    estado: str  # importado | sin_coincidencia | ambiguo | contenido_invalido
    sha256: str | None = None


def match_file(path: Path, candidatos: list[Documento]) -> tuple[Documento | None, str]:
    size = path.stat().st_size
    same_size = [d for d in candidatos if d.tamano_bytes == size]
    if not same_size:
        return None, "sin_coincidencia"
    by_name = [d for d in same_size if _norm_name(d.nombre_archivo) == _norm_name(path.name)]
    pool = by_name or same_size
    # Un mismo archivo subido varias veces tiene distinto id_documento: si nombre+tamano
    # coinciden y todos son del mismo proceso, cualquiera sirve (tomamos el mas reciente).
    if len({d.proceso for d in pool}) == 1:
        return max(pool, key=lambda d: d.fecha_carga.timestamp() if d.fecha_carga else 0), "importado"
    return None, "ambiguo"


def import_inbox(inbox: Path, candidatos: list[Documento], destino_por_proceso) -> list[Importado]:
    resultados: list[Importado] = []
    for path in sorted(p for p in inbox.rglob("*") if p.is_file() and not p.name.startswith((".", "~$"))):
        doc, estado = match_file(path, candidatos)
        if doc is None:
            resultados.append(Importado(path, None, None, estado))
            continue
        with path.open("rb") as f:
            head = f.read(16)
        esperado = EXPECTED.get(doc.extension.lower())
        if esperado and sniff(head) != esperado:
            resultados.append(Importado(path, doc, None, "contenido_invalido"))
            continue
        dest_dir: Path = destino_por_proceso(doc.proceso)
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / safe_filename(doc)
        shutil.move(str(path), dest)
        sha = hashlib.sha256(dest.read_bytes()).hexdigest()
        resultados.append(Importado(path, doc, dest, "importado", sha))
    return resultados
