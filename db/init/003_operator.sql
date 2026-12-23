-- Операторский контур и обратная связь: новые типы событий.
BEGIN;

ALTER TABLE events DROP CONSTRAINT events_type_check;
ALTER TABLE events ADD CONSTRAINT events_type_check CHECK (type IN (
    'message_received', 'agent_called', 'auto_resolved', 'clarify_sent',
    'routed_l2', 'escalated', 'blocked', 'operator_reply',
    'operator_action', 'status_changed', 'delivered', 'delivery_failed', 'feedback'));

COMMIT;
