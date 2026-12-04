"""Politica de fuentes COMPARTIDA (config/fuentes_permitidas.yaml)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import yaml

from src.common.paths import CONFIG_DIR

FUENTES_PATH = CONFIG_DIR / "fuentes_permitidas.yaml"


@dataclass(frozen=True)
class FuentesPolicy:
    dominios_por_nivel: dict[int, tuple[str, ...]]
    solo_estado_aprobado: bool
    nivel_3_sobrescribe_nivel_1: bool
    politica_abstencion: str

    def nivel_de_url(self, url: str) -> int | None:
        """Nivel cuyo dominio coincide con el host (o un subdominio). None si no esta permitido."""
        host = (urlparse(str(url)).hostname or "").lower().removeprefix("www.")
        for nivel in sorted(self.dominios_por_nivel):
            for dom in self.dominios_por_nivel[nivel]:
                d = dom.lower().removeprefix("www.")
                if host == d or host.endswith("." + d):
                    return nivel
        return None

    def url_permitida_para_nivel(self, url: str, nivel: int) -> bool:
        """Una URL de nivel 3 (prensa) no puede declararse nivel 1."""
        real = self.nivel_de_url(url)
        return real is not None and real == int(nivel)


def load_policy(path: Path = FUENTES_PATH) -> FuentesPolicy:
    with path.open("r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    pa = cfg["politica_auditoria"]
    return FuentesPolicy(
        dominios_por_nivel={int(k): tuple(v["dominios_permitidos"]) for k, v in cfg["niveles_verificacion"].items()},
        solo_estado_aprobado=bool(pa["solo_estado_aprobado"]),
        nivel_3_sobrescribe_nivel_1=bool(pa["nivel_3_sobrescribe_nivel_1"]),
        politica_abstencion=str(pa["politica_abstencion"]),
    )
