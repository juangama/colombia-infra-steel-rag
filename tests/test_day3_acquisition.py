"""Tests del Dia 3: indice de archivos SECOP II, seleccion de presupuestos, descarga e importacion."""

import io
import zipfile
from datetime import datetime
from pathlib import Path

import pytest
import requests

from src.acquisition.downloader import Downloader, extract_relevant_from_zip, sniff
from src.acquisition.inbox import import_inbox, match_file
from src.acquisition.selector import Documento, classify_name, detect_lote, select_for_process
from src.common.socrata import SocrataClient

XLSX_BYTES = b"PK\x03\x04" + b"\x00" * 100


def doc(i, nombre, ext, fecha="2026-01-01", size=1000, proceso="CO1.BDOS.1"):
    return Documento(str(i), proceso, nombre, ext, size, datetime.fromisoformat(fecha), f"https://x/{i}")


# ---------------------------------------------------------------- selector
@pytest.mark.parametrize(
    "nombre, ext, categoria",
    [
        ("Formulario 1 - Presupuesto Oficial- Adenda 3 - LP 057 2025.xlsx", "xlsx", "presupuesto"),
        ("FORMULARIO 1 - PPTO OFICIAL & PPTA ECONOMICA MALLA VIAL.xlsx", "xlsx", "presupuesto"),
        ("APU Variante.xlsx", "xlsx", "apu"),
        ("Analisis de Precios Unitarios.pdf", "pdf", "apu"),
        ("Formato Propuesta Economica.xlsx", "xlsx", "propuesta_economica"),
        ("ACTA MODIFICACION CANTIDADES No. 4.pdf", "pdf", "modificacion_cantidades"),
        ("Certificado de Disponibilidad Presupuestal 123.pdf", "pdf", "excluido"),
        ("Anexo 2- Cronograma LP-057-2025.xlsm", "xlsm", "excluido"),
        ("documentos del proceso.zip", "zip", "comprimido"),
        ("12. COMPROMISO ANTICORRUPCION.pdf", "pdf", "otro"),
        ("H_FORMULARIO_PRESUPUESTO_OFICIAL.xlsx", "xlsx", "presupuesto"),
        ("CCE-EICP-FM-17_FORMATO_EXPERIENCIA_MENOR_CUANTIA.xlsx", "xlsx", "excluido"),
    ],
)
def test_classify_name(nombre, ext, categoria):
    assert classify_name(nombre, ext) == categoria


def test_detect_lote():
    assert detect_lote("Formulario 1 Grupo 3 Def.xlsx") == "3"
    assert detect_lote("PRESUPUESTO OFICIAL MOMPOX -LOTE 2.xlsx") == "2"
    assert detect_lote("Presupuesto G12.pdf") == "12"
    assert detect_lote("Presupuesto oficial.xlsx") is None


def test_select_prefers_latest_adenda_excel_and_dedupes():
    docs = [
        doc(1, "Formulario 1 - Presupuesto Oficial - Variante.xlsx", "xlsx", "2025-11-27", 505330),
        doc(2, "Formulario 1 - Presupuesto Oficial - Variante.xlsx", "xlsx", "2025-11-27", 505330),
        doc(3, "Formulario 1 - Presupuesto Oficial - Definitivo - Variante.xlsx", "xlsx", "2025-12-23"),
        doc(4, "Formulario 1 - Presupuesto Oficial- Adenda 3 - LP 057.xlsx", "xlsx", "2026-02-02"),
        doc(5, "Presupuesto oficial.pdf", "pdf", "2026-03-01"),
        doc(6, "Certificado de Disponibilidad Presupuestal.pdf", "pdf"),
        doc(7, "documentos del proceso.zip", "zip", size=39_000_000),
    ]
    elegidos = select_for_process(docs)
    assert [d.id_documento for d in elegidos] == ["4"]  # sin zip: ya hay presupuesto suelto


def test_select_one_budget_per_lote_plus_apu_and_modifications():
    docs = [
        doc(1, "Formulario 1 Grupo 1 Def.xlsx", "xlsx"),
        doc(2, "Formulario 1 Grupo 2 Def.xlsx", "xlsx"),
        doc(3, "Formulario 1 Grupo 2.xlsx", "xlsx", "2025-01-01"),
        doc(4, "APU Grupo 1.xlsx", "xlsx"),
        doc(5, "Propuesta economica grupo 3.xlsx", "xlsx"),
        *[doc(10 + i, f"ACTA MODIFICACION CANTIDADES No. {i}.pdf", "pdf", f"2026-0{i}-01", 100 + i) for i in range(1, 6)],
    ]
    elegidos = {d.id_documento for d in select_for_process(docs)}
    assert elegidos == {"1", "2", "4", "5", "15", "14", "13"}
    sin_apu = {d.id_documento for d in select_for_process(docs, incluir_apu=False)}
    assert "4" not in sin_apu


def test_select_falls_back_to_zip_without_budget():
    docs = [doc(1, "documentos del proceso.zip", "zip", size=10), doc(2, "Pliego.zip", "zip", size=99),
            doc(3, "fotos.zip", "zip", size=500)]
    assert [d.id_documento for d in select_for_process(docs)] == ["2", "1"]


# ---------------------------------------------------------------- descarga
class FakeResp:
    def __init__(self, status=200, body=b"", headers=None):
        self.status_code = status
        self._body = body
        self.headers = headers or {}

    def iter_content(self, n):
        for i in range(0, len(self._body), n):
            yield self._body[i : i + n]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.headers = {}
        self.calls = 0

    def get(self, url, **kw):
        self.calls += 1
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def test_sniff():
    assert sniff(XLSX_BYTES) == "zip"
    assert sniff(b"%PDF-1.7") == "pdf"
    assert sniff(b"  <html>") == "html"


