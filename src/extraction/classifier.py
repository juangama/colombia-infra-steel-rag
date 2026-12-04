"""Clasificador de items de presupuesto por material, guiado por config/materiales_config.yaml."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from src.extraction.text_utils import normalize_header, normalize_text

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MATERIALES_CONFIG_PATH = PROJECT_ROOT / "config" / "materiales_config.yaml"


def load_materiales_config(path: Path = MATERIALES_CONFIG_PATH) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _keyword_pattern(keyword: str) -> re.Pattern[str]:
    # Limites de palabra alfanumericos: 'a36' no debe coincidir dentro de 'ka365'.
    return re.compile(rf"(?<![a-z0-9]){re.escape(normalize_text(keyword))}(?![a-z0-9])")


@dataclass(frozen=True)
class Clasificacion:
    material: str
    subcategoria: str
    palabra_clave: str


class MaterialClassifier:
    """Asigna material/subcategoria a una descripcion. Solo usa materiales con `activo: true`."""

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        cfg = config or load_materiales_config()
        self.factores: dict[str, float] = {
            normalize_header(k): float(v) for k, v in cfg["factores_conversion_a_toneladas"].items()
        }
        self.rangos_precio: dict[str, tuple[float, float]] = {}
        self._reglas: list[tuple[str, str, str, re.Pattern[str]]] = []
        self._exclusiones: dict[str, list[re.Pattern[str]]] = {}

        for material, mcfg in cfg["materiales_objetivo"].items():
            if not mcfg.get("activo", False):
                continue
            self._exclusiones[material] = [_keyword_pattern(e) for e in mcfg.get("exclusiones", [])]
            if rango := mcfg.get("rango_precio_plausible_cop_por_kg"):
                self.rangos_precio[material] = (float(rango[0]), float(rango[1]))
            for sub in mcfg.get("subcategorias", []):
                for kw in sub.get("palabras_clave", []):
                    self._reglas.append((material, sub["codigo"], kw, _keyword_pattern(kw)))
        # Palabras clave mas largas primero: 'acero de refuerzo' gana sobre 'acero'.
        self._reglas.sort(key=lambda r: len(r[2]), reverse=True)

    def classify(self, descripcion: Any) -> Clasificacion | None:
        text = normalize_text(descripcion)
        if not text:
            return None
        for material, subcategoria, kw, pattern in self._reglas:
            if pattern.search(text):
                if any(ex.search(text) for ex in self._exclusiones.get(material, [])):
                    return None
                return Clasificacion(material, subcategoria, kw)
        return None

    def to_tonnes(self, cantidad: float | None, unidad: Any) -> float | None:
        """Convierte a toneladas. None si la unidad no es de masa o falta la cantidad."""
        if cantidad is None:
            return None
        factor = self.factores.get(normalize_header(unidad))
        return None if factor is None else cantidad * factor
