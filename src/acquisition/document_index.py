"""Consulta los indices oficiales de archivos de SECOP II (datos.gov.co) por proceso."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

import duckdb
import pandas as pd

from src.acquisition.selector import Documento, enrich
from src.common.socrata import SocrataClient, soql_quote

SELECT_FIELDS = (
    "id_documento,proceso,n_mero_de_contrato,nombre_archivo,extensi_n,"
    "tamanno_archivo,fecha_carga,url_descarga_documento"
)
CHUNK = 40  # procesos por consulta IN (...) para no exceder el largo de URL


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", ""))
    except ValueError:
        return None


def row_to_documento(row: dict, dataset_id: str) -> Documento | None:
    url = row.get("url_descarga_documento")
    url = url.get("url") if isinstance(url, dict) else url
    if not row.get("id_documento") or not url:
        return None
    try:
        size = int(float(row.get("tamanno_archivo") or 0))
    except ValueError:
        size = 0
    return Documento(
        id_documento=str(row["id_documento"]),
        proceso=str(row.get("proceso") or ""),
        nombre_archivo=str(row.get("nombre_archivo") or ""),
        extension=str(row.get("extensi_n") or Path(str(row.get("nombre_archivo") or "")).suffix).lower().lstrip("."),
        tamano_bytes=size,
        fecha_carga=_parse_dt(row.get("fecha_carga")),
        url_descarga=str(url),
        id_contrato_documento=row.get("n_mero_de_contrato"),
        dataset_origen=dataset_id,
    )


def fetch_index(client: SocrataClient, datasets: Iterable[str], procesos: Iterable[str]) -> list[Documento]:
    procesos = sorted({p for p in procesos if p})
    docs: dict[str, Documento] = {}
    for ds in datasets:
        for i in range(0, len(procesos), CHUNK):
            chunk = procesos[i : i + CHUNK]
            where = f"proceso in({','.join(soql_quote(p) for p in chunk)})"
            for row in client.iter_rows(ds, where, select=SELECT_FIELDS, order="id_documento"):
                doc = row_to_documento(row, ds)
                if doc is not None:
                    docs[doc.id_documento] = enrich(doc)
    return list(docs.values())


def save_index(docs: list[Documento], db_path: Path) -> int:
    if not docs:
        return 0
    df = pd.DataFrame(
        [
            {
                "id_documento": d.id_documento, "proceso": d.proceso,
                "id_contrato_documento": d.id_contrato_documento, "nombre_archivo": d.nombre_archivo,
                "extension": d.extension, "tamano_bytes": d.tamano_bytes, "fecha_carga": d.fecha_carga,
                "url_descarga": d.url_descarga, "dataset_origen": d.dataset_origen,
                "categoria_documento": d.categoria, "puntaje_presupuesto": d.puntaje, "lote": d.lote,
            }
            for d in docs
        ]
    )
    cols = list(df.columns)
    with duckdb.connect(str(db_path)) as con:
        con.register("df_idx", df)
        con.execute(f"INSERT OR REPLACE INTO secop_documentos_indice ({', '.join(cols)}) SELECT {', '.join(cols)} FROM df_idx")
    return len(df)


def load_index(db_path: Path, procesos: Iterable[str] | None = None) -> list[Documento]:
    with duckdb.connect(str(db_path)) as con:
        df = con.execute("SELECT * FROM secop_documentos_indice").df()
    if procesos is not None:
        df = df[df.proceso.isin(set(procesos))]
    out = []
    for r in df.itertuples(index=False):
        fc = r.fecha_carga
        out.append(
            Documento(
                id_documento=r.id_documento, proceso=r.proceso, nombre_archivo=r.nombre_archivo,
                extension=r.extension, tamano_bytes=int(r.tamano_bytes or 0),
                fecha_carga=None if pd.isna(fc) else pd.Timestamp(fc).to_pydatetime(),
                url_descarga=r.url_descarga, id_contrato_documento=r.id_contrato_documento,
                dataset_origen=r.dataset_origen,
            )
        )
    return out
