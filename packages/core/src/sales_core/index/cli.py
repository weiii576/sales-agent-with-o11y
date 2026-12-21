import argparse
import time

from sales_core.db.engine import make_engine
from sales_core.index.embeddings import DeepInfraEmbedder
from sales_core.index.sync import sync_index
from sales_core.settings import Settings


def main() -> None:
    parser = argparse.ArgumentParser(description="Bring the index in line with kb/ and qa_entries")
    parser.add_argument(
        "--doc", action="append", dest="doc_ids", help="limit the sync to this doc_id, repeatable"
    )
    arguments = parser.parse_args()

    settings = Settings()
    if settings.deepinfra_api_key is None:
        raise SystemExit("DEEPINFRA_API_KEY is not set")
    embedder = DeepInfraEmbedder(
        settings.deepinfra_api_key.get_secret_value(), settings.embedding_model
    )
    started = time.perf_counter()
    result = sync_index(
        make_engine(settings),
        embedder,
        settings.kb_dir,
        source_version=settings.app_version,
        only_doc_ids=arguments.doc_ids,
    )
    print(
        f"index_version={result.index_version} added={result.added} removed={result.removed} "
        f"kept={result.kept} seconds={time.perf_counter() - started:.1f}"
    )


if __name__ == "__main__":
    main()
