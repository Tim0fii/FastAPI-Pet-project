"""HTTP client for catalog-service (the only way orders learns about products)."""

import asyncio
import uuid
from decimal import Decimal

import httpx
from pydantic import BaseModel, ValidationError

from shop_common.errors import UnprocessableError, UpstreamError
from shop_common.logging import get_logger

log = get_logger(__name__)


class ProductInfo(BaseModel):
    id: uuid.UUID
    name: str
    price: Decimal


class CatalogClient:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self.http = http

    async def get_product(self, product_id: uuid.UUID) -> ProductInfo:
        try:
            resp = await self.http.get(f"/products/{product_id}")
        except httpx.HTTPError as exc:
            log.warning("catalog_unreachable", error=str(exc))
            raise UpstreamError("Catalog service is unavailable") from exc
        if resp.status_code == httpx.codes.NOT_FOUND:
            raise UnprocessableError(f"Unknown product {product_id}")
        if resp.is_error:
            log.warning("catalog_error", status=resp.status_code)
            raise UpstreamError(f"Catalog service returned {resp.status_code}")
        try:
            return ProductInfo.model_validate_json(resp.content)
        except ValidationError as exc:
            raise UpstreamError("Catalog service returned an invalid product") from exc

    async def get_products(self, ids: list[uuid.UUID]) -> dict[uuid.UUID, ProductInfo]:
        products = await asyncio.gather(*(self.get_product(pid) for pid in ids))
        return {p.id: p for p in products}
