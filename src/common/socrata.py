"""Cliente minimo para la API Socrata de datos.gov.co, con paginacion y reintentos."""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from typing import Any

import requests

BASE_URL = "https://www.datos.gov.co/resource"
USER_AGENT = "colombia-infra-steel-rag/0.2 (analisis de datos abiertos de contratacion publica)"


class SocrataClient:
    def __init__(
        self,
        base_url: str = BASE_URL,
        timeout: int = 120,
        retries: int = 5,
        page_size: int = 1000,
        session: requests.Session | None = None,
        sleep=time.sleep,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.retries = retries
        self.page_size = page_size
        self.session = session or requests.Session()
        self._sleep = sleep
        self.session.headers.update({"Accept": "application/json", "User-Agent": USER_AGENT})
        token = os.getenv("SOCRATA_APP_TOKEN", "").strip()
        if token:
            self.session.headers["X-App-Token"] = token

    def get(self, dataset_id: str, params: dict[str, str]) -> list[dict[str, Any]]:
        url = f"{self.base_url}/{dataset_id}.json"
        last_exc: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                resp = self.session.get(url, params=params, timeout=self.timeout)
                if resp.status_code in (429, 500, 502, 503, 504):
                    raise requests.HTTPError(f"HTTP {resp.status_code}", response=resp)
                resp.raise_for_status()
                return resp.json()
            except (requests.ConnectionError, requests.Timeout, requests.HTTPError) as exc:
                status = getattr(getattr(exc, "response", None), "status_code", None)
                if status is not None and status < 500 and status != 429:
                    raise  # 400/403/404: reintentar no sirve
                last_exc = exc
                if attempt < self.retries:
                    self._sleep(min(60, 2 ** attempt * 2))
        assert last_exc is not None
        raise last_exc

    def iter_rows(
        self, dataset_id: str, where: str, select: str | None = None, order: str = ":id", max_rows: int | None = None
    ) -> Iterator[dict[str, Any]]:
        """Pagina con $offset y un $order estable (sin orden estable, Socrata puede repetir/omitir filas)."""
        offset = 0
        while True:
            params = {"$where": where, "$order": order, "$limit": str(self.page_size), "$offset": str(offset)}
            if select:
                params["$select"] = select
            rows = self.get(dataset_id, params)
            yield from rows
            offset += len(rows)
            if len(rows) < self.page_size or (max_rows is not None and offset >= max_rows):
                return


def soql_quote(value: str) -> str:
    """Escapa un literal SoQL (comillas simples duplicadas)."""
    return "'" + str(value).replace("'", "''") + "'"
