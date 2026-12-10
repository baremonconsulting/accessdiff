-- Apply this same statement to install and restore the baseline policy.
ALTER ROW ACCESS POLICY ACCESSDIFF_ACD4.REFERENCE.TEAM_VISIBILITY SET BODY ->
  EXISTS (
    SELECT 1
    FROM ACCESSDIFF_ACD4.REFERENCE.TEAM_MEMBERS AS membership
    WHERE membership.LOGIN_NAME = CURRENT_USER()
      AND membership.TEAM_ID = TICKET_TEAM
  );
