"""products, qa_entries, chunks, index_state"""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

EMBEDDING_DIMENSIONS = 1024


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_bigm")

    op.create_table(
        "products",
        sa.Column("model_number", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("price_twd", sa.Integer(), nullable=False),
        sa.Column("stock", sa.Integer(), nullable=False),
        sa.Column("specs", postgresql.JSONB(), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("price_twd >= 0", name="ck_products_price_not_negative"),
        sa.CheckConstraint("stock >= 0", name="ck_products_stock_not_negative"),
    )
    op.create_index("ix_products_category", "products", ["category"])

    op.create_table(
        "qa_entries",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Text()),
        sa.Column("question_variants", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("answer", sa.Text(), nullable=False),
        sa.Column(
            "status",
            sa.Enum("draft", "approved", "retired", name="qa_status"),
            server_default="draft",
            nullable=False,
        ),
        sa.Column("source_trace_id", sa.Uuid()),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column("approved_by", sa.Text()),
        sa.Column("approved_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "status <> 'approved' OR (approved_by IS NOT NULL AND approved_at IS NOT NULL)",
            name="ck_qa_entries_approved_has_approver",
        ),
        sa.CheckConstraint(
            "cardinality(question_variants) >= 1", name="ck_qa_entries_has_question"
        ),
    )

    op.create_table(
        "chunks",
        sa.Column("chunk_id", sa.Text(), primary_key=True),
        sa.Column("doc_id", sa.Text(), nullable=False),
        sa.Column("source_type", sa.Enum("doc", "qa", name="chunk_source_type"), nullable=False),
        sa.Column("tenant_id", sa.Text()),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("embedded_text", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(EMBEDDING_DIMENSIONS), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("source_version", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_chunks_doc_id", "chunks", ["doc_id"])
    op.create_index(
        "ix_chunks_embedding",
        "chunks",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_index(
        "ix_chunks_embedded_text_bigm",
        "chunks",
        ["embedded_text"],
        postgresql_using="gin",
        postgresql_ops={"embedded_text": "gin_bigm_ops"},
    )

    op.create_table(
        "index_state",
        sa.Column("id", sa.Boolean(), primary_key=True, server_default="true"),
        sa.Column("index_version", sa.Integer(), server_default="0", nullable=False),
        sa.Column("source_version", sa.Text()),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("id", name="ck_index_state_single_row"),
    )
    op.execute("INSERT INTO index_state DEFAULT VALUES")


def downgrade() -> None:
    op.drop_table("index_state")
    op.drop_table("chunks")
    op.drop_table("qa_entries")
    op.drop_table("products")
    op.execute("DROP TYPE chunk_source_type")
    op.execute("DROP TYPE qa_status")
