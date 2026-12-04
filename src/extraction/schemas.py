"""Modelos Pydantic del extractor de presupuestos."""

from __future__ import annotations

import hashlib
from typing import Literal

from pydantic import BaseModel, Field, computed_field


class ItemMaterial(BaseModel):
    """Un item de presupuesto clasificado como material objetivo (ej. acero)."""

    id_contrato: str
    archivo_origen: str
    hash_archivo: str
    hoja: str
    fila: int = Field(ge=1)
    material_objetivo: str
    subcategoria_material: str
    palabra_clave_detectada: str
    codigo_item: str | None = None
    descripcion_item_original: str
    cantidad_original: float | None
    unidad_original: str | None
    toneladas_normalizadas: float | None = Field(
        default=None, description="None si la unidad no es de masa (m2, ml, un...) o no hay cantidad."
    )
    valor_unitario_cop: float | None = None
    valor_total_cop: float | None = None
    precio_implicito_cop_por_kg: float | None = None
    metodo_extraccion: Literal["excel_openpyxl", "excel_xlrd", "pdf_docling"]
    confianza_extraccion: float = Field(ge=0.0, le=1.0)
    alertas: list[str] = Field(default_factory=list)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def ubicacion_en_archivo(self) -> str:
        return f"{self.hoja}!fila{self.fila}"

    @computed_field  # type: ignore[prop-decorator]
    @property
    def id_item(self) -> str:
        """Id determinista: reprocesar el mismo archivo no duplica filas."""
        key = f"{self.id_contrato}|{self.hash_archivo}|{self.hoja}|{self.fila}|{self.subcategoria_material}"
        return hashlib.sha1(key.encode("utf-8")).hexdigest()[:20]


class HojaProcesada(BaseModel):
    hoja: str
    estado: Literal["procesada", "omitida_apu", "sin_encabezado", "vacia"]
    fila_encabezado: int | None = None
    columnas_detectadas: dict[str, int] = Field(default_factory=dict)
    filas_leidas: int = 0
    items_material: int = 0


class ResultadoArchivo(BaseModel):
    id_contrato: str
    archivo_origen: str
    hash_archivo: str
    hojas: list[HojaProcesada] = Field(default_factory=list)
    items: list[ItemMaterial] = Field(default_factory=list)
    error: str | None = None

    @property
    def toneladas_totales(self) -> float:
        return sum(i.toneladas_normalizadas or 0.0 for i in self.items)
