# CloudFormation Foundation: Phase 4B1

This directory is an offline-only contract. It contains no approved deployable
application stack. Every Phase 4B1 and Phase 4B2 template deliberately fails
CloudFormation deployment through an always-false rule.

## Structure

- `templates/`: non-deployable CloudFormation YAML scaffolding.
- `parameters/`: static parameter examples without secrets.
- `policies/`: IAM design contracts, not deployable policies.
- `preflight.py`: pure offline validation model used by automated tests.

## Phase 4B2 template inventory

- `phase4b2-cognito-nondeployable.yaml`: User Pool, web application client,
  User/Admin groups, email verification, secure password policy, short token
  settings, SRP/refresh flows, token revocation, and optional software-token
  MFA. It selects the Cognito Essentials tier for the low-cost MVP and does not
  configure Plus-only advanced threat-protection audit mode. Cognito Plus threat
  protection is an optional, separately approved feature. The template creates
  no privileged Admin user or client secret. Production MFA requirement remains
  an approval decision.
- `phase4b2-memberships-nondeployable.yaml`: DynamoDB membership-table key and
  durability design. The repository key is `pk=ISSUER#<issuer>` and
  `sk=SUBJECT#<verified-sub>`, matching `MembershipRepository.resolve(subject,
  issuer)`. Item fields include trusted tenant/owner identity, active/revoked
  status, authorized tenant scope, and administrative permissions.
- `phase4b2-documents-nondeployable.yaml`: private versioned document bucket
  design with Block Public Access, bucket-owner-enforced ownership, SSE-S3,
  HTTPS-only deny policy, and trusted tenant/owner/document metadata contract.
- `phase4b2-iam-nondeployable.yaml`: future API Lambda least-privilege design
  for CloudWatch logging, issuer/subject membership reads, and project document
  object operations. Bedrock, Knowledge Base retrieval, and ingestion policy
  details remain deferred until their action/resource scoping is reviewed.

## Phase 4B3 template inventory

- `phase4b3-s3vectors-nondeployable.yaml`: design scaffolding for
  `AWS::S3Vectors::VectorBucket` and `AWS::S3Vectors::Index`. It deliberately
  omits index properties whose schema, embedding compatibility, metadata limits,
  encryption choices, and service support have not been verified offline.
- `phase4b3-knowledgebase-nondeployable.yaml`: design scaffolding for an
  `AWS::Bedrock::KnowledgeBase`, S3 `AWS::Bedrock::DataSource`, and a Bedrock
  service role with no attached runtime permissions. The intended design is a
  VECTOR Knowledge Base backed by evaluated S3 Vectors storage.

Read [Phase 4B3 Knowledge Base design](policies/PHASE4B3_KNOWLEDGE_BASE_DESIGN.md)
for tenant metadata, ingestion, IAM, deletion, cost, and compatibility blockers.

## Phase 4B4 template inventory

- `phase4b4-backend-nondeployable.yaml`: Python 3.12 Lambda, role, and scoped
  log-group contracts. A FastAPI Lambda adapter, handler, package, measured
  timeout/memory, reserved concurrency, and runtime permissions are unresolved.
- `phase4b4-httpapi-nondeployable.yaml`: HTTP API, Lambda proxy, JWT authorizer,
  public-health, and protected-route contract. HTTP API is buffered and bounded
  to 30-second integrations; it is not a response-streaming solution.
- `phase4b4-frontend-nondeployable.yaml`: separate private frontend bucket,
  CloudFront OAC, HTTPS, SPA, cache, and security-header contracts. No frontend
  production build or distribution configuration exists.
- `phase4b4-observability-nondeployable.yaml`: finite log retention, API/Lambda
  alarms, Bedrock telemetry, cost-alarm, and sensitive-data redaction contracts.

Read [Phase 4B4 backend and frontend design](policies/PHASE4B4_BACKEND_FRONTEND_DESIGN.md)
for dependencies, IAM boundaries, monitoring, cost risk, rollback, and teardown.

## Naming contract

`ProjectPrefix` is exactly `novamind-aiagent`. Future resource names use
`novamind-aiagent-<resource>-<environment>`, subject to each AWS service's
allowed characters, length, case, and uniqueness rules. Do not reuse or modify
NovaMind Customer Resolution Platform resources.

Required parameters are `ProjectPrefix`, `Environment`, `AWSRegion`,
`AWSAccountId`, `DeploymentApproval`, and `AuthenticationEnabled`. The supplied
development example has authentication disabled because it is non-deployable.
Any production deployment containing sensitive routes must set authentication
enabled and provide real Cognito/JWKS/membership integration. The S3 bucket name
adds account ID for global uniqueness; resource-specific naming limits always
override the general naming pattern.

These parameters are design inputs only. They do not prove the selected profile,
actual AWS account, actual region, authentication runtime state, or approval.
Every Phase 4B2 template remains blocked by an always-failing rule. Before any
future removal of that rule, a separately approved live preflight must verify
profile `novamind`, account `357001292388`, region `us-east-1`, authentication
enabled configuration, explicit cost approval, and project isolation.

## Offline preflight

`scripts/Test-DeploymentPreflight.ps1` defaults to read-only static validation.
It checks expected project prefix, environment, profile, region, account value,
legacy resource references, authentication for production, and billable-resource
approval. It contains no AWS CLI, SDK, network, deployment, update, or delete
operation. Offline checks do not prove caller identity. A future, separately
approved live preflight must verify STS caller identity, profile, region, and
account before any mutation.

## Future order and gates

Follow the Phase 4A roadmap: offline preflight, IAM review, minimal foundations,
Cognito/membership persistence, private documents, Knowledge Base/vector store,
backend runtime, frontend, controlled tests, then teardown evidence. Each
billable stage requires explicit approval, rollback instructions, cost evidence,
and project-tagged resource inventory.

Future rollout must first validate CloudFormation support, Cognito MFA policy,
DynamoDB item schema and revocation workflow, S3 retention/lifecycle policy,
KMS decision, IAM actions/resource scoping, Bedrock Knowledge Base integration,
and cost categories for Cognito, DynamoDB, S3, KMS, CloudWatch, Bedrock, and
vector infrastructure. Retain production state only through an approved
retention/deletion plan; use stack and resource inventory evidence for rollback
and teardown.

## Retention and teardown safeguards

S3 versioning and `Retain` protect against accidental loss but preserve object
versions and delete markers after logical deletion. Approved cleanup must remove
all document versions, delete markers, companion metadata, application records,
and indexed/vector content, then verify retrieval absence. DynamoDB `Retain` and
PITR preserve membership history and add backup/storage cost; define active,
revoked, and retention states before launch. Stack deletion must not be treated
as data deletion. Teardown sequence requires a tagged-resource inventory,
approved retention decision, vector/Knowledge Base synchronization evidence, and
post-cleanup cost review.

## Phase 4B non-deployable inventory

Every Phase 4B1 through Phase 4B4 template deliberately fails CloudFormation
deployment through an always-false rule. Phase 4B1 defines offline preflight and
safety foundations; Phase 4B2 defines authentication, membership, document-storage,
and IAM review contracts; Phase 4B3 defines S3 Vectors and Bedrock Knowledge Base
review contracts; and Phase 4B4 defines backend, HTTP API, frontend delivery, and
observability review contracts. All remain intentionally non-deployable until
separately approved implementation and deployment work.
