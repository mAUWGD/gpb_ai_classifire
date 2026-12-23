-- Метаданные вложений сохраняются в сообщении и передаются агенту (кейс: «смысл во вложении»).
BEGIN;
ALTER TABLE messages ADD COLUMN attachments_meta jsonb NOT NULL DEFAULT '[]'::jsonb;
COMMIT;
