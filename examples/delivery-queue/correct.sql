-- This release changes lookup indexes, not the meaning of an unreserved delivery.
CREATE INDEX IF NOT EXISTS delivery_by_state ON delivery(state);
CREATE INDEX delivery_by_worker ON delivery(worker);
