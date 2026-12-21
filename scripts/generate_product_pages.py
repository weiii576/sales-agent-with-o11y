import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
from sales_core.seed import ProductSeed, load_product_seeds

MODEL = "deepseek-ai/DeepSeek-V4.1-Flash"
INSTRUCTIONS = """你是台灣 3C 電商「極光數位」的產品文案編輯。
請依照提供的產品資料，寫一份繁體中文的產品說明頁，使用台灣用語。

格式必須是 Markdown，結構如下：
# <產品名稱>
一段兩到三句的產品簡介，內容要提到型號。
## 產品特色
三到五個條列，每個條列一到兩句。
## 規格
把提供的規格逐項條列，不可增加或修改任何數值。
## 適合對象
兩到三句。
## 常見問題
三組問答，每組以「**問：**」開頭，下一行以「答：」開頭。問題要是顧客真的會問的使用問題。

規定：
- 不可出現價格、折扣、庫存數量、保固期限、退換貨規定。
- 不可提到其他品牌或真實存在的公司與產品名稱。
- 不可編造提供的資料裡沒有的規格數值。
- 只輸出 Markdown 本文，不要加說明或程式碼區塊。"""


def page_path(output_dir: Path, product: ProductSeed) -> Path:
    slug = product.model_number.lower().replace(" ", "-")
    return output_dir / f"{slug}.md"


def generate(client: httpx.Client, product: ProductSeed) -> str:
    specs = "\n".join(f"- {key}：{value}" for key, value in product.specs.items())
    facts = (
        f"型號：{product.model_number}\n"
        f"名稱：{product.name}\n"
        f"類別：{product.category}\n"
        f"規格：\n{specs}"
    )
    response = client.post(
        "https://api.deepinfra.com/v1/openai/chat/completions",
        json={
            "model": MODEL,
            "temperature": 0.4,
            "max_tokens": 1200,
            "messages": [
                {"role": "system", "content": INSTRUCTIONS},
                {"role": "user", "content": facts},
            ],
        },
    )
    response.raise_for_status()
    text: str = response.json()["choices"][0]["message"]["content"]
    return text.strip() + "\n"


def main() -> None:
    seeds_path, output_dir = Path(sys.argv[1]), Path(sys.argv[2])
    output_dir.mkdir(parents=True, exist_ok=True)
    products = [
        product
        for product in load_product_seeds(seeds_path)
        if not page_path(output_dir, product).exists()
    ]
    headers = {"Authorization": f"Bearer {os.environ['DEEPINFRA_API_KEY']}"}
    with httpx.Client(timeout=120, headers=headers) as client, ThreadPoolExecutor(6) as pool:
        for product, text in zip(
            products, pool.map(lambda p: generate(client, p), products), strict=True
        ):
            page_path(output_dir, product).write_text(text, encoding="utf-8")
            print(f"wrote {page_path(output_dir, product)}")
    print(f"generated {len(products)} pages, existing pages were left untouched")


if __name__ == "__main__":
    main()
