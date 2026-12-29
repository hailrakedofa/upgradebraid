-- This release introduces two lookup indexes. The shortcut and full upgrade end with identical DDL.
CREATE INDEX IF NOT EXISTS delivery_by_state ON delivery(state);
CREATE INDEX delivery_by_worker ON delivery(worker);
-- Wrong: a missing worker denotes an unreserved parcel, not a default reservation.
UPDATE delivery SET worker = 'default-worker' WHERE worker IS NULL;
