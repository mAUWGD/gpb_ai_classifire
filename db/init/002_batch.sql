-- Пакетный прогон. Задача идентифицируется хешем файла: повторная загрузка того же файла продолжает её, а не дублирует.
BEGIN;

CREATE TABLE batch_jobs (
    job_id     text PRIMARY KEY,
    filename   text NOT NULL,
    total      integer NOT NULL CHECK (total >= 0),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE batch_items (
    job_id     text NOT NULL REFERENCES batch_jobs (job_id),
    source_id  text NOT NULL,
    request_id text NOT NULL UNIQUE REFERENCES requests (request_id),
    line_no    integer NOT NULL,
    PRIMARY KEY (job_id, source_id)
);

COMMIT;
