from pathlib import Path

from sales_core.db.models import Product
from sales_core.seed import ProductSeed, load_product_seeds, seed_products
from sqlalchemy import Engine, delete, func, select

REPO_ROOT = Path(__file__).resolve().parents[3]


def _product(price_twd: int) -> ProductSeed:
    return ProductSeed(
        model_number="TEST-1",
        name="測試耳機",
        category="耳機",
        price_twd=price_twd,
        stock=3,
        specs={"連線": "藍牙"},
    )


def test_seeding_twice_updates_the_product_instead_of_duplicating_it(engine: Engine) -> None:
    try:
        seed_products(engine, [_product(price_twd=1000)])
        seed_products(engine, [_product(price_twd=1200)])

        with engine.connect() as connection:
            prices = connection.execute(
                select(Product.price_twd).where(Product.model_number == "TEST-1")
            ).scalars()
            assert list(prices) == [1200]
    finally:
        with engine.begin() as connection:
            connection.execute(delete(Product).where(Product.model_number == "TEST-1"))


def test_repository_product_seeds_load_into_the_database(engine: Engine) -> None:
    seeds = load_product_seeds(REPO_ROOT / "seeds" / "products.yaml")
    try:
        seed_products(engine, seeds)

        with engine.connect() as connection:
            count = connection.execute(select(func.count()).select_from(Product)).scalar_one()
        assert count == len(seeds) == 30
    finally:
        with engine.begin() as connection:
            connection.execute(delete(Product))
