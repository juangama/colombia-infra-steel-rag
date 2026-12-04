"""Rutas absolutas del proyecto: el codigo funciona sin importar el directorio de trabajo."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")

CONFIG_DIR = PROJECT_ROOT / "config"
DATA_DIR = PROJECT_ROOT / "data"
PROCESSED_DIR = DATA_DIR / "processed"
SAMPLES_DIR = DATA_DIR / "secop_samples"
INBOX_DIR = DATA_DIR / "secop_inbox"


def resolve(path_like: str | os.PathLike[str]) -> Path:
    """Ruta absoluta; las relativas se interpretan desde la raiz del proyecto."""
    p = Path(path_like)
    return p if p.is_absolute() else PROJECT_ROOT / p


def duckdb_path() -> Path:
    return resolve(os.getenv("DUCKDB_PATH", "data/processed/infraestructura_colombia.duckdb"))
