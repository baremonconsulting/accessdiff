-- Controlled regression. The data, grants, mask and test expectations remain in place.
ALTER ROW ACCESS POLICY BAREMON_ACCESS_REFERENCE.REFERENCE.TEAM_VISIBILITY SET BODY ->
  POLICY_TICKET_ID <> 'A-002'
  AND EXISTS (
    SELECT 1
    FROM BAREMON_ACCESS_REFERENCE.REFERENCE.TEAM_MEMBERS AS membership
    WHERE membership.LOGIN_NAME = CURRENT_USER()
      AND membership.TEAM_ID = TICKET_TEAM
  );
