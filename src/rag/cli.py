"""CLI del Flujo A: revisar -> aprobar -> indexar -> preguntar.

    python -m src.rag.cli revisar                       # estado de gobernanza del corpus
    python -m src.rag.cli aprobar CONPES-4100 --revisor "Juan"   # accion humana explicita
    python -m src.rag.cli indexar [--rebuild]           # solo documentos aprobados
    python -m src.rag.cli preguntar "..." [--nivel-max 1] [--entidad INVIAS] [--json]

La aprobacion es deliberadamente manual: los resumenes generados por IA o por un analista
entran como 'en_revision' y solo una persona los pasa a 'aprobado'.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path

from src.common.paths import DATA_DIR, duckdb_path
from src.rag.corpus import build_chunks, iter_document_paths, load_document, sync_catalog, validate_corpus
from src.rag.corpus.governance import Rechazo
from src.rag.corpus.loader import CorpusError
from src.rag.policy import load_policy
from src.rag.schemas import NivelVerificacion, RetrievalQuery, SourceDocument

CORPUS_DIR = DATA_DIR / "raw_verified_docs"
_ESTADO_RE = re.compile(r'^(estado_auditoria:\s*)["\']?[a-z_]+["\']?\s*$', re.MULTILINE)


def _cargar(root: Path) -> tuple[list[SourceDocument], list[Rechazo]]:
    docs, errores = [], []
    for path in iter_document_paths(root):
        try:
            docs.append(load_document(path))
        except CorpusError as exc:
            errores.append(Rechazo(str(path), None, (f"error_carga:{exc}",)))
    return docs, errores


def cmd_revisar(root: Path) -> int:
    docs, errores = _cargar(root)
    rep = validate_corpus(docs, load_policy(), errores)
    print(f"[INFO] {rep.resumen()}")
    for d in rep.indexables:
        print(f"  [aprobado]   N{int(d.metadata.nivel_verificacion)} {d.metadata.doc_id}: {d.metadata.titulo[:70]}")
    for d in rep.no_aprobados:
        print(f"  [{d.metadata.estado_auditoria}] N{int(d.metadata.nivel_verificacion)} {d.metadata.doc_id}: {d.metadata.titulo[:70]}")
    for r in rep.rechazados:
        print(f"  [RECHAZADO]  {r.doc_id or Path(r.ruta).name}: {'; '.join(r.motivos)}")
    return 0


def aprobar(root: Path, doc_id: str, revisor: str) -> Path:
    """Pasa un documento .md a 'aprobado' si no tiene otro problema de gobernanza."""
    docs, _ = _cargar(root)
    rep = validate_corpus(docs, load_policy())
    rechazado = next((r for r in rep.rechazados if r.doc_id == doc_id), None)
    if rechazado:
        raise ValueError(f"{doc_id} no se puede aprobar: {'; '.join(rechazado.motivos)}")
    doc = next((d for d in rep.no_aprobados + rep.indexables if d.metadata.doc_id == doc_id), None)
    if doc is None:
        raise ValueError(f"No existe un documento con doc_id={doc_id} en {root}")
    path = Path(doc.ruta_origen)
    if path.suffix.lower() != ".md":
        raise ValueError(f"{path.name}: edita estado_auditoria en su .meta.yaml")
    texto = path.read_text(encoding="utf-8")
    nuevo, n = _ESTADO_RE.subn(r'\1"aprobado"', texto, count=1)
    if n != 1:
        raise ValueError(f"{path.name}: no se encontro el campo estado_auditoria en el front-matter")
    nuevo = nuevo.rstrip() + f"\n\n> Aprobado para indexacion por {revisor} el {date.today().isoformat()}.\n"
    path.write_text(nuevo, encoding="utf-8")
    return path


def cmd_indexar(root: Path, rebuild: bool) -> int:
    from src.rag.index import build_index, get_embedder

    docs, errores = _cargar(root)
    rep = validate_corpus(docs, load_policy(), errores)
    sync_catalog(rep.indexables + rep.no_aprobados, duckdb_path())
    print(f"[INFO] {rep.resumen()}")
    if not rep.indexables:
        print("[WARN] No hay documentos aprobados. Revisa con 'revisar' y aprueba con 'aprobar'.")
        return 1
    chunks = build_chunks(rep.indexables)
    stats = build_index(chunks, get_embedder(), rebuild=rebuild)
    print(f"[OK] Indice construido: {stats}")
    return 0


def cmd_preguntar(pregunta: str, nivel_max: int, entidad: str | None, region: str | None, k: int, as_json: bool) -> int:
    from src.rag.answer import AnswerService, get_llm
    from src.rag.index import HybridRetriever

    service = AnswerService(HybridRetriever(), get_llm())
    ans = service.answer(
        RetrievalQuery(pregunta=pregunta, k=k, nivel_maximo=NivelVerificacion(nivel_max), entidad=entidad, region=region)
    )
    if as_json:
        print(ans.model_dump_json(indent=2, exclude={"evidencias"}))
        return 0
    print(ans.respuesta)
    if ans.abstencion and ans.motivo_abstencion:
        print(f"\nMotivo: {ans.motivo_abstencion}")
    if ans.citas:
        print("\nFuentes:")
        for c in ans.citas:
            print(f"  [{c.doc_id}] Nivel {int(c.nivel_verificacion)} - {c.titulo} - {c.url_oficial}")
    for a in ans.alertas:
        print(f"  ALERTA: {a}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Flujo A: RAG sobre fuentes verificadas")
    p.add_argument("--corpus", type=Path, default=CORPUS_DIR)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("revisar")
    ap = sub.add_parser("aprobar")
    ap.add_argument("doc_id")
    ap.add_argument("--revisor", required=True)
    ix = sub.add_parser("indexar")
    ix.add_argument("--rebuild", action="store_true")
    q = sub.add_parser("preguntar")
    q.add_argument("pregunta")
    q.add_argument("--nivel-max", type=int, choices=[1, 2, 3], default=3)
    q.add_argument("--entidad")
    q.add_argument("--region")
    q.add_argument("-k", type=int, default=8)
    q.add_argument("--json", action="store_true")
    a = p.parse_args(argv)

    if a.cmd == "revisar":
        return cmd_revisar(a.corpus)
    if a.cmd == "aprobar":
        try:
            print(f"[OK] Aprobado: {aprobar(a.corpus, a.doc_id, a.revisor)}")
            return 0
        except ValueError as exc:
            print(f"[ERROR] {exc}", file=sys.stderr)
            return 2
    if a.cmd == "indexar":
        return cmd_indexar(a.corpus, a.rebuild)
    return cmd_preguntar(a.pregunta, a.nivel_max, a.entidad, a.region, a.k, a.json)


if __name__ == "__main__":
    raise SystemExit(main())
