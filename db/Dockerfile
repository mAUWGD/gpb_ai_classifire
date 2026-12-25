ARG POSTGRES_IMAGE=postgres:16
FROM ${POSTGRES_IMAGE}
COPY --chmod=644 init/*.sql /docker-entrypoint-initdb.d/
