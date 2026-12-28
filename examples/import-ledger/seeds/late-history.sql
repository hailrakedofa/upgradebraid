INSERT INTO sources VALUES ('mail');
-- #91 was imported later but finished *before* #12. #132 was not successful.
INSERT INTO runs VALUES (8,'mail','ok',100), (12,'mail','ok',200),
                        (91,'mail','ok',50), (132,'mail','error',300);
