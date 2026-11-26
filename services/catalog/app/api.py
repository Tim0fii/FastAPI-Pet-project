import uuid

from fastapi import APIRouter, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.models import Product
from app.schemas import ProductCreate, ProductOut, ProductUpdate
from shop_common.auth import AdminUser
from shop_common.db import SessionDep
from shop_common.errors import ConflictError, NotFoundError
from shop_common.logging import get_logger
from shop_common.pagination import Page, PageDep

log = get_logger(__name__)
router = APIRouter(prefix="/products", tags=["products"])


@router.get("", response_model=Page[ProductOut])
async def list_products(session: SessionDep, page: PageDep) -> Page[ProductOut]:
    total = await session.scalar(select(func.count()).select_from(Product)) or 0
    rows = await session.scalars(
        select(Product)
        .order_by(Product.created_at, Product.id)
        .limit(page.limit)
        .offset(page.offset)
    )
    return Page(
        items=[ProductOut.model_validate(p) for p in rows],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.get("/{product_id}", response_model=ProductOut)
async def get_product(product_id: uuid.UUID, session: SessionDep) -> Product:
    product = await session.get(Product, product_id)
    if product is None:
        raise NotFoundError("Product not found")
    return product


@router.post("", response_model=ProductOut, status_code=status.HTTP_201_CREATED)
async def create_product(body: ProductCreate, session: SessionDep, admin: AdminUser) -> Product:
    product = Product(**body.model_dump())
    session.add(product)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise ConflictError(f"Product with SKU {body.sku!r} already exists") from exc
    await session.refresh(product)
    log.info("product_created", product_id=str(product.id), by=str(admin.id))
    return product


@router.patch("/{product_id}", response_model=ProductOut)
async def update_product(
    product_id: uuid.UUID, body: ProductUpdate, session: SessionDep, admin: AdminUser
) -> Product:
    product = await session.get(Product, product_id, with_for_update=True)
    if product is None:
        raise NotFoundError("Product not found")
    for field, value in body.model_dump(exclude_unset=True, exclude_none=True).items():
        setattr(product, field, value)
    await session.commit()
    await session.refresh(product)
    log.info("product_updated", product_id=str(product.id), by=str(admin.id))
    return product
