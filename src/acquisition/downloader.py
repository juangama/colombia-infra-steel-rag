"""Descarga de archivos de SECOP II desde la URL oficial del indice de datos abiertos.

Politica deliberada:
- Cliente identificado (User-Agent propio), sin simular un navegador ni evadir controles.
- Pausa entre descargas y freno automatico: si el servidor bloquea varias veces seguidas
  (403), se detiene el lote y los archivos pasan a la lista de descarga manual.
- Valida el contenido por sus bytes iniciales: un 200 con una pagina HTML no es un Excel.
"""

from __future__ import annotations

import hashlib
import re
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

import requests

from src.acquisition.selector import Documento, classify_name
from src.common.socrata import USER_AGENT
from src.extraction.text_utils import normalize_text

MAX_BYTES = 300 * 1024 * 1024
MAGIC = {
    "zip": b"PK\x03\x04",  # xlsx, xlsm, docx y zip
    "ole": b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",  # xls, doc
    "pdf": b"%PDF",
    "rar": b"Rar!",
    "7z": b"7z\xbc\xaf\x27\x1c",
}
EXPECTED = {"xlsx": "zip", "xlsm": "zip", "docx": "zip", "zip": "zip", "xls": "ole", "doc": "ole",
            "pdf": "pdf", "rar": "rar", "7z": "7z"}


def sniff(head: bytes) -> str:
    for kind, magic in MAGIC.items():
        if head.startswith(magic):
            return kind
    if head.lstrip()[:1] == b"<":
        return "html"
    return "desconocido"


def safe_filename(doc: Documento) -> str:
    name = re.sub(r"[^\w.\- ()]+", "_", doc.nombre_archivo, flags=re.UNICODE).strip(" .") or "archivo"
    if doc.extension and not name.lower().endswith("." + doc.extension.lower()):
        name = f"{name}.{doc.extension.lower()}"
    return f"{doc.id_documento}__{name}"[:180]


@dataclass
class ResultadoDescarga:
    id_documento: str
    proceso: str
    estado: str  # ok | bloqueado_403 | http_<n> | respuesta_html | tipo_inesperado | error_red | no_intentado
    http_status: int | None = None
    ruta_local: str | None = None
    sha256: str | None = None
    bytes_descargados: int = 0
    detalle: str | None = None


class Downloader:
    def __init__(
        self,
        session: requests.Session | None = None,
        pausa_segundos: float = 2.0,
        max_bloqueos_consecutivos: int = 3,
        timeout: int = 180,
        sleep=time.sleep,
    ) -> None:
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})
        self.pausa = pausa_segundos
        self.max_bloqueos = max_bloqueos_consecutivos
        self.timeout = timeout
        self._sleep = sleep
        self.bloqueos_consecutivos = 0

    @property
    def frenado(self) -> bool:
        return self.bloqueos_consecutivos >= self.max_bloqueos

    def download(self, doc: Documento, dest_dir: Path) -> ResultadoDescarga:
        if self.frenado:
            return ResultadoDescarga(doc.id_documento, doc.proceso, "no_intentado",
                                     detalle="lote detenido: el servidor bloqueo descargas consecutivas")
        dest_dir.mkdir(parents=True, exist_ok=True)
        final = dest_dir / safe_filename(doc)
        tmp = final.with_suffix(final.suffix + ".part")
        try:
            with self.session.get(doc.url_descarga, stream=True, timeout=self.timeout, allow_redirects=True) as resp:
                if resp.status_code != 200:
                    if resp.status_code in (401, 403, 429):
                        self.bloqueos_consecutivos += 1
                    estado = "bloqueado_403" if resp.status_code == 403 else f"http_{resp.status_code}"
                    return ResultadoDescarga(doc.id_documento, doc.proceso, estado, resp.status_code,
                                             detalle=resp.headers.get("Server"))
                h = hashlib.sha256()
                total = 0
                head = b""
                with tmp.open("wb") as f:
                    for chunk in resp.iter_content(1 << 16):
                        if not chunk:
                            continue
                        if len(head) < 16:
                            head += chunk[:16]
                        total += len(chunk)
                        if total > MAX_BYTES:
                            raise ValueError(f"archivo supera {MAX_BYTES} bytes")
                        h.update(chunk)
                        f.write(chunk)
        except (requests.RequestException, ValueError, OSError) as exc:
            tmp.unlink(missing_ok=True)
            return ResultadoDescarga(doc.id_documento, doc.proceso, "error_red", detalle=f"{type(exc).__name__}: {exc}")
        finally:
            self._sleep(self.pausa)

        kind = sniff(head)
        if kind == "html":
            tmp.unlink(missing_ok=True)
            self.bloqueos_consecutivos += 1  # tipico de paginas de captcha o de error
            return ResultadoDescarga(doc.id_documento, doc.proceso, "respuesta_html", 200,
                                     detalle="el servidor devolvio HTML en lugar del archivo")
        esperado = EXPECTED.get(doc.extension.lower())
        if esperado and kind != esperado:
            tmp.unlink(missing_ok=True)
            return ResultadoDescarga(doc.id_documento, doc.proceso, "tipo_inesperado", 200,
                                     detalle=f"extension {doc.extension} pero contenido {kind}")
        tmp.replace(final)
        self.bloqueos_consecutivos = 0
        detalle = None
        if doc.tamano_bytes and abs(total - doc.tamano_bytes) > max(1024, 0.01 * doc.tamano_bytes):
            detalle = f"tamano {total} distinto al del indice {doc.tamano_bytes}"
        return ResultadoDescarga(doc.id_documento, doc.proceso, "ok", 200, str(final), h.hexdigest(), total, detalle)


def extract_relevant_from_zip(zip_path: Path, dest_dir: Path, max_total: int = MAX_BYTES) -> list[Path]:
    """Extrae de un .zip solo presupuestos/APU/cantidades (Excel o PDF), sin rutas internas.

    Protegido contra 'zip slip' (se usa solo el nombre base) y contra bombas de compresion.
    """
    out: list[Path] = []
    total = 0
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            base = Path(info.filename.replace("\\", "/")).name
            ext = base.rsplit(".", 1)[-1].lower() if "." in base else ""
            if ext not in {"xlsx", "xlsm", "xls", "pdf"}:
                continue
            if classify_name(base, ext) not in {"presupuesto", "apu", "propuesta_economica", "modificacion_cantidades"}:
                continue
            total += info.file_size
            if total > max_total or info.file_size > max_total:
                break
            target = dest_dir / f"{zip_path.stem}__{normalize_text(base).replace(' ', '_')}"
            with zf.open(info) as src, target.open("wb") as dst:
                dst.write(src.read(max_total))
            out.append(target)
    return out
