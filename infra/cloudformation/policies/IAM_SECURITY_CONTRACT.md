# Phase 4B1 IAM Security Contract

This is a policy-design artifact, not an IAM policy and not a validation claim.
No role or policy exists as a result of Phase 4B1.

## Deployment role

Trust only an approved CI/CD identity or tightly controlled human deployment
role. Future permissions must be limited to approved, tagged
`novamind-aiagent-*` CloudFormation stacks and their reviewed resource types.
Separate `iam:PassRole` from broad IAM administration. Never permit modification
of NovaMind Customer Resolution Platform resources.

## API runtime role

Future API Lambda permissions require resource-scoped Bedrock model invocation,
retrieval on one approved Knowledge Base, private document-prefix access,
membership/job-table access, and its own CloudWatch Logs streams. It must not
administer IAM, Cognito, KMS, S3 bucket policies, arbitrary Knowledge Bases, or
other project resources.

## Cognito integration boundary

The API verifies Cognito access tokens through JWKS and does not need Cognito
administrative IAM permissions for ordinary request authentication. User Pool
administration, group changes, user lifecycle operations, and privileged admin
creation remain deployment or controlled-operations concerns, never runtime API
permissions. The User and Admin groups remain inputs to the application RBAC
layer; issuer-and-subject membership data remains the tenant authority.

## Future specialized roles

- Research worker: bounded model/retrieval/job operations only.
- Knowledge Base service role: read-only access to its approved document prefix
  and vector backing store permissions documented by Bedrock.
- Controlled ingestion role: start/status ingestion only for the named Knowledge
  Base and data source, plus approved audit/job state.
- CloudFront OAC: `s3:GetObject` only for the static-site bucket prefix.

Validate every action's resource-level and condition-key support against the
[AWS Service Authorization Reference](https://docs.aws.amazon.com/service-authorization/latest/reference/reference_policies_actions-resources-contextkeys.html)
before authoring deployable policies. Use scoped ARN patterns where supported;
where a service action requires `*`, document why, obtain review approval, and
bound access with conditions only where AWS documents them.

## Phase 4B2 resource boundaries

The current design scopes membership reads to the project membership-table ARN,
document object operations to the project bucket's tenant/owner object prefix,
and log writes to the assigned API log group. It does not grant `logs:CreateLogGroup`,
S3 bucket administration, IAM administration, arbitrary Bedrock invocation,
Knowledge Base retrieval, or ingestion actions. Bedrock and ingestion policies
remain intentionally absent until the Knowledge Base, data source, supported
action-resource model, and tenant controls are reviewed.

## Shared runtime role and tenant boundaries

The proposed Lambda role can address multiple tenant and owner paths within the
single project document bucket. IAM object-prefix scope isolates NovaMind AI
Agent from unrelated buckets and Customer Resolution Platform resources, but it
does not by itself distinguish one project tenant from another. FastAPI must
continue to enforce verified issuer/subject membership, tenant scope, owner,
document metadata, exact-match retrieval filters, and response-side validation.
Do not add an unverified session-tag or IAM condition strategy until the runtime
identity model and AWS condition-key support are approved.

The role intentionally lacks `logs:CreateLogGroup`. A separately scoped,
project-tagged CloudWatch log group must exist before the runtime role is used,
with only CreateLogStream and PutLogEvents permission granted to the API role.
The same separation applies to future worker log groups.

`AWSRegion`, `AWSAccountId`, `AuthenticationEnabled`, and `DeploymentApproval`
template parameters are not IAM proof and cannot authorize a deployment. A
future approved live preflight must verify account/profile/region via STS before
mutation, validate authentication configuration, and record approval evidence.
