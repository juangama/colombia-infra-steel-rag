"""Sintesis de respuestas con citas y aplicacion de la politica de fuentes (Flujo A).

Importar este paquete no requiere SDKs de LLM: GeminiLLM los importa de forma perezosa.
"""

from src.rag.answer.conflicts import detect_conflicts
from src.rag.answer.llm import ExtractiveLLM, GeminiLLM, LLMNoDisponibleError, get_llm
from src.rag.answer.numbers import (
    Cifra,
    cop_amounts,
    extract_amounts,
    extract_figures,
    extract_percentages,
    extract_years,
    valores_coinciden,
)
from src.rag.answer.prompts import build_context, build_system_prompt, build_user_prompt
from src.rag.answer.service import AnswerService

__all__ = [
    "AnswerService",
    "Cifra",
    "ExtractiveLLM",
    "GeminiLLM",
    "LLMNoDisponibleError",
    "build_context",
    "build_system_prompt",
    "build_user_prompt",
    "cop_amounts",
    "detect_conflicts",
    "extract_amounts",
    "extract_figures",
    "extract_percentages",
    "extract_years",
    "get_llm",
    "valores_coinciden",
]
