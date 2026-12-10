-- Retire only the fixture objects inside the reserved, marked schema.
EXECUTE IMMEDIATE $$
DECLARE
  invalid_cleanup_target EXCEPTION (-20004, 'Cleanup requires the marked ACD-4 schema and original fixture objects.');
  schema_matches INTEGER;
  foreign_tables INTEGER;
BEGIN
  SELECT COUNT(*) INTO :schema_matches
  FROM ACCESSDIFF_ACD4.INFORMATION_SCHEMA.SCHEMATA
  WHERE SCHEMA_NAME = 'REFERENCE'
    AND SCHEMA_OWNER = 'ACCESSDIFF_ACD4_OWNER'
    AND COMMENT = 'AccessDiff ACD-4 synthetic reference schema';

  SELECT COUNT(*) INTO :foreign_tables
  FROM ACCESSDIFF_ACD4.INFORMATION_SCHEMA.TABLES
  WHERE TABLE_SCHEMA = 'REFERENCE'
    AND ((TABLE_NAME = 'TICKETS' AND COALESCE(COMMENT, '') <> 'AccessDiff ACD-4 fixture tickets')
      OR (TABLE_NAME = 'TEAM_MEMBERS' AND COALESCE(COMMENT, '') <> 'AccessDiff ACD-4 fixture membership'));

  IF (COALESCE(CURRENT_DATABASE(), '') <> 'ACCESSDIFF_ACD4'
      OR COALESCE(CURRENT_SCHEMA(), '') <> 'REFERENCE'
      OR COALESCE(CURRENT_ROLE(), '') <> 'ACCESSDIFF_ACD4_OWNER'
      OR schema_matches <> 1 OR foreign_tables <> 0) THEN
    RAISE invalid_cleanup_target;
  END IF;

  -- Drop the zero-retention synthetic table with its grants and active attachments.
  DROP TABLE IF EXISTS ACCESSDIFF_ACD4.REFERENCE.TICKETS;
  DROP ROW ACCESS POLICY IF EXISTS ACCESSDIFF_ACD4.REFERENCE.TEAM_VISIBILITY;
  DROP MASKING POLICY IF EXISTS ACCESSDIFF_ACD4.REFERENCE.CONTACT_VISIBILITY;
  DROP TABLE IF EXISTS ACCESSDIFF_ACD4.REFERENCE.TEAM_MEMBERS;
END;
$$;
