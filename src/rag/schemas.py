"""Contratos de datos COMPARTIDOS del Flujo A. Los modulos corpus/, index/ y answer/ dependen de
este archivo: cambiarlo exige revisar los tres.
"""

from __future__ import annotations

import hashlib
from datetime import date
from enum import IntEnum
from typing import Literal

from pydantic import BaseModel, Field, HttpUrl, field_validator

EstadoAuditoria = Literal["borrador", "pendiente_ingesta", "en_revision", "aprobado", "rechazado"]


class NivelVerificacion(IntEnum):
    OFICIAL_PRIMARIO = 1   # DNP, MinHacienda, SECOP, DANE, ANI, INVIAS...: fuente de verdad de cifras
    TECNICO_GREMIAL = 2    # CCI, Camacero, Fedesarrollo...: calibracion y benchmarks
    PRENSA_CURADA = 3      # prensa: declaraciones y anuncios; nunca sobrescribe cifras de nivel 1


class DocumentMetadata(BaseModel):
    """Front-matter obligatorio de cada documento (ver data/raw_verified_docs/PLANTILLA_DOCUMENTO.md)."""

    doc_id: str = Field(min_length=3, pattern=r"^[A-Za-z0-9._\-]+$")
    titulo: str = Field(min_length=3)
    entidad_emisora: str
    nivel_verificacion: NivelVerificacion
    tipo_documento: str
    url_oficial: HttpUrl
    estado_auditoria: EstadoAuditoria = "pendiente_ingesta"
    entidades_mencionadas: list[str] = Field(default_factory=list)
    regiones: list[str] = Field(default_factory=list)
    fecha_publicacion: date | None = None
    fecha_ingesta: date | None = None
    categoria_fuente: str | None = None
    observaciones: str | None = None

    @field_validator("entidades_mencionadas", "regiones", mode="before")
    @classmethod
    def _split_pipes(cls, v):
        # El catalogo CSV usa 'ANI|INVIAS'; el front-matter usa listas YAML.
        if isinstance(v, str):
            return [x.strip() for x in v.split("|") if x.strip()]
        return v or []


class SourceDocument(BaseModel):
    metadata: DocumentMetadata
    texto: str
    ruta_origen: str
    sha256: str


class Chunk(BaseModel):
    doc_id: str
    posicion: int = Field(ge=0)
    texto: str
    seccion: str = ""  # ruta de encabezados, ej. "Resumen > Proyectos mencionados"
    metadata: DocumentMetadata

    @property
    def chunk_id(self) -> str:
        h = hashlib.sha1(self.texto.encode("utf-8")).hexdigest()[:8]
        return f"{self.doc_id}::{self.posicion:04d}::{h}"

    def store_metadata(self) -> dict[str, str | int | float | bool]:
        """Metadatos planos (tipos escalares) aptos para ChromaDB y filtros."""
        m = self.metadata
        return {
            "doc_id": m.doc_id,
            "titulo": m.titulo,
            "entidad_emisora": m.entidad_emisora,
            "nivel_verificacion": int(m.nivel_verificacion),
            "tipo_documento": m.tipo_documento,
            "url_oficial": str(m.url_oficial),
            "estado_auditoria": m.estado_auditoria,
            "entidades_mencionadas": "|".join(m.entidades_mencionadas),
            "regiones": "|".join(m.regiones),
            "fecha_publicacion": m.fecha_publicacion.isoformat() if m.fecha_publicacion else "",
            "seccion": self.seccion,
            "posicion": self.posicion,
        }


class RetrievalQuery(BaseModel):
    pregunta: str = Field(min_length=2)
    k: int = Field(default=8, ge=1, le=50)
    nivel_maximo: NivelVerificacion = NivelVerificacion.PRENSA_CURADA  # 1 = solo oficiales
    solo_aprobados: bool = True
    entidad: str | None = None  # filtra por entidades_mencionadas
    region: str | None = None


class RetrievedChunk(BaseModel):
    chunk: Chunk
    score_vector: float | None = None
    score_lexico: float | None = None
    score_final: float
    rank: int = Field(ge=1)


class Cita(BaseModel):
    doc_id: str
    chunk_id: str
    nivel_verificacion: NivelVerificacion
    titulo: str
    url_oficial: str


class Answer(BaseModel):
    pregunta: str
    respuesta: str
    abstencion: bool = False
    motivo_abstencion: str | None = None
    citas: list[Cita] = Field(default_factory=list)
    alertas: list[str] = Field(default_factory=list)  # conflictos entre niveles, cifras sin respaldo N1...
    evidencias: list[RetrievedChunk] = Field(default_factory=list)
