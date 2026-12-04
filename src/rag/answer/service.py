"""Servicio de respuesta del Flujo A: recupera, sintetiza y aplica la politica de fuentes."""

from __future__ import annotations

import re

from src.rag.answer.conflicts import detect_conflicts
from src.rag.answer.llm import ExtractiveLLM
from src.rag.answer.numbers import Cifra, cop_amounts, formatear_cop, valores_coinciden
from src.rag.answer.prompts import build_system_prompt, build_user_prompt
from src.rag.interfaces import LLM, Retriever
from src.rag.policy import FuentesPolicy, load_policy
from src.rag.schemas import Answer, Cita, NivelVerificacion, RetrievalQuery, RetrievedChunk

_CITA_RE = re.compile(r"\[([A-Za-z0-9._\-]+)\]")


def _dedup(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))


class AnswerService:
    """Orquesta retriever + LLM y valida la salida contra la evidencia.

    - Sin evidencia (o toda bajo `min_score`): abstencion con el texto de la politica.
    - Citas a doc_id ausentes de la evidencia: se eliminan y generan alerta.
    - Sin ninguna cita valida: abstencion.
    - Montos COP de la respuesta sin respaldo en nivel 1/2: alerta.
    - Conflictos entre niveles: alerta (prevalece nivel 1).
    - Falla del LLM: se usa ExtractiveLLM y se alerta.
    """

    def __init__(
        self,
        retriever: Retriever,
        llm: LLM,
        policy: FuentesPolicy | None = None,
        min_score: float | None = None,
        umbral_conflicto: float = 0.10,
        tolerancia_cifras: float = 0.01,
    ) -> None:
        self.retriever = retriever
        self.llm = llm
        self.policy = policy or load_policy()
        self.min_score = min_score
        self.umbral_conflicto = umbral_conflicto
        self.tolerancia_cifras = tolerancia_cifras
        self.fallback = ExtractiveLLM(abstencion=self.policy.politica_abstencion)

    # ------------------------------------------------------------------ helpers

    def _abstener(self, query: RetrievalQuery, motivo: str, alertas: list[str],
                  evidencias: list[RetrievedChunk]) -> Answer:
        return Answer(
            pregunta=query.pregunta,
            respuesta=self.policy.politica_abstencion,
            abstencion=True,
            motivo_abstencion=motivo,
            alertas=_dedup(alertas),
            evidencias=evidencias,
        )

    @staticmethod
    def _faltante(query: RetrievalQuery) -> str:
        partes = [f"documentos aprobados de nivel <= {int(query.nivel_maximo)}"]
        if query.entidad:
            partes.append(f"que mencionen la entidad '{query.entidad}'")
        if query.region:
            partes.append(f"de la region '{query.region}'")
        return " ".join(partes) + f" que respondan: '{query.pregunta}'"

    def _filtrar(self, query: RetrievalQuery, evidencias: list[RetrievedChunk], alertas: list[str]) -> list[RetrievedChunk]:
        """Defensa en profundidad: la politica se aplica aunque el retriever no filtre."""
        out = []
        descartadas_estado = descartadas_nivel = 0
        for ev in evidencias:
            m = ev.chunk.metadata
            if (self.policy.solo_estado_aprobado or query.solo_aprobados) and m.estado_auditoria != "aprobado":
                descartadas_estado += 1
                continue
            if int(m.nivel_verificacion) > int(query.nivel_maximo):
                descartadas_nivel += 1
                continue
            out.append(ev)
        if descartadas_estado:
            alertas.append(f"evidencia_descartada: {descartadas_estado} fragmento(s) sin estado 'aprobado'.")
        if descartadas_nivel:
            alertas.append(
                f"evidencia_descartada: {descartadas_nivel} fragmento(s) por encima del nivel maximo {int(query.nivel_maximo)}."
            )
        return out

    def _generar(self, system: str, prompt: str, alertas: list[str]) -> str:
        try:
            texto = self.llm.generate(system, prompt)
            if not isinstance(texto, str) or not texto.strip():
                raise ValueError("respuesta vacia")
            return texto
        except Exception as exc:
            nombre = getattr(self.llm, "name", type(self.llm).__name__)
            alertas.append(
                f"llm_fallback: el LLM '{nombre}' fallo ({type(exc).__name__}: {exc}); "
                "se uso el respaldo extractivo offline."
            )
            return self.fallback.generate(system, prompt)

    def _validar_citas(self, texto: str, evidencias: list[RetrievedChunk], alertas: list[str]) -> tuple[str, list[str]]:
        """Elimina citas inventadas; acepta [n] numerico como referencia al bloque n."""
        validos = {ev.chunk.doc_id for ev in evidencias}
        citados: list[str] = []

        def _reemplazo(m: re.Match) -> str:
            token = m.group(1)
            if token in validos:
                citados.append(token)
                return m.group(0)
            if token.isdigit() and 1 <= int(token) <= len(evidencias):
                doc_id = evidencias[int(token) - 1].chunk.doc_id
                citados.append(doc_id)
                return f"[{doc_id}]"
            alertas.append(f"cita_invalida: [{token}] no corresponde a ninguna evidencia recuperada; se elimino.")
            return ""

        limpio = _CITA_RE.sub(_reemplazo, texto)
        limpio = re.sub(r"[ \t]+([.,;:])", r"\1", re.sub(r"[ \t]{2,}", " ", limpio)).strip()
        return limpio, _dedup(citados)

    def _validar_cifras(self, texto: str, evidencias: list[RetrievedChunk], alertas: list[str]) -> None:
        por_nivel: list[tuple[int, str, Cifra]] = [
            (int(ev.chunk.metadata.nivel_verificacion), ev.chunk.doc_id, c)
            for ev in evidencias
            for c in cop_amounts(ev.chunk.texto)
        ]
        for cifra in cop_amounts(texto):
            coincidencias = [(n, d) for n, d, c in por_nivel if valores_coinciden(cifra, c, self.tolerancia_cifras)]
            if any(n <= int(NivelVerificacion.TECNICO_GREMIAL) for n, _ in coincidencias):
                continue
            if coincidencias:
                docs = ", ".join(_dedup([d for _, d in coincidencias]))
                alertas.append(
                    f"cifra_solo_prensa: '{cifra.texto}' ({formatear_cop(cifra.valor)}) solo aparece en prensa "
                    f"(nivel 3: {docs}); debe tratarse como declaracion/anuncio, no como dato oficial."
                )
            else:
                alertas.append(
                    f"cifra_sin_respaldo_oficial: '{cifra.texto}' ({formatear_cop(cifra.valor)}) no aparece en "
                    "ninguna evidencia de nivel 1 o 2."
                )

    @staticmethod
    def _citas(doc_ids: list[str], evidencias: list[RetrievedChunk]) -> list[Cita]:
        mejor: dict[str, RetrievedChunk] = {}
        for ev in sorted(evidencias, key=lambda e: e.rank):
            mejor.setdefault(ev.chunk.doc_id, ev)
        out = []
        for d in doc_ids:
            ev = mejor[d]
            m = ev.chunk.metadata
            out.append(Cita(doc_id=d, chunk_id=ev.chunk.chunk_id, nivel_verificacion=m.nivel_verificacion,
                            titulo=m.titulo, url_oficial=str(m.url_oficial)))
        return out

    # ------------------------------------------------------------------ API

    def answer(self, query: RetrievalQuery) -> Answer:
        alertas: list[str] = []
        recuperadas = list(self.retriever.retrieve(query) or [])
        evidencias = self._filtrar(query, recuperadas, alertas)

        if not evidencias:
            return self._abstener(
                query, f"No se recupero evidencia verificada. Falta: {self._faltante(query)}.", alertas, []
            )
        if self.min_score is not None:
            sobre_umbral = [ev for ev in evidencias if ev.score_final >= self.min_score]
            if not sobre_umbral:
                maximo = max(ev.score_final for ev in evidencias)
                return self._abstener(
                    query,
                    f"Ninguna de las {len(evidencias)} evidencias supera el score minimo {self.min_score} "
                    f"(maximo {maximo:.3f}). Falta: {self._faltante(query)}.",
                    alertas,
                    evidencias,
                )
            evidencias = sobre_umbral

        evidencias = sorted(evidencias, key=lambda e: e.rank)
        system = build_system_prompt(self.policy)
        prompt = build_user_prompt(query.pregunta, evidencias)
        bruto = self._generar(system, prompt, alertas)

        texto, citados = self._validar_citas(bruto, evidencias, alertas)
        if not citados:
            return self._abstener(
                query,
                "La respuesta generada no contiene ninguna cita valida a la evidencia recuperada; "
                f"no hay respaldo verificado. Falta: {self._faltante(query)}.",
                alertas,
                evidencias,
            )

        self._validar_cifras(texto, evidencias, alertas)
        alertas.extend(detect_conflicts(evidencias, umbral=self.umbral_conflicto))

        return Answer(
            pregunta=query.pregunta,
            respuesta=texto,
            abstencion=False,
            citas=self._citas(citados, evidencias),
            alertas=_dedup(alertas),
            evidencias=evidencias,
        )
