"""Parser de presupuestos de obra: detecta encabezados y extrae items de material objetivo.

Flujo por hoja:
1. Omite hojas de APU (sus insumos son cantidades por unidad de otro item).
2. Busca la fila de encabezado (descripcion + unidad + cantidad) en las primeras N filas,
   admitiendo encabezados partidos en dos filas ('VALOR' / 'UNITARIO').
3. Recorre las filas de datos, clasifica la descripcion y normaliza a toneladas.
4. Aplica controles de calidad que bajan la confianza y dejan alertas explicitas.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from src.extraction.classifier import MaterialClassifier
from src.extraction.schemas import HojaProcesada, ItemMaterial
from src.extraction.text_utils import normalize_header, normalize_text, parse_number

REQUIRED_FIELDS = ("descripcion", "unidad", "cantidad")
# Orden de prioridad al asignar columnas: los campos de valor primero, para que
# 'valor unitario' no se confunda con 'unidad'.
FIELD_PRIORITY = ("valor_unitario", "valor_total", "descripcion", "cantidad", "unidad", "item")

CONFIANZA_BASE = 0.9


@dataclass
class HeaderMatch:
    fila: int  # indice 0-based de la ultima fila del encabezado
    columnas: dict[str, int]


def _cell_matches(cell: str, synonyms: list[str]) -> bool:
    if not cell:
        return False
    for syn in synonyms:
        syn_n = normalize_header(syn)
        if cell == syn_n or (len(syn_n) >= 6 and cell.startswith(syn_n)):
            return True
    return False


def _map_columns(cells: list[str], sinonimos: dict[str, list[str]]) -> dict[str, int]:
    columnas: dict[str, int] = {}
    usadas: set[int] = set()
    for field in FIELD_PRIORITY:
        for idx, cell in enumerate(cells):
            if idx not in usadas and _cell_matches(cell, sinonimos.get(field, [])):
                columnas[field] = idx
                usadas.add(idx)
                break
    return columnas


def detect_header(rows: list[list[Any]], sinonimos: dict[str, list[str]], max_rows: int) -> HeaderMatch | None:
    best: HeaderMatch | None = None
    limit = min(len(rows), max_rows)
    for i in range(limit):
        single = [normalize_header(c) for c in rows[i]]
        candidates = [(i, single)]
        if i + 1 < len(rows):
            nxt = [normalize_header(c) for c in rows[i + 1]]
            width = max(len(single), len(nxt))
            single_p = single + [""] * (width - len(single))
            nxt_p = nxt + [""] * (width - len(nxt))
            joined = [f"{a} {b}".strip() for a, b in zip(single_p, nxt_p)]
            candidates.append((i + 1, joined))
        for fila, cells in candidates:
            cols = _map_columns(cells, sinonimos)
            if all(f in cols for f in REQUIRED_FIELDS):
                if best is None or len(cols) > len(best.columnas):
                    best = HeaderMatch(fila=fila, columnas=cols)
        if best is not None and len(best.columnas) == len(FIELD_PRIORITY):
            break
    return best


def is_apu_sheet(sheet_name: str, patrones: list[str]) -> bool:
    name = normalize_text(sheet_name)
    return any(normalize_text(p) in name for p in patrones)


def _get(row: list[Any], idx: int | None) -> Any:
    if idx is None or idx >= len(row):
        return None
    return row[idx]


def parse_sheet(
    sheet_name: str,
    rows: list[list[Any]],
    *,
    classifier: MaterialClassifier,
    extraccion_cfg: dict[str, Any],
    id_contrato: str,
    archivo_origen: str,
    hash_archivo: str,
    metodo: str,
) -> tuple[HojaProcesada, list[ItemMaterial]]:
    if not rows or all(all(c in (None, "") for c in r) for r in rows):
        return HojaProcesada(hoja=sheet_name, estado="vacia"), []
    if is_apu_sheet(sheet_name, extraccion_cfg.get("patrones_hoja_apu", [])):
        return HojaProcesada(hoja=sheet_name, estado="omitida_apu", filas_leidas=len(rows)), []

    header = detect_header(
        rows,
        extraccion_cfg["sinonimos_encabezado"],
        int(extraccion_cfg.get("filas_maximas_busqueda_encabezado", 40)),
    )
    if header is None:
        return HojaProcesada(hoja=sheet_name, estado="sin_encabezado", filas_leidas=len(rows)), []

    cols = header.columnas
    items: list[ItemMaterial] = []
    for r_idx in range(header.fila + 1, len(rows)):
        row = rows[r_idx]
        descripcion = _get(row, cols["descripcion"])
        clasif = classifier.classify(descripcion)
        if clasif is None:
            continue

        raw_unidad = _get(row, cols["unidad"])
        unidad = str(raw_unidad).strip() if raw_unidad not in (None, "") else None
        cantidad, cant_ambigua = parse_number(_get(row, cols["cantidad"]))
        if cantidad is None and unidad is None:
            continue  # titulo de capitulo, p. ej. 'CAPITULO 4 - ACERO DE REFUERZO'

        v_unit, vu_ambiguo = parse_number(_get(row, cols.get("valor_unitario")))
        v_total, _ = parse_number(_get(row, cols.get("valor_total")))

        alertas: list[str] = []
        confianza = CONFIANZA_BASE
        toneladas = classifier.to_tonnes(cantidad, unidad)

        if cantidad is None:
            alertas.append("sin_cantidad")
            confianza -= 0.4
        elif cantidad <= 0:
            alertas.append("cantidad_no_positiva")
            confianza -= 0.4
            toneladas = None
        if cant_ambigua:
            alertas.append("cantidad_formato_ambiguo")
            confianza -= 0.2
        if cantidad is not None and unidad is not None and toneladas is None and cantidad > 0:
            alertas.append(f"unidad_no_masica:{normalize_header(unidad)}")
            confianza -= 0.4
        elif unidad is None:
            alertas.append("sin_unidad")
            confianza -= 0.4

        precio_kg: float | None = None
        if toneladas and cantidad and v_unit and not vu_ambiguo:
            kg_por_unidad = (toneladas / cantidad) * 1000.0
            precio_kg = v_unit / kg_por_unidad
            rango = classifier.rangos_precio.get(clasif.material)
            if rango and not (rango[0] <= precio_kg <= rango[1]):
                if rango[0] <= precio_kg / 1000.0 <= rango[1]:
                    alertas.append("precio_sugiere_unidad_tonelada")
                elif rango[0] <= precio_kg * 1000.0 <= rango[1]:
                    alertas.append("precio_sugiere_unidad_kg")
                else:
                    alertas.append("precio_implicito_fuera_de_rango")
                confianza -= 0.3

        if cantidad and v_unit and v_total:
            esperado = cantidad * v_unit
            if esperado > 0 and abs(esperado - v_total) / esperado > 0.02:
                alertas.append("total_inconsistente_con_cantidad_x_unitario")
                confianza -= 0.1

        codigo = _get(row, cols.get("item"))
        items.append(
            ItemMaterial(
                id_contrato=id_contrato,
                archivo_origen=archivo_origen,
                hash_archivo=hash_archivo,
                hoja=sheet_name,
                fila=r_idx + 1,
                material_objetivo=clasif.material,
                subcategoria_material=clasif.subcategoria,
                palabra_clave_detectada=clasif.palabra_clave,
                codigo_item=str(codigo).strip() if codigo not in (None, "") else None,
                descripcion_item_original=str(descripcion).strip(),
                cantidad_original=cantidad,
                unidad_original=unidad,
                toneladas_normalizadas=toneladas,
                valor_unitario_cop=v_unit,
                valor_total_cop=v_total,
                precio_implicito_cop_por_kg=round(precio_kg, 2) if precio_kg else None,
                metodo_extraccion=metodo,  # type: ignore[arg-type]
                confianza_extraccion=round(max(0.05, min(1.0, confianza)), 2),
                alertas=alertas,
            )
        )

    hoja = HojaProcesada(
        hoja=sheet_name,
        estado="procesada",
        fila_encabezado=header.fila + 1,
        columnas_detectadas=cols,
        filas_leidas=len(rows),
        items_material=len(items),
    )
    return hoja, items


def mark_cross_sheet_duplicates(items: list[ItemMaterial]) -> None:
    """Un mismo item repetido en otra hoja (ej. 'RESUMEN' y 'PRESUPUESTO') no se suma dos veces.

    Se conserva la primera aparicion; las siguientes quedan con toneladas=None y una alerta.
    """
    vistos: dict[tuple[str, float | None, str], ItemMaterial] = {}
    for item in items:
        key = (
            normalize_text(item.descripcion_item_original),
            item.cantidad_original,
            normalize_header(item.unidad_original),
        )
        previo = vistos.get(key)
        if previo is not None and previo.hoja != item.hoja:
            item.alertas.append(f"duplicado_de:{previo.ubicacion_en_archivo}")
            item.toneladas_normalizadas = None
            item.confianza_extraccion = round(max(0.05, item.confianza_extraccion - 0.3), 2)
        else:
            vistos.setdefault(key, item)
