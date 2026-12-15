-- Seed both tables once, before attaching policies and granting read access.
EXECUTE IMMEDIATE $$
DECLARE
  invalid_seed_target EXCEPTION (-20004, 'Seed a clean reference fixture as its owner.');
  members INTEGER;
  tickets INTEGER;
BEGIN
  BEGIN TRANSACTION;
  SELECT COUNT(*) INTO :members FROM BAREMON_ACCESS_REFERENCE.REFERENCE.TEAM_MEMBERS;
  SELECT COUNT(*) INTO :tickets FROM BAREMON_ACCESS_REFERENCE.REFERENCE.TICKETS;
  IF (COALESCE(CURRENT_DATABASE(), '') <> 'BAREMON_ACCESS_REFERENCE'
      OR COALESCE(CURRENT_SCHEMA(), '') <> 'REFERENCE'
      OR COALESCE(CURRENT_ROLE(), '') <> 'BAREMON_ACCESS_REFERENCE_OWNER'
      OR members <> 0 OR tickets <> 0) THEN
    RAISE invalid_seed_target;
  END IF;

  INSERT INTO BAREMON_ACCESS_REFERENCE.REFERENCE.TEAM_MEMBERS (LOGIN_NAME, TEAM_ID)
  VALUES ('BAREMON_ACCESS_REFERENCE_A_SERVICE', 'A'),
         ('BAREMON_ACCESS_REFERENCE_A_AGENT', 'A'),
         ('BAREMON_ACCESS_REFERENCE_B_SERVICE', 'B');

  INSERT INTO BAREMON_ACCESS_REFERENCE.REFERENCE.TICKETS (TICKET_ID, TEAM_ID, CONTACT_VALUE)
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
