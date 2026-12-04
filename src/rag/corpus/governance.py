"""Gobernanza del corpus: dominio/nivel, estado de auditoria, duplicados y texto extraible."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from urllib.parse import urlparse

from src.rag.corpus.chunker import PAGE_MARKER
from src.rag.policy import FuentesPolicy
from src.rag.schemas import SourceDocument

ESTADO_INDEXABLE = "aprobado"
MIN_CARACTERES_UTILES = 200
MOTIVO_SIN_TEXTO = "sin_texto_extraible_requiere_ocr"
PREFIJO_NO_APROBADO = "estado_no_aprobado"


@dataclass(frozen=True)
class Rechazo:
    """Documento (o archivo) excluido del indice con sus motivos."""

    ruta: str
    doc_id: str | None
    motivos: tuple[str, ...]


@dataclass
class ValidationReport:
    """Resultado de la gobernanza sobre un corpus."""

    indexables: list[SourceDocument] = field(default_factory=list)
    rechazados: list[Rechazo] = field(default_factory=list)
    no_aprobados: list[SourceDocument] = field(default_factory=list)
    duplicados: dict[str, list[str]] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.rechazados

    def resumen(self) -> str:
        return (
            f"indexables={len(self.indexables)} rechazados={len(self.rechazados)} "
            f"no_aprobados={len(self.no_aprobados)} doc_id_duplicados={len(self.duplicados)}"
        )


def caracteres_utiles(texto: str) -> int:
    """Cuenta caracteres alfanumericos sin contar los marcadores '[pagina N]'."""
    return sum(ch.isalnum() for ch in PAGE_MARKER.sub("", texto))


def _problemas_dominio(doc: SourceDocument, policy: FuentesPolicy) -> list[str]:
    url = str(doc.metadata.url_oficial)
    declarado = int(doc.metadata.nivel_verificacion)
    real = policy.nivel_de_url(url)
    if real is None:
        host = urlparse(url).hostname or url
        return [f"dominio_no_permitido:{host}"]
    if not policy.url_permitida_para_nivel(url, declarado):
        return [f"nivel_inconsistente:declarado={declarado},dominio={real}"]
    return []


def validate_document(doc: SourceDocument, policy: FuentesPolicy) -> list[str]:
    """Lista de problemas del documento; vacia si es indexable."""
    problemas = _problemas_dominio(doc, policy)
    if caracteres_utiles(doc.texto) < MIN_CARACTERES_UTILES:
        problemas.append(MOTIVO_SIN_TEXTO)
    estado = doc.metadata.estado_auditoria
    if policy.solo_estado_aprobado and estado != ESTADO_INDEXABLE:
        problemas.append(f"{PREFIJO_NO_APROBADO}:{estado}")
    return problemas


def _duplicados(docs: list[SourceDocument]) -> dict[str, list[str]]:
    rutas: dict[str, list[str]] = defaultdict(list)
    for d in docs:
        rutas[d.metadata.doc_id].append(d.ruta_origen)
    return {k: v for k, v in sorted(rutas.items()) if len(v) > 1}


def _solo_no_aprobado(problemas: list[str]) -> bool:
    return bool(problemas) and all(p.startswith(PREFIJO_NO_APROBADO) for p in problemas)


def validate_corpus(
    docs: list[SourceDocument],
    policy: FuentesPolicy,
    errores_carga: list[Rechazo] | None = None,
) -> ValidationReport:
    """Clasifica cada documento en indexable, no aprobado o rechazado.

    Un doc_id repetido rechaza TODAS sus copias: no hay forma segura de elegir una.
    Un documento solo 'no aprobado' (sin otros problemas) va a `no_aprobados`; con
    cualquier otro problema va a `rechazados` con todos sus motivos.
    """
    report = ValidationReport(rechazados=list(errores_carga or []))
    report.duplicados = _duplicados(docs)
    for doc in docs:
        problemas = validate_document(doc, policy)
        rutas_dup = report.duplicados.get(doc.metadata.doc_id)
        if rutas_dup:
            otras = [r for r in rutas_dup if r != doc.ruta_origen]
            problemas.insert(0, f"doc_id_duplicado:{doc.metadata.doc_id}:{'|'.join(otras)}")
        if not problemas:
            report.indexables.append(doc)
        elif _solo_no_aprobado(problemas):
            report.no_aprobados.append(doc)
        else:
            report.rechazados.append(Rechazo(doc.ruta_origen, doc.metadata.doc_id, tuple(problemas)))
    return report
