-- Seed both tables once, before attaching policies and granting read access.
EXECUTE IMMEDIATE $$
DECLARE
  invalid_seed_target EXCEPTION (-20004, 'Seed a clean ACD-4 fixture as its owner.');
  members INTEGER;
  tickets INTEGER;
BEGIN
  BEGIN TRANSACTION;
  SELECT COUNT(*) INTO :members FROM ACCESSDIFF_ACD4.REFERENCE.TEAM_MEMBERS;
  SELECT COUNT(*) INTO :tickets FROM ACCESSDIFF_ACD4.REFERENCE.TICKETS;
  IF (COALESCE(CURRENT_DATABASE(), '') <> 'ACCESSDIFF_ACD4'
      OR COALESCE(CURRENT_SCHEMA(), '') <> 'REFERENCE'
      OR COALESCE(CURRENT_ROLE(), '') <> 'ACCESSDIFF_ACD4_OWNER'
      OR members <> 0 OR tickets <> 0) THEN
    RAISE invalid_seed_target;
  END IF;

  INSERT INTO ACCESSDIFF_ACD4.REFERENCE.TEAM_MEMBERS (LOGIN_NAME, TEAM_ID)
  VALUES ('ACCESSDIFF_ACD4_A_SERVICE', 'A'),
         ('ACCESSDIFF_ACD4_A_AGENT', 'A'),
         ('ACCESSDIFF_ACD4_B_SERVICE', 'B');

  INSERT INTO ACCESSDIFF_ACD4.REFERENCE.TICKETS (TICKET_ID, TEAM_ID, CONTACT_VALUE)
  VALUES ('A-001', 'A', 'synthetic-a-one'),
         ('A-002', 'A', 'synthetic-a-two'),
         ('B-001', 'B', 'synthetic-b-one'),
         ('B-002', 'B', 'synthetic-b-two');

  COMMIT;
EXCEPTION
  WHEN OTHER THEN
    ROLLBACK;
    RAISE;
END;
$$;
