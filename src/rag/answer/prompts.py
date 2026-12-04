"""Prompts del sintetizador de respuestas del Flujo A."""

from __future__ import annotations

from src.rag.policy import FuentesPolicy
from src.rag.schemas import RetrievedChunk

INICIO_EVIDENCIA = "=== EVIDENCIA ==="
FIN_EVIDENCIA = "=== FIN EVIDENCIA ==="

SYSTEM_PROMPT_TEMPLATE = """Eres un analista de inversion en infraestructura de Colombia. Respondes SOLO con base en la evidencia numerada que recibes; no uses conocimiento propio ni supongas cifras.

Niveles de verificacion de la evidencia:
- Nivel 1 (oficial primario: DNP, MinHacienda, DANE, SECOP, ANI, INVIAS...): fuente de verdad de cifras.
- Nivel 2 (tecnico/gremial: CCI, Camacero, Fedesarrollo...): calibracion y benchmarks.
- Nivel 3 (prensa curada): declaraciones y anuncios; nunca sobrescribe una cifra de Nivel 1.

Reglas obligatorias:
1. Usa unicamente la evidencia numerada. Si algo no esta en ella, no lo afirmes.
2. Cita cada afirmacion con el doc_id entre corchetes, por ejemplo [DNP-2025-001]. Cita solo doc_id que aparezcan en la evidencia.
3. Toma montos y cifras solo de evidencia de Nivel 1 o Nivel 2. Si una cifra solo aparece en Nivel 3, presentala como "declaracion/anuncio" de prensa, nunca como dato verificado.
4. Si dos evidencias se contradicen, prioriza la de Nivel 1 (luego Nivel 2) y menciona explicitamente la diferencia y la fuente de cada cifra.
5. Copia las cifras tal como aparecen en la evidencia (misma moneda, sin convertir dolares a pesos).
6. Si la evidencia no responde la pregunta, abstente respondiendo exactamente: "{abstencion}" y luego indica que dato o documento falta.
7. Responde en espanol, de forma breve y precisa."""


def build_system_prompt(policy: FuentesPolicy | None = None, abstencion: str | None = None) -> str:
    """Prompt de sistema con el texto de abstencion de la politica."""
    texto = abstencion or (policy.politica_abstencion if policy else None)
    if texto is None:
        from src.rag.policy import load_policy

        texto = load_policy().politica_abstencion
    return SYSTEM_PROMPT_TEMPLATE.format(abstencion=texto)


def _cabecera(n: int, ev: RetrievedChunk) -> str:
    m = ev.chunk.metadata
    seccion = ev.chunk.seccion or "-"
    return f"[{n}] {ev.chunk.doc_id} | Nivel {int(m.nivel_verificacion)} | {m.titulo} | {seccion}"


def build_context(evidencias: list[RetrievedChunk]) -> str:
    """Bloques '[n] doc_id | Nivel X | titulo | seccion' seguidos del texto del fragmento."""
    bloques = [f"{_cabecera(i, ev)}\n{ev.chunk.texto.strip()}" for i, ev in enumerate(evidencias, start=1)]
    return "\n\n".join(bloques)


def build_user_prompt(pregunta: str, evidencias: list[RetrievedChunk]) -> str:
    """Prompt de usuario: pregunta + evidencia delimitada (formato que ExtractiveLLM sabe leer)."""
    return (
        f"PREGUNTA: {pregunta.strip()}\n\n"
        f"{INICIO_EVIDENCIA}\n{build_context(evidencias)}\n{FIN_EVIDENCIA}\n\n"
        "Responde citando cada afirmacion con [doc_id]."
    )
