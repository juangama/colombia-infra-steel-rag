"""Orquestador de adquisicion de presupuestos de SECOP II.

    python -m src.acquisition.run indexar   [--entidad IDU] [--limite 20]
    python -m src.acquisition.run descargar [--entidad IDU] [--limite 20] [--sin-apu]
    python -m src.acquisition.run pendientes        # lista HTML/CSV para descarga manual
    python -m src.acquisition.run importar          # asigna lo que dejes en data/secop_inbox/
    python -m src.acquisition.run estado            # cobertura por entidad

Destino de los archivos:
- Proceso con un solo contrato de obra -> data/secop_samples/<id_contrato>/ (lo lee el extractor).
- Proceso con varios contratos (lotes)  -> data/secop_samples/_multilote/<proceso>/ (asignacion
  por lote pendiente; el extractor no lo lee para no sumar todos los lotes a un contrato).
"""

from __future__ import annotations

import argparse
import html
from pathlib import Path

import duckdb
import pandas as pd

from src.acquisition.document_index import fetch_index, load_index, save_index
from src.acquisition.downloader import Downloader, ResultadoDescarga, extract_relevant_from_zip
from src.acquisition.inbox import import_inbox
from src.acquisition.selector import Documento, select_for_process
from src.common.paths import INBOX_DIR, PROCESSED_DIR, SAMPLES_DIR, duckdb_path
from src.common.socrata import SocrataClient
from src.db.init_duckdb import init_database
from src.ingestion.secop_api_client import classify_rol_en_obra, load_config

CSV_FALLBACKS = [PROCESSED_DIR / "secop_contratos.csv", PROCESSED_DIR / "secop_contratos_dia1.csv"]


def load_obra_contracts(db_path: Path, entidad: str | None = None) -> pd.DataFrame:
    """Contratos de obra desde DuckDB; si la tabla esta vacia, desde el ultimo CSV de ingesta."""
    with duckdb.connect(str(db_path)) as con:
        df = con.execute("SELECT * FROM secop_contratos_raw").df()
    if df.empty:
        for csv in CSV_FALLBACKS:
            if csv.exists():
                df = pd.read_csv(csv, dtype=str)
                break
    if df.empty:
        return df
    if "rol_en_obra" not in df.columns or df["rol_en_obra"].isna().all():
        df["rol_en_obra"] = [classify_rol_en_obra(t or "", o or "") for t, o in zip(df.tipo_contrato, df.objeto_contrato)]
    df = df[df.rol_en_obra == "obra"]
    if entidad:
        df = df[df.entidad_codigo.str.upper() == entidad.upper()]
    df["valor_contrato_cop"] = pd.to_numeric(df["valor_contrato_cop"], errors="coerce")
    return df.sort_values("valor_contrato_cop", ascending=False)


def destination_for(proceso: str, contratos: pd.DataFrame) -> Path:
    ids = sorted(set(contratos.loc[contratos.referencia_proceso == proceso, "id_contrato"]))
    if len(ids) == 1:
        return SAMPLES_DIR / ids[0]
    return SAMPLES_DIR / "_multilote" / proceso


def _procesos(contratos: pd.DataFrame, limite: int | None) -> list[str]:
    procs = list(dict.fromkeys(contratos.referencia_proceso.dropna()))  # en orden de valor
    return procs[:limite] if limite else procs


def cmd_indexar(db: Path, entidad: str | None, limite: int | None) -> None:
    cfg = load_config()["socrata"]
    contratos = load_obra_contracts(db, entidad)
    procs = _procesos(contratos, limite)
    client = SocrataClient(timeout=int(cfg["timeout_segundos"]), retries=int(cfg.get("reintentos", 5)))
    docs = fetch_index(client, cfg["datasets_archivos"].values(), procs)
    n = save_index(docs, db)
    con_presupuesto = {d.proceso for d in docs if d.categoria in ("presupuesto", "propuesta_economica")}
    print(f"[OK] {n} archivos indexados de {len({d.proceso for d in docs})}/{len(procs)} procesos de obra.")
    print(f"[OK] Procesos con presupuesto identificado: {len(con_presupuesto)}/{len(procs)}")


