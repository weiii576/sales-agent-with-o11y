import sys
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field
from sqlalchemy import Engine
from sqlalchemy.dialects.postgresql import insert

from sales_core.db.engine import make_engine
from sales_core.db.models import Product
from sales_core.settings import Settings


class ProductSeed(BaseModel):
    model_number: str
    name: str
    category: str
    price_twd: int = Field(ge=0)
    stock: int = Field(ge=0)
    specs: dict[str, Any]


def load_product_seeds(path: Path) -> list[ProductSeed]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [ProductSeed.model_validate(item) for item in raw]


def seed_products(engine: Engine, seeds: list[ProductSeed]) -> int:
    rows = [seed.model_dump() for seed in seeds]
    statement = insert(Product).values(rows)
    upsert = statement.on_conflict_do_update(
        index_elements=[Product.model_number],
        set_={
            column: statement.excluded[column]
            for column in ("name", "category", "price_twd", "stock", "specs")
        },
    )
    with engine.begin() as connection:
        connection.execute(upsert)
    return len(rows)


def main() -> None:
    path = Path(sys.argv[1])
    count = seed_products(make_engine(Settings()), load_product_seeds(path))
    print(f"seeded {count} products from {path}")


if __name__ == "__main__":
    main()
