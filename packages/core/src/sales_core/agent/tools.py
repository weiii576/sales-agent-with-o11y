import json
from dataclasses import dataclass
from typing import Annotated, Any

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, InjectedToolArg, StructuredTool
from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, Engine, func, insert, select
from sqlalchemy.orm import InstrumentedAttribute

from sales_core.agent.outcome import Passage, SearchRecord, ToolName
from sales_core.db.models import Lead, Product
from sales_core.retrieval.search import RetrievalResult, Retriever

PRODUCT_ROW_LIMIT = 8


class SearchKnowledgeArgs(BaseModel):
    query: str = Field(
        min_length=1,
        description="一句完整、可獨立理解的繁體中文問題，把對話中省略的主詞補回去。",
    )
    first_marker_number: Annotated[int, InjectedToolArg] = 1


class LookupProductArgs(BaseModel):
    model_number: str | None = Field(default=None, description="型號或型號的一部分，例如 AX-200")
    category: str | None = Field(default=None, description="產品類別，必須是工具說明列出的類別之一")
    max_price_twd: int | None = Field(default=None, ge=0, description="新台幣價格上限")
    in_stock_only: bool = Field(default=False, description="true 時只回傳有庫存的產品")


class CreateLeadArgs(BaseModel):
    name: str = Field(min_length=1, description="顧客實際提供的姓名")
    contact: str = Field(min_length=1, description="顧客實際提供的電話或 email")
    interest: str = Field(
        min_length=1, description="顧客感興趣的產品或需求，例如「AB-14 Air 20 台」"
    )


@dataclass(frozen=True)
class AgentTools:
    engine: Engine
    retriever: Retriever

    def categories(self) -> list[str]:
        with self.engine.connect() as connection:
            return list(
                connection.execute(select(Product.category).distinct().order_by(Product.category))
                .scalars()
                .all()
            )

    def as_langchain_tools(self) -> list[BaseTool]:
        return [
            StructuredTool.from_function(
                self._search_knowledge,
                name=ToolName.SEARCH_KNOWLEDGE,
                description=(
                    "搜尋極光數位的知識庫：保固、退換貨、退款、付款、配送、發票、會員、促銷、"
                    "門市與客服、維修、AuroraCare、產品使用教學。"
                ),
                args_schema=SearchKnowledgeArgs,
                response_format="content_and_artifact",
            ),
            StructuredTool.from_function(
                self._lookup_product,
                name=ToolName.LOOKUP_PRODUCT,
                description=(
                    "查詢產品的名稱、價格、庫存與規格。價格、庫存、規格只能以這個工具的結果為準。"
                    f"每次最多回傳 {PRODUCT_ROW_LIMIT} 筆，依價格由低到高。"
                    f"可用的類別：{'、'.join(self.categories())}。"
                ),
                args_schema=LookupProductArgs,
            ),
            StructuredTool.from_function(
                self._create_lead,
                name=ToolName.CREATE_LEAD,
                description="記錄顧客留下的聯絡資料。只有顧客已經實際提供姓名與聯絡方式時才可以呼叫。",
                args_schema=CreateLeadArgs,
            ),
        ]

    def _search_knowledge(
        self, query: str, config: RunnableConfig, first_marker_number: int = 1
    ) -> tuple[str, dict[str, Any]]:
        tenant_id = config.get("metadata", {}).get("tenant_id")
        result = self.retriever.search(query, tenant_id=tenant_id)
        record = _search_record(result, first_marker_number)
        if not record.passages:
            return "知識庫沒有找到任何段落。", record.model_dump(mode="json")
        blocks = [
            f"[{passage.marker}]\n{chunk.content}"
            for passage, chunk in zip(record.passages, result.chunks, strict=True)
        ]
        return "\n\n".join(blocks), record.model_dump(mode="json")

    def _lookup_product(
        self,
        model_number: str | None = None,
        category: str | None = None,
        max_price_twd: int | None = None,
        in_stock_only: bool = False,
    ) -> str:
        statement = select(Product)
        if model_number:
            statement = statement.where(
                _squashed_column(Product.model_number).contains(
                    _squashed(model_number), autoescape=True
                )
            )
        if category:
            statement = statement.where(Product.category == category.strip())
        if max_price_twd is not None:
            statement = statement.where(Product.price_twd <= max_price_twd)
        if in_stock_only:
            statement = statement.where(Product.stock > 0)
        total = select(func.count()).select_from(statement.subquery())
        page = statement.order_by(Product.price_twd, Product.model_number).limit(PRODUCT_ROW_LIMIT)
        with self.engine.connect() as connection:
            matched = connection.execute(total).scalar_one()
            rows = connection.execute(page).all()
        if not rows:
            return "沒有符合條件的產品。"
        listing = json.dumps(
            [
                {
                    "型號": row.model_number,
                    "名稱": row.name,
                    "類別": row.category,
                    "價格（新台幣）": row.price_twd,
                    "庫存": row.stock,
                    "規格": row.specs,
                }
                for row in rows
            ],
            ensure_ascii=False,
        )
        if matched > len(rows):
            return f"{listing}\n符合條件的共 {matched} 筆，只列出價格最低的 {len(rows)} 筆。"
        return listing

    def _create_lead(self, name: str, contact: str, interest: str, config: RunnableConfig) -> str:
        thread_id = config["configurable"]["thread_id"]
        with self.engine.begin() as connection:
            connection.execute(
                insert(Lead).values(
                    thread_id=thread_id,
                    name=name.strip(),
                    contact=contact.strip(),
                    interest=interest.strip(),
                )
            )
        return "已記錄聯絡資料，專人會與顧客聯繫。"


def _squashed(value: str) -> str:
    return value.lower().replace(" ", "").replace("-", "")


def _squashed_column(column: InstrumentedAttribute[str]) -> ColumnElement[str]:
    return func.replace(func.replace(func.lower(column), " ", ""), "-", "")


def _search_record(result: RetrievalResult, first_marker_number: int) -> SearchRecord:
    return SearchRecord(
        query=result.query,
        passages=tuple(
            Passage(
                marker=f"K{number}",
                chunk_id=chunk.chunk_id,
                doc_id=chunk.doc_id,
                source_type=chunk.source_type,
                title=chunk.content.strip().splitlines()[0][:80],
                score=chunk.score,
            )
            for number, chunk in enumerate(result.chunks, start=first_marker_number)
        ),
    )
