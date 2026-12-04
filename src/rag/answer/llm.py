"""Implementaciones del protocolo LLM (src/rag/interfaces.py).

- GeminiLLM: proveedor real; import perezoso de `google-genai` o `langchain_google_genai`.
- ExtractiveLLM: respaldo offline y determinista que solo copia oraciones de la evidencia.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass

from src.rag.answer.conflicts import terminos_significativos
from src.rag.answer.numbers import cop_amounts
from src.rag.answer.prompts import FIN_EVIDENCIA, INICIO_EVIDENCIA

DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"


class LLMNoDisponibleError(RuntimeError):
    """El proveedor LLM no puede usarse (falta SDK, API key o configuracion)."""


class GeminiLLM:
    """Cliente Gemini con temperatura baja y reintentos con backoff exponencial.

    Lee GEMINI_API_KEY y GEMINI_MODEL. Falla al construirse con un mensaje claro si falta la key
    o el SDK; importar este modulo nunca requiere el SDK.
    """

    def __init__(
        self,
        model: str | None = None,
        api_key: str | None = None,
        temperature: float = 0.1,
        max_retries: int = 3,
        backoff_s: float = 1.0,
    ) -> None:
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY", "").strip()
        if not self.api_key:
            raise LLMNoDisponibleError(
                "GeminiLLM requiere la variable de entorno GEMINI_API_KEY (no esta definida). "
                "Definala o use RAG_LLM=extractive para el modo offline."
            )
        self.model = model or os.environ.get("GEMINI_MODEL", "").strip() or DEFAULT_GEMINI_MODEL
        self.name = f"gemini:{self.model}"
        self.temperature = temperature
        self.max_retries = max(1, max_retries)
        self.backoff_s = backoff_s
        self._backend, self._client = self._crear_cliente()

    def _crear_cliente(self):
        try:
            from google import genai  # type: ignore[import-not-found]

            return "google-genai", genai.Client(api_key=self.api_key)
        except ImportError:
            pass
        try:
            from langchain_google_genai import ChatGoogleGenerativeAI  # type: ignore[import-not-found]

            cliente = ChatGoogleGenerativeAI(
                model=self.model, google_api_key=self.api_key, temperature=self.temperature, max_retries=1
            )
            return "langchain", cliente
        except ImportError:
            pass
        raise LLMNoDisponibleError(
            "GeminiLLM requiere el paquete 'google-genai' (pip install google-genai) o "
            "'langchain-google-genai'; ninguno esta instalado. Use RAG_LLM=extractive para el modo offline."
        )

    def _llamar(self, system: str, prompt: str) -> str:
        if self._backend == "google-genai":
            from google.genai import types  # type: ignore[import-not-found]

            resp = self._client.models.generate_content(
                model=self.model,
                contents=prompt,
                config=types.GenerateContentConfig(system_instruction=system, temperature=self.temperature),
            )
            return resp.text or ""
        resp = self._client.invoke([("system", system), ("human", prompt)])
        contenido = resp.content
        return contenido if isinstance(contenido, str) else str(contenido)

    def generate(self, system: str, prompt: str) -> str:
        ultimo: Exception | None = None
        for intento in range(self.max_retries):
            try:
                return self._llamar(system, prompt)
            except Exception as exc:  # errores transitorios del proveedor
                ultimo = exc
                if intento + 1 < self.max_retries:
                    time.sleep(self.backoff_s * 2**intento)
        raise RuntimeError(f"GeminiLLM fallo tras {self.max_retries} intentos: {ultimo}") from ultimo


# ---------------------------------------------------------------- extractivo


@dataclass(frozen=True)
class BloqueEvidencia:
    n: int
    doc_id: str
    nivel: int
    texto: str


_CABECERA_RE = re.compile(r"^\[(\d+)\] ([A-Za-z0-9._\-]+) \| Nivel (\d) \|.*$", re.MULTILINE)
_PREGUNTA_RE = re.compile(r"^PREGUNTA:\s*(.+)$", re.MULTILINE)
_ABSTENCION_RE = re.compile(r'abstente respondiendo exactamente: "([^"]+)"')
_ORACIONES_RE = re.compile(r"(?<=[.;!?])\s+(?=[A-ZÁÉÍÓÚÑ¿¡\"(\d])|\n+")


def parse_prompt(prompt: str) -> tuple[str, list[BloqueEvidencia]]:
    """Recupera la pregunta y los bloques de evidencia de un prompt de build_user_prompt."""
    m = _PREGUNTA_RE.search(prompt)
    pregunta = m.group(1).strip() if m else ""
    ini = prompt.find(INICIO_EVIDENCIA)
    fin = prompt.rfind(FIN_EVIDENCIA)
    cuerpo = prompt[ini + len(INICIO_EVIDENCIA): fin if fin > ini else None] if ini >= 0 else ""
    cabeceras = list(_CABECERA_RE.finditer(cuerpo))
    bloques = []
    for i, c in enumerate(cabeceras):
        fin_bloque = cabeceras[i + 1].start() if i + 1 < len(cabeceras) else len(cuerpo)
        bloques.append(BloqueEvidencia(int(c.group(1)), c.group(2), int(c.group(3)), cuerpo[c.end():fin_bloque].strip()))
    return pregunta, bloques


# Salto de linea "blando" del markdown (parrafo envuelto): se une con espacio. Se conservan
# lineas en blanco, filas de tabla, vinetas, encabezados y listas numeradas.
_SALTO_BLANDO_RE = re.compile(r"(?<!\n)\n(?![\s|#*\-]|\d+\.\s)")


def dividir_oraciones(texto: str) -> list[str]:
    texto = _SALTO_BLANDO_RE.sub(" ", texto)
    return [o.strip() for o in _ORACIONES_RE.split(texto) if o and o.strip()]


class ExtractiveLLM:
    """Respaldo offline y determinista: NO genera texto nuevo.

    Elige las oraciones de la evidencia con mayor solapamiento lexico con la pregunta; a igual
    puntaje prefiere nivel 1, luego 2, luego 3. Cada oracion se cita con [doc_id]. Las
    oraciones de nivel 3 con montos se rotulan como declaracion/anuncio de prensa.
    """

    name = "extractive"

    def __init__(self, max_oraciones: int = 3, abstencion: str | None = None) -> None:
        self.max_oraciones = max_oraciones
        self.abstencion = abstencion

    def generate(self, system: str, prompt: str) -> str:
        pregunta, bloques = parse_prompt(prompt)
        q = terminos_significativos(pregunta)
        candidatas: list[tuple[int, int, int, int, str, BloqueEvidencia]] = []
        for b in bloques:
            for pos, oracion in enumerate(dividir_oraciones(b.texto)):
                puntaje = len(q & terminos_significativos(oracion))
                if puntaje > 0:
                    candidatas.append((-puntaje, b.nivel, b.n, pos, oracion, b))
        candidatas.sort(key=lambda c: c[:4])
        elegidas: list[tuple[str, BloqueEvidencia]] = []
        vistas: set[str] = set()
        for *_, oracion, b in candidatas:
            if oracion in vistas:
                continue
            vistas.add(oracion)
            elegidas.append((oracion, b))
            if len(elegidas) >= self.max_oraciones:
                break
        if not elegidas:
            m = _ABSTENCION_RE.search(system)
            texto = self.abstencion or (m.group(1) if m else "Sin respaldo verificado.")
            return f"{texto} La evidencia recuperada no contiene informacion que responda la pregunta."
        # Presentacion: nivel 1 primero, conservando el orden de relevancia dentro de cada nivel.
        elegidas.sort(key=lambda e: e[1].nivel)
        lineas = ["Segun la evidencia verificada:"]
        for oracion, b in elegidas:
            prefijo = "Declaracion/anuncio de prensa (no es dato oficial): " if b.nivel == 3 and cop_amounts(oracion) else ""
            lineas.append(f"- {prefijo}{oracion} [{b.doc_id}]")
        return "\n".join(lineas)


def get_llm(name: str | None = None):
    """Fabrica de LLM: 'extractive' (por defecto) o 'gemini'. Lee RAG_LLM si name es None."""
    nombre = (name or os.environ.get("RAG_LLM", "") or "extractive").strip().lower()
    if nombre in {"extractive", "extractivo", "offline"}:
        return ExtractiveLLM()
    if nombre in {"gemini", "google"}:
        return GeminiLLM()
    raise ValueError(f"RAG_LLM desconocido: '{nombre}'. Opciones: extractive, gemini.")