def test_download_ok_writes_file(tmp_path):
    s = FakeSession([FakeResp(200, XLSX_BYTES)])
    d = Downloader(session=s, sleep=lambda _: None)
    r = d.download(doc(1, "Presupuesto.xlsx", "xlsx", size=len(XLSX_BYTES)), tmp_path)
    assert r.estado == "ok" and r.bytes_descargados == len(XLSX_BYTES)
    assert Path(r.ruta_local).read_bytes() == XLSX_BYTES
    assert not list(tmp_path.glob("*.part"))


def test_download_identifies_itself():
    d = Downloader(session=FakeSession([]), sleep=lambda _: None)
    assert "colombia-infra-steel-rag" in d.session.headers["User-Agent"]


def test_download_html_instead_of_file_is_rejected(tmp_path):
    s = FakeSession([FakeResp(200, b"<!DOCTYPE html><html>captcha</html>")])
    r = Downloader(session=s, sleep=lambda _: None).download(doc(1, "P.xlsx", "xlsx"), tmp_path)
    assert r.estado == "respuesta_html"
    assert not list(tmp_path.iterdir())


def test_download_wrong_type_is_rejected(tmp_path):
    s = FakeSession([FakeResp(200, b"%PDF-1.4 ...")])
    r = Downloader(session=s, sleep=lambda _: None).download(doc(1, "P.xlsx", "xlsx"), tmp_path)
    assert r.estado == "tipo_inesperado"


def test_circuit_breaker_stops_after_consecutive_blocks(tmp_path):
    s = FakeSession([FakeResp(403, headers={"Server": "Microsoft-Azure-Application-Gateway/v2"})] * 3)
    d = Downloader(session=s, sleep=lambda _: None, max_bloqueos_consecutivos=3)
    results = [d.download(doc(i, f"P{i}.xlsx", "xlsx"), tmp_path) for i in range(5)]
    assert [r.estado for r in results] == ["bloqueado_403"] * 3 + ["no_intentado"] * 2
    assert s.calls == 3  # no sigue golpeando al servidor


def test_network_error_is_reported(tmp_path):
    s = FakeSession([requests.ConnectionError("reset")])
    r = Downloader(session=s, sleep=lambda _: None).download(doc(1, "P.xlsx", "xlsx"), tmp_path)
    assert r.estado == "error_red"


def test_zip_extraction_is_selective_and_safe(tmp_path):
    zpath = tmp_path / "documentos del proceso.zip"
    with zipfile.ZipFile(zpath, "w") as z:
        z.writestr("../../etc/Formulario 1 Presupuesto Oficial.xlsx", XLSX_BYTES)
        z.writestr("carpeta/APU.xlsx", XLSX_BYTES)
        z.writestr("carpeta/Poliza.pdf", b"%PDF")
        z.writestr("carpeta/script.exe", b"MZ")
    out = tmp_path / "out"
    out.mkdir()
    extracted = extract_relevant_from_zip(zpath, out)
    assert len(extracted) == 2
    assert all(p.parent == out for p in extracted)  # nada fuera del destino (zip slip)


# ---------------------------------------------------------------- importacion manual
def test_inbox_matches_renamed_browser_copy(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    f = inbox / "Formulario 1 - Presupuesto (1).xlsx"
    f.write_bytes(XLSX_BYTES)
    cands = [
        doc(1, "Formulario 1 - Presupuesto.xlsx", "xlsx", size=len(XLSX_BYTES), proceso="P1"),
        doc(2, "Otro.xlsx", "xlsx", size=len(XLSX_BYTES), proceso="P2"),
    ]
    d, estado = match_file(f, cands)
    assert estado == "importado" and d.id_documento == "1"

    res = import_inbox(inbox, cands, lambda p: tmp_path / "samples" / p)
    assert res[0].estado == "importado"
    assert res[0].destino.parent == tmp_path / "samples" / "P1"
    assert not f.exists()


def test_inbox_ambiguous_and_unmatched(tmp_path):
    f = tmp_path / "x.xlsx"
    f.write_bytes(XLSX_BYTES)
    cands = [doc(1, "a.xlsx", "xlsx", size=len(XLSX_BYTES), proceso="P1"),
             doc(2, "b.xlsx", "xlsx", size=len(XLSX_BYTES), proceso="P2")]
    assert match_file(f, cands)[1] == "ambiguo"
    assert match_file(f, [doc(3, "x.xlsx", "xlsx", size=1)])[1] == "sin_coincidencia"


def test_inbox_rejects_html_saved_as_xlsx(tmp_path):
    inbox = tmp_path / "in"
    inbox.mkdir()
    body = b"<html>error</html>"
    (inbox / "P.xlsx").write_bytes(body)
    res = import_inbox(inbox, [doc(1, "P.xlsx", "xlsx", size=len(body))], lambda p: tmp_path / p)
    assert res[0].estado == "contenido_invalido"


# ---------------------------------------------------------------- socrata
class JsonResp:
    def __init__(self, status, data=None):
        self.status_code = status
        self._data = data or []

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}", response=self)

    def json(self):
        return self._data


def test_socrata_paginates_and_retries():
    pages = [JsonResp(503), JsonResp(200, [{"a": 1}, {"a": 2}]), JsonResp(200, [{"a": 3}])]
    s = FakeSession(pages)
    client = SocrataClient(page_size=2, session=s, sleep=lambda _: None)
    assert [r["a"] for r in client.iter_rows("ds", "1=1")] == [1, 2, 3]
    assert s.calls == 3


def test_socrata_does_not_retry_client_errors():
    s = FakeSession([JsonResp(400)])
    with pytest.raises(requests.HTTPError):
        SocrataClient(session=s, sleep=lambda _: None).get("ds", {})
    assert s.calls == 1
