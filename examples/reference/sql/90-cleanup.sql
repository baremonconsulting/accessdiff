-- Retire only the fixture objects inside the reserved, marked schema.
EXECUTE IMMEDIATE $$
DECLARE
  invalid_cleanup_target EXCEPTION (-20004, 'Cleanup requires the marked reference schema and original fixture objects.');
  schema_matches INTEGER;
  foreign_tables INTEGER;
BEGIN
  SELECT COUNT(*) INTO :schema_matches
  FROM BAREMON_ACCESS_REFERENCE.INFORMATION_SCHEMA.SCHEMATA
  WHERE SCHEMA_NAME = 'REFERENCE'
    AND SCHEMA_OWNER = 'BAREMON_ACCESS_REFERENCE_OWNER'
    AND COMMENT = 'Baremon Access Regression synthetic reference schema';

  SELECT COUNT(*) INTO :foreign_tables
  FROM BAREMON_ACCESS_REFERENCE.INFORMATION_SCHEMA.TABLES
  WHERE TABLE_SCHEMA = 'REFERENCE'
    AND ((TABLE_NAME = 'TICKETS' AND COALESCE(COMMENT, '') <> 'Baremon Access Regression reference fixture tickets')
      OR (TABLE_NAME = 'TEAM_MEMBERS' AND COALESCE(COMMENT, '') <> 'Baremon Access Regression reference fixture membership'));

  IF (COALESCE(CURRENT_DATABASE(), '') <> 'BAREMON_ACCESS_REFERENCE'
      OR COALESCE(CURRENT_SCHEMA(), '') <> 'REFERENCE'
      OR COALESCE(CURRENT_ROLE(), '') <> 'BAREMON_ACCESS_REFERENCE_OWNER'
      OR schema_matches <> 1 OR foreign_tables <> 0) THEN
    RAISE invalid_cleanup_target;
  END IF;

  -- Drop the zero-retention synthetic table with its grants and active attachments.
  DROP TABLE IF EXISTS BAREMON_ACCESS_REFERENCE.REFERENCE.TICKETS;
  DROP ROW ACCESS POLICY IF EXISTS BAREMON_ACCESS_REFERENCE.REFERENCE.TEAM_VISIBILITY;
  DROP MASKING POLICY IF EXISTS BAREMON_ACCESS_REFERENCE.REFERENCE.CONTACT_VISIBILITY;
  DROP TABLE IF EXISTS BAREMON_ACCESS_REFERENCE.REFERENCE.TEAM_MEMBERS;
END;
$$;
