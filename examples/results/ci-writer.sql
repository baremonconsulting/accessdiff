-- Run once as ACCOUNTADMIN in the approved synthetic reference lab.
-- Substitute the canonical account and the exact immutable GitHub subject.
USE SECONDARY ROLES NONE;

EXECUTE IMMEDIATE $$
DECLARE
  invalid_context EXCEPTION (-20004, 'Select the approved lab and ACCOUNTADMIN.');
  invalid_subject EXCEPTION (-20005, 'Specify the immutable reference writer subject.');
  expected_account VARCHAR DEFAULT 'EXAMPLE_ORG-EXAMPLE_ACCOUNT';
  subject VARCHAR DEFAULT 'repo:example@123456/project@789012:environment:snowflake-reference-results-writer';
  audience VARCHAR;
  statement VARCHAR;
BEGIN
  IF (COALESCE(UPPER(CURRENT_ORGANIZATION_NAME() || '-' || CURRENT_ACCOUNT_NAME()), '') <> expected_account
      OR COALESCE(CURRENT_ROLE(), '') <> 'ACCOUNTADMIN') THEN
    RAISE invalid_context;
  END IF;
  audience := LOWER(REPLACE(expected_account, '_', '-'));
  IF (audience IS NULL OR NOT REGEXP_LIKE(audience, '[a-z0-9]+(-[a-z0-9]+)+')) THEN
    RAISE invalid_context;
  END IF;
  IF (NOT REGEXP_LIKE(subject, 'repo:[a-z0-9][a-z0-9-]{0,38}@[1-9][0-9]{0,19}/[a-z0-9][a-z0-9._-]{0,99}@[1-9][0-9]{0,19}:environment:snowflake-reference-results-writer')) THEN
    RAISE invalid_subject;
  END IF;

  statement := 'CREATE USER BAREMON_ACCESS_REFERENCE_CI_WRITER
    TYPE = SERVICE
    WORKLOAD_IDENTITY = (
      TYPE = OIDC
      ISSUER = ''https://token.actions.githubusercontent.com''
      SUBJECT = ''' || subject || '''
      OIDC_AUDIENCE_LIST = (''https://' || audience || '.snowflakecomputing.com'')
    )
    DEFAULT_ROLE = ''BAREMON_ACCESS_RESULTS_WRITER''
    DEFAULT_WAREHOUSE = ''BAREMON_ACCESS_REFERENCE_WH''
    DEFAULT_NAMESPACE = ''BAREMON_ACCESS_RESULTS.REPORTING''
    DEFAULT_SECONDARY_ROLES = ()
    COMMENT = ''Baremon Access Regression reference report writer''';

  EXECUTE IMMEDIATE :statement;
  GRANT ROLE BAREMON_ACCESS_RESULTS_WRITER TO USER BAREMON_ACCESS_REFERENCE_CI_WRITER;
END;
$$;
