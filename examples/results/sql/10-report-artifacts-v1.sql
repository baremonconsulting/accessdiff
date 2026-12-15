-- Run as the result schema owner in the selected database and schema.
-- An artifact is an immutable, validated report for an attempt or profile.
CREATE TABLE RUN_REPORT_ARTIFACTS_V1 (
  RUN_ID        VARCHAR NOT NULL,
  ATTEMPT       NUMBER(38, 0) NOT NULL,
  REPORT_SHA256 VARCHAR(64) NOT NULL,
  PLAN_SHA256   VARCHAR(64),
  REPORT        VARIANT NOT NULL
)
COMMENT = 'Baremon Access Regression v1 sanitized report artifacts';
