-- A repeated SKU means print another label, not a duplicate to discard.
INSERT INTO pick VALUES
    ('M-14', 1, 'blue-tape', NULL),
    ('M-14', 2, 'kraft-paper', 'wide roll'),
    ('M-14', 3, 'blue-tape', 'reserve'),
    ('M-15', 1, 'blue-tape', NULL);
