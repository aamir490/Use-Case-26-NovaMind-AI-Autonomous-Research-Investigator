# Phase 4B3 Knowledge Base and S3 Vectors Design

## Status and resource dependencies

This is a design-only contract. The Phase 4B3 templates are marked **NOT
APPROVED FOR AWS DEPLOYMENT** and contain always-failing rules. No vector bucket,
index, Knowledge Base, data source, service role, source object, or ingestion
job exists.

The intended dependency order is: authenticated upload; application validation;
server-issued document ID; trusted metadata; private S3 source object; companion
metadata file if required by the selected Bedrock S3 data source; explicit
ingestion job; completion tracking; authorized retrieval; deletion and vector
cleanup verification. The existing application implements offline contracts for
these stages but does not provision or connect them.

## S3 Vectors design

The future vector bucket follows the resource-specific form
`novamind-aiagent-vectors-<environment>-<account-id>`; the index follows
`novamind-aiagent-rag-<environment>`. CloudFormation resource types are named
in the scaffold, but index properties are intentionally omitted. Do not select
embedding dimensions, data type, distance metric, encryption configuration, or
metadata properties until current S3 Vectors CloudFormation and Bedrock
Knowledge Bases compatibility is verified in `us-east-1`.

S3 metadata sidecar limits and S3 Vectors per-vector metadata limits are
different controls. The S3 data-source sidecar contains document metadata for
ingestion. Vector metadata is a smaller per-vector storage/filtering contract.
Do not copy a sidecar-size assumption into vector metadata. Confirm current
limits, filterable/non-filterable declarations, supported filter operators,
storage/query pricing, and deletion behavior from current AWS documentation.

Tenant isolation uses only trusted exact-match metadata values: `tenant_id`,
`owner_id`, server-issued `document_id`, and authorized document status. It
does not rely on prefix, substring, range, list, or composite filters unless
the selected Knowledge Base and vector-store integration documents support them.
A shared Knowledge Base never grants tenant authorization by itself.
Offline and future integrated tests must reject cross-tenant and cross-owner
metadata before any evidence reaches the agent.

## Knowledge Base and embedding model decision

The intended Knowledge Base type is `VECTOR`, with S3 Vectors as an evaluated
storage design. The embedding model remains intentionally unresolved. It must
be an explicitly reviewed Amazon Bedrock embedding model only after confirming
model ARN, vector dimension, regional availability, Knowledge Base/S3 Vectors
index compatibility, quota, and current price. No model is selected solely by
name, and no dimension is guessed in CloudFormation.

The future Knowledge Base service role trusts the documented Bedrock service
principal but receives no source S3, embedding invocation, S3 Vectors, or
ingestion permissions in Phase 4B3. Before attachment, validate current service
authorization references for exact actions, resource ARN forms, and supported
condition keys. Separate Knowledge Base administration from API runtime
retrieval and controlled ingestion permissions.

The intended least-privilege separation is: a Knowledge Base service role reads
only the approved source S3 prefix, invokes only the reviewed embedding model,
and accesses only the approved vector bucket/index; a controlled ingestion role
starts and observes ingestion only for the approved Knowledge Base/data source;
and an API retrieval role retrieves only from the approved Knowledge Base. None
of these future roles may administer the Knowledge Base, access unrelated S3
prefixes, invoke arbitrary Bedrock models, or substitute for application tenant
and owner checks. Exact IAM action names, ARN patterns, and condition-key
support remain an AWS validation blocker.

## Metadata, authorization, and retrieval behavior

The service generates metadata from verified membership and document workflow,
not from browser values. A document is retrievable only when status is authorized
and ingestion completion is recorded. Reject missing, malformed, mismatched, or
unauthorized metadata. The required outcomes are:

- Tenant or owner mismatch: reject the result and log only sanitized audit data.
- Unauthorized, pending, failed, or deleted document: exclude from retrieval.
- Revoked membership: deny retrieval before the Knowledge Base call.
- Returned passage mismatch: reject after response-side tenant/owner validation.

Citation records remain tied to real returned passage IDs and source metadata.
Do not construct citations from model text.

## Ingestion and deletion

The future flow is: protected upload; bounded content validation; document ID;
trusted S3 object and sidecar; explicit controlled ingestion; status tracking;
retrieval release only after success. Failed or pending ingestion has no private
RAG availability. Deletion marks the record unavailable, prevents new retrieval,
removes source and sidecar under approved retention policy, synchronizes the
Knowledge Base/index, then verifies that retrieval is absent. Do not assume S3
source deletion alone removes vectors.

## Cost and validation blockers

Validate storage, query, ingestion, embedding, retrieval, backup, log, and
teardown costs before approval. The open blockers are current resource schemas,
model/index compatibility, metadata limits, filter support, IAM action/resource
scoping, regional service availability, controlled ingestion behavior, deletion
semantics, and measured tenant-isolation tests.
## Service-role trust policy

The review-only service-role trust policy restricts `bedrock.amazonaws.com` by
the expected source account and regional Knowledge Base ARN pattern. The pattern
avoids a circular dependency on the future Knowledge Base logical resource.
Before deployment, replace the broad Knowledge Base pattern with the exact
approved Knowledge Base ARN where the final dependency design permits it, then
validate current Bedrock trust-policy guidance. `AWSAccountId` remains a design
input; approved live preflight must independently verify account and region.

## Metadata sidecar and vector contract

For each source file, use the exact pair:

```text
tenants/<tenant_id>/owners/<owner_id>/documents/<document_id>/<filename>
tenants/<tenant_id>/owners/<owner_id>/documents/<document_id>/<filename>.metadata.json
```

The sidecar uses a server-generated `metadataAttributes` object:

```json
{
  "metadataAttributes": {
    "tenant_id": "trusted-tenant-id",
    "owner_id": "trusted-owner-id",
    "document_id": "server-issued-document-id",
    "document_status": "authorized"
  }
}
```

All values are server-controlled. The intended supported metadata types are
string, number, boolean, and string-list values, subject to current Bedrock S3
data-source validation. Keep the source metadata sidecar at or below the 10 KB
limit. This differs from the smaller S3 Vectors custom per-vector metadata
budget of 1 KB and the 35-key Knowledge Base metadata limit; validate current
service documentation before deployment.

`AMAZON_BEDROCK_TEXT` and `AMAZON_BEDROCK_METADATA` are non-filterable vector
metadata. `tenant_id`, `owner_id`, `document_id`, and `document_status` are the
intended filterable values. Filters use exact matches only, and every returned
passage undergoes response-side tenant/owner validation. Do not treat vector
filtering as authorization.

## Retrieval authorization and status handling

Browser users never receive Bedrock Knowledge Base retrieval credentials or IAM
permissions. Backend retrieval requires verified Cognito identity and fresh
trusted membership. Runtime IAM must restrict retrieval to approved Knowledge
Base resources, and the backend validates every returned passage against the
trusted authorization context. A shared Knowledge Base independently enforces
neither tenant nor owner access.

Pending, failed, revoked, and deleted documents are unavailable for evidence.
Authoritative document-status validation happens before evidence is returned,
including while vector synchronization is pending. Membership revocation denies
retrieval before a Knowledge Base call. Deletion prevents new evidence, then
requires source, sidecar, vector, and retrieval-absence verification.
