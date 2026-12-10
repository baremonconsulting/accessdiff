-- Run once as ACCOUNTADMIN in the approved synthetic lab.
USE ROLE ACCOUNTADMIN;
USE SECONDARY ROLES NONE;

EXECUTE IMMEDIATE $$
DECLARE
  invalid_context EXCEPTION (-20004, 'Select the approved lab and ACCOUNTADMIN.');
  audience VARCHAR;
  statement VARCHAR;
BEGIN
  IF (COALESCE(CURRENT_ROLE(), '') <> 'ACCOUNTADMIN') THEN
    RAISE invalid_context;
  END IF;
  audience := LOWER(REPLACE(CURRENT_ORGANIZATION_NAME() || '-' || CURRENT_ACCOUNT_NAME(), '_', '-'));
  IF (audience IS NULL OR NOT REGEXP_LIKE(audience, '[a-z0-9]+(-[a-z0-9]+)+')) THEN
    RAISE invalid_context;
  END IF;

  -- Use the same account-specific audience as the ACD-4 GitHub identities.
  statement := 'CREATE USER ACCESSDIFF_ACD8_CI_WRITER
    TYPE = SERVICE
    WORKLOAD_IDENTITY = (
      TYPE = OIDC
      ISSUER = ''https://token.actions.githubusercontent.com''
      SUBJECT = ''repo:baremonconsulting@263133107/accessdiff@1490453653:environment:acd8-results-writer''
      OIDC_AUDIENCE_LIST = (''https://' || audience || '.snowflakecomputing.com'')
    )
    DEFAULT_ROLE = ''ACCESSDIFF_ACD7_WRITER''
    DEFAULT_WAREHOUSE = ''ACCESSDIFF_ACD4_WH''
    DEFAULT_NAMESPACE = ''ACCESSDIFF_ACD7.REPORTING''
    DEFAULT_SECONDARY_ROLES = ()
    COMMENT = ''AccessDiff ACD-8 GitHub Actions report writer''';

  EXECUTE IMMEDIATE :statement;
  GRANT ROLE ACCESSDIFF_ACD7_WRITER TO USER ACCESSDIFF_ACD8_CI_WRITER;
END;
$$;