def _ya_descargados(db: Path) -> set[str]:
    with duckdb.connect(str(db)) as con:
        rows = con.execute("SELECT id_documento FROM secop_descargas WHERE estado IN ('ok', 'importado_manual')").fetchall()
    return {r[0] for r in rows}


def seleccion(db: Path, contratos: pd.DataFrame, limite: int | None, incluir_apu: bool) -> list[Documento]:
    procs = _procesos(contratos, limite)
    docs = load_index(db, procs)
    por_proceso: dict[str, list[Documento]] = {}
    for d in docs:
        por_proceso.setdefault(d.proceso, []).append(d)
    hechos = _ya_descargados(db)
    elegidos = []
    for p in procs:
        elegidos += [d for d in select_for_process(por_proceso.get(p, []), incluir_apu) if d.id_documento not in hechos]
    return elegidos


def save_download_results(db: Path, results: list[ResultadoDescarga]) -> None:
    if not results:
        return
    df = pd.DataFrame([r.__dict__ for r in results])
    cols = list(df.columns)
    with duckdb.connect(str(db)) as con:
        con.register("df_dl", df)
        con.execute(f"INSERT OR REPLACE INTO secop_descargas ({', '.join(cols)}) SELECT {', '.join(cols)} FROM df_dl")


def cmd_descargar(db: Path, entidad: str | None, limite: int | None, incluir_apu: bool) -> None:
    contratos = load_obra_contracts(db, entidad)
    elegidos = seleccion(db, contratos, limite, incluir_apu)
    if not elegidos:
        print("[INFO] Nada por descargar (o falta correr 'indexar').")
        return
    dl = Downloader()
    results = []
    for d in elegidos:
        dest = destination_for(d.proceso, contratos)
        r = dl.download(d, dest)
        results.append(r)
        print(f"  [{r.estado}] {d.proceso} {d.nombre_archivo[:70]}")
        if r.estado == "ok" and d.extension == "zip":
            for x in extract_relevant_from_zip(Path(r.ruta_local), dest):
                print(f"     extraido del zip: {x.name}")
    save_download_results(db, results)
    ok = sum(r.estado == "ok" for r in results)
    print(f"[OK] Descargados {ok}/{len(results)}.")
    if dl.frenado or ok < len(results):
        print("[WARN] El servidor de SECOP bloqueo descargas automaticas desde este equipo/red.")
        cmd_pendientes(db, entidad, limite, incluir_apu)


def cmd_pendientes(db: Path, entidad: str | None, limite: int | None, incluir_apu: bool) -> None:
    contratos = load_obra_contracts(db, entidad)
    elegidos = seleccion(db, contratos, limite, incluir_apu)
    info = contratos.drop_duplicates("referencia_proceso").set_index("referencia_proceso")
    rows = []
    for d in elegidos:
        c = info.loc[d.proceso] if d.proceso in info.index else None
        rows.append({
            "entidad": None if c is None else c.entidad_codigo,
            "proceso": d.proceso,
            "valor_contrato_cop": None if c is None else c.valor_contrato_cop,
            "objeto": None if c is None else str(c.objeto_contrato)[:160],
            "categoria": d.categoria, "lote": d.lote, "archivo": d.nombre_archivo,
            "tamano_kb": round(d.tamano_bytes / 1024), "url": d.url_descarga,
        })
    df = pd.DataFrame(rows)
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    csv = PROCESSED_DIR / "descargas_pendientes.csv"
    df.to_csv(csv, index=False, encoding="utf-8-sig")
    page = PROCESSED_DIR / "descargas_pendientes.html"
    page.write_text(_render_html(df), encoding="utf-8")
    print(f"[OK] {len(df)} archivos pendientes -> {page} (abrir en el navegador) y {csv}")
    print(f"     Descargalos a {INBOX_DIR} y ejecuta: python -m src.acquisition.run importar")


