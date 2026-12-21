FROM pgvector/pgvector:0.8.2-pg17 AS build
ARG PG_BIGM_VERSION=1.2-20250903
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential ca-certificates curl libicu-dev postgresql-server-dev-17 \
 && curl -fsSL "https://github.com/pgbigm/pg_bigm/archive/refs/tags/v${PG_BIGM_VERSION}.tar.gz" | tar xz -C /tmp \
 && make -C "/tmp/pg_bigm-${PG_BIGM_VERSION}" USE_PGXS=1 \
 && make -C "/tmp/pg_bigm-${PG_BIGM_VERSION}" USE_PGXS=1 install

FROM pgvector/pgvector:0.8.2-pg17
COPY --from=build /usr/lib/postgresql/17/lib/pg_bigm.so /usr/lib/postgresql/17/lib/
COPY --from=build /usr/share/postgresql/17/extension/pg_bigm* /usr/share/postgresql/17/extension/
