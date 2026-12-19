# Migrate to Baremon Access Regression

Use a fresh virtual environment and follow the
[released installation](../README.md#install-the-released-version) from
GitHub Releases. For unreleased functionality, use a separate
[development checkout](../README.md#development-checkout-unreleased). The CLI
and distribution are named `baremon-access-regression`, the Python package
is `baremon_access_regression` and the repository is
[baremonconsulting/baremon-access-regression](https://github.com/baremonconsulting/baremon-access-regression).
Update scripts and imports. Existing versioned suites, V1 and V2 report
files, and the `RESULTS_V1` and `RESULTS_V2` interfaces can still be used.

## Snowflake and GitHub names

| Previous workflow file | Current procedure |
| --- | --- |
| `acd3-live-pilot.yml` | The [automated lab](../examples/lab/README.md) verifies selected outcomes in ordinary and agent-active direct SQL sessions. |
| `acd4-reference.yml` | The automated lab verifies the fixture, policy changes and recovery. The [manual reference fixture](../examples/reference/README.md) remains available. |
| `acd8-trusted-ci.yml` | [Snowflake reference checks](trusted-snowflake-ci.md) use `snowflake-reference-checks.yml` for a prepared fixture and retain the result. |
| `lab-lifecycle.yml`, `lab-phase.yml` | **Snowflake access regression lab** calls **Check a Snowflake regression lab phase**. Their paths and job IDs are stable. |
| `acd11-custom-expectation.yml` | Retired one-time release validation. The [original workflow](https://github.com/baremonconsulting/baremon-access-regression/blob/1e5cf6bf70f9287b5a0c445f596cfc83c0e53a6c/.github/workflows/acd11-custom-expectation.yml), [run](https://github.com/baremonconsulting/baremon-access-regression/actions/runs/49793487360) and [released evidence archive](https://github.com/baremonconsulting/baremon-access-regression/releases/download/v0.1.0/baremon-access-regression-v0.1.0-evidence.zip) preserve its qualification. |
| `deploy-acd10-streamlit.yml`, `deploy_acd10_streamlit.py` | `streamlit-viewer-deployment.yml` and `deploy_streamlit_viewer.py` are maintainer-only. |
| `trusted-smoke.yml` | `approved-revision-smoke.yml` runs the offline checks on an approved maintainer revision. |

| Previous GitHub environment | Current environment |
| --- | --- |
| `acd3-service` | `snowflake-lab-reader-a-service` |
| `acd3-service-agent` | `snowflake-lab-reader-a-agent` |
| `acd4-a-service` | `snowflake-reference-reader-a-service` |
| `acd4-a-agent` | `snowflake-reference-reader-a-agent` |
| `acd4-b-service` | `snowflake-reference-reader-b-service` |
| `acd8-results-writer` | `snowflake-reference-results-writer` |
| `accessdiff-lab-owner` | `snowflake-lab-owner` |
| `accessdiff-lab-a_service` | `snowflake-lab-reader-a-service` |
| `accessdiff-lab-a_agent` | `snowflake-lab-reader-a-agent` |
| `accessdiff-lab-b_service` | `snowflake-lab-reader-b-service` |
| `accessdiff-lab-results_writer` | `snowflake-lab-results-writer` |
| `accessdiff-lab-results_viewer` | `snowflake-lab-results-viewer` |

Provision a fresh `BAREMON_ACCESS_LAB_…` namespace for the automated lab and
use `SNOWFLAKE_REGRESSION_LAB_CONFIG` for its reviewed configuration. For the
prepared reference workflow the `ACCESSDIFF_ACD4` fixture and
`ACCESSDIFF_ACD7` result store correspond to `BAREMON_ACCESS_REFERENCE` and
`BAREMON_ACCESS_RESULTS`. Use `SNOWFLAKE_REFERENCE_PROFILE_TOML` for its
environment profiles. The previous pilot objects belong to the historical
validation. Provision new objects and bindings in an isolated target.

GitHub includes the repository name, immutable IDs and the environment in
the subject. Confirm the full new subject and configured audience for each
Snowflake user, including both result roles. Run the new lifecycle in the
isolated target before cutover. Retain the baseline report, the viewer's
readback and the cleanup proof. The prepared reference check should also pass
under the new names and produce a report that its separate viewer can read.
[GitHub OIDC subject reference](https://docs.github.com/en/actions/reference/security/oidc#immutable-subject-claims) ·
[Snowflake workload identity setup](https://docs.snowflake.com/en/user-guide/workload-identity-federation)

### Maintainer Streamlit deployment

The deployment workflow retains the existing protected GitHub environment,
repository binding, approved profile fingerprint and approved source checks.
The functional secret name is `SNOWFLAKE_STREAMLIT_DEPLOY_PROFILE`.
During the environment migration, the workflow uses the historical
`ACD10_SNOWFLAKE_DEPLOY_PROFILE` secret as a compatibility mapping when
the functional secret is unset. The dispatch inputs `operation` and
`revision` retain their existing contract.

Complete the protected environment's secret-name migration and qualify
the renamed workflow before retiring the compatibility mapping. Keep
the approved deployment profile and its fingerprint binding intact.
The historical concurrency key is retained as a compatibility mapping so
the renamed workflow and its original revision share serialization.
Finish existing deployment runs before changing the workflow path.
The maintainer-only workflows, deployment helper and matching test
stay in the repository checkout.

## Historical runs

Look up original GitHub runs by their numeric run ID and confirm the run's
`head_sha` and attempt before using the evidence. Use the original commit to
inspect that version of the workflow, input revisions and artifact names.
The report key is its original `run_id` and `attempt`. Preserve those values
when importing or comparing an archived report.

| Report or query identifier | Lookup |
| --- | --- |
| `ACD3:`, `ACD4:`, `ACD5:` and `ACD8:` query tags | Match the numeric run ID, attempt and profile in the retained query history. |
| `ACD3-001`, `synthetic-acd3-reference` | The historical single-ticket pilot uses these fixture identifiers. The current example uses `PILOT-001` and `synthetic-pilot-reference`. Use the original release source for historical fixture verification. |
| `acd8-<id>` | Use the original report ID and `acd8-run-<attempt>` artifact. New prepared-fixture reports use `snowflake-reference-<id>`. |
| `lab-<id>-<phase>` and `AccessDiffLab:` | Use the original report ID and lab run metadata. New lab reports use `snowflake-regression-<id>-<phase>` and the `snowflake-regression:` query tag. |

Historical examples include the [identity pilot](https://github.com/baremonconsulting/accessdiff/actions/runs/48481015651),
[prepared fixture](https://github.com/baremonconsulting/accessdiff/actions/runs/48740156987)
and [automated lab](https://github.com/baremonconsulting/accessdiff/actions/runs/49359827011).
Use retained checksummed artifacts for reports beyond their GitHub retention
period. Finish recovery of any earlier lab run under its reviewed
configuration and source revision before switching environments.