def _render_html(df: pd.DataFrame) -> str:
    body = []
    for proceso, g in df.groupby("proceso", sort=False):
        first = g.iloc[0]
        valor = f"{float(first.valor_contrato_cop) / 1e9:,.1f} mil M COP" if pd.notna(first.valor_contrato_cop) else ""
        body.append(f"<h3>{html.escape(str(first.entidad))} · {html.escape(proceso)} · {valor}</h3>")
        body.append(f"<p>{html.escape(str(first.objeto))}</p><ul>")
        for r in g.itertuples():
            lote = f" (lote {r.lote})" if isinstance(r.lote, str) else ""
            body.append(
                f'<li><b>{html.escape(r.categoria)}</b>{lote}: '
                f'<a href="{html.escape(r.url)}">{html.escape(r.archivo)}</a> · {r.tamano_kb} KB</li>'
            )
        body.append("</ul>")
    return (
        "<!DOCTYPE html><html lang='es'><head><meta charset='utf-8'><title>Descargas pendientes SECOP II</title>"
        "<style>body{font-family:system-ui,sans-serif;max-width:960px;margin:2rem auto;padding:0 1rem;line-height:1.4}"
        "h3{margin-bottom:.2rem}p{color:#555;margin-top:0;font-size:.9rem}</style></head><body>"
        "<h1>Presupuestos por descargar desde SECOP II</h1>"
        f"<p>Haz clic en cada enlace, guarda el archivo en <code>{html.escape(str(INBOX_DIR))}</code> "
        "y luego ejecuta <code>python -m src.acquisition.run importar</code>. "
        "No hace falta renombrar: el archivo se reconoce por nombre y tamaño.</p>"
        + "".join(body) + "</body></html>"
    )


def cmd_importar(db: Path) -> None:
    contratos = load_obra_contracts(db)
    candidatos = load_index(db)
    res = import_inbox(INBOX_DIR, candidatos, lambda p: destination_for(p, contratos))
    ok = [r for r in res if r.estado == "importado"]
    save_download_results(db, [
        ResultadoDescarga(r.documento.id_documento, r.documento.proceso, "importado_manual", None,
                          str(r.destino), r.sha256, r.destino.stat().st_size)
        for r in ok
    ])
    for r in res:
        print(f"  [{r.estado}] {r.archivo.name}" + (f" -> {r.destino}" if r.destino else ""))
    print(f"[OK] Importados {len(ok)}/{len(res)}. Siguiente paso: python -m src.extraction.pipeline")


def cmd_estado(db: Path) -> None:
    contratos = load_obra_contracts(db)
    with duckdb.connect(str(db)) as con:
        idx = con.execute(
            "SELECT proceso, max(categoria_documento IN ('presupuesto','propuesta_economica')) AS tiene "
            "FROM secop_documentos_indice GROUP BY proceso"
        ).df()
        dl = con.execute("SELECT DISTINCT proceso FROM secop_descargas WHERE estado IN ('ok','importado_manual')").df()
    resumen = (
        contratos.drop_duplicates("referencia_proceso")
        .assign(
            indexado=lambda d: d.referencia_proceso.isin(idx.proceso),
            con_presupuesto=lambda d: d.referencia_proceso.isin(idx.loc[idx.tiene == True, "proceso"]),  # noqa: E712
            descargado=lambda d: d.referencia_proceso.isin(dl.proceso),
        )
        .groupby("entidad_codigo")[["indexado", "con_presupuesto", "descargado"]]
        .agg(["sum", "count"])
    )
    print(resumen.to_string())


def main() -> None:
    parser = argparse.ArgumentParser(description="Adquisicion de presupuestos SECOP II")
    parser.add_argument("comando", choices=["indexar", "descargar", "pendientes", "importar", "estado"])
    parser.add_argument("--entidad")
    parser.add_argument("--limite", type=int, help="N procesos de mayor valor")
    parser.add_argument("--sin-apu", action="store_true")
    parser.add_argument("--db", type=Path, default=duckdb_path())
    a = parser.parse_args()
    init_database(a.db, verbose=False)
    if a.comando == "indexar":
        cmd_indexar(a.db, a.entidad, a.limite)
    elif a.comando == "descargar":
        cmd_descargar(a.db, a.entidad, a.limite, not a.sin_apu)
    elif a.comando == "pendientes":
        cmd_pendientes(a.db, a.entidad, a.limite, not a.sin_apu)
    elif a.comando == "importar":
        cmd_importar(a.db)
    else:
        cmd_estado(a.db)


if __name__ == "__main__":
    main()
