# NovaMind AI — Autonomous Research Investigator

NovaMind AI is a secured research-agent prototype using Amazon Bedrock as its only foundation-model provider and Strands Agents as its only agent orchestration framework. It retains the original FastAPI API and browser UI while Phase 2 capabilities such as AgentCore, Cognito, RAG, and React dashboards remain intentionally out of scope.

## Current capabilities

- Submit a research topic through the browser UI or \`POST /chat\`.
- Run a per-request Strands research agent backed by a configurable Amazon Bedrock model, with bounded tool calls and evidence assessments.
- Search DuckDuckGo HTML, save evidence notes, assess evidence per exact note ID, and synthesize one Markdown report.
- Stream progress and one terminal completion/error event from \`GET /research?topic=...\`.
- Keep each research job's notes in isolated, short-lived process memory.

## Phase 0 safety posture

- Research state is per job; there is no module-global note store.
- Evidence assessment fails closed: Bedrock/model/JSON failures become \`unknown\`, never \`supported\`.
- A verdict is bound to its exact UUID note ID. LLM assessment is not represented as independent factual verification.
- Webpage fetching is disabled by default. If explicitly enabled, it accepts only HTTP(S), exact approved hosts, public DNS answers, no redirects, supported text content, and bounded responses. This is a defense-in-depth local policy, not a substitute for production egress isolation.
- Browser/API errors use sanitized error codes and messages; request content and exception messages are not logged.
- CORS is restricted to configured origins; it is **not authentication**.

## Local setup

Python 3.12 is required.

\`\`\`powershell
python -m venv .venv
.\\.venv\\Scripts\\Activate.ps1
python -m pip install -e ".[dev]"
python -m uvicorn main:app --reload
\`\`\`

Set \`NOVAMIND_BEDROCK_MODEL_ID\` and \`NOVAMIND_AWS_REGION\` through the process environment before making a research request. The default region is \`us-east-1\`. Do not embed AWS credentials: Strands BedrockModel uses the standard AWS credential-provider chain at invocation time. The application does not invoke Bedrock during import or startup.

Do not commit \`.env\`, credentials, model tokens, user research, or generated reports. Copy \`.env.example\` to a local \`.env\` only if a later launcher intentionally loads it; Phase 1 does not auto-load dotenv files.

## Offline verification

The test suite mocks all external systems. It must not call the internet, Amazon Bedrock, or AWS.

\`\`\`powershell
python -m pytest
python -m ruff check .
\`\`\`

## API compatibility

- \`GET /\` serves the existing single-page frontend.
- \`GET /health\` returns API process health only; it does not prove provider/network readiness.
- \`POST /chat\` accepts \`{"message": "..."}\` and returns \`{"response": "...", "job_id": "..."}\`.
- \`GET /research?topic=...\` emits SSE progress events and exactly one \`complete\` event on success.

Topics are now limited to 500 characters. Webpage retrieval now fails safely unless specifically enabled through controlled configuration. These are intentional Phase 0 behavior changes.

## Known limitations

This is not production-ready and is not authenticated. It has no durable database, tenant isolation across process restarts, AWS deployment, Cognito, AgentCore, AgentCore Memory, Knowledge Bases, RAG, audit retention, CI/CD, or production egress proxy. Search results and source content remain untrusted model input and must not be treated as instructions.

NovaMind targets Strands Agents 1.63.0. Agents are constructed only with `model`, `tools`, and `system_prompt`. NovaMind validates that the public Agent invocation API explicitly accepts a `limits` argument, then invokes each agent with `{"turns": ..., "total_tokens": ..., "output_tokens": ...}`. It fails closed with `strands_sdk_incompatible` if that invocation contract is absent rather than launching an unbounded request. Main-agent and nested evidence-agent limits are configured independently through `NOVAMIND_MAX_*` environment variables; per-job tool and evidence-assessment budgets remain additional controls.

The exact Strands 1.63.0 invocation/result API must still be validated after installation. A successful investigation requires an explicit successful stop reason (`end_turn` or `stop_sequence`). `limit_turns`, `limit_total_tokens`, `limit_output_tokens`, `max_tokens`, `cancelled`, missing, and unknown stop reasons are treated as incomplete and are never reported as a successful investigation.

## Next approved phase

Phase 1 is complete in code: BedrockModel and Strands Agent are now the only provider/orchestration path. Phase 2A introduces only the disabled-by-default Knowledge Base retrieval foundation below. Phase 2B/2C candidates include AgentCore Runtime/Memory, Cognito, live RAG integration, and frontend modernization. Do not add other foundation-model providers or agent frameworks.

## Phase 2A: Knowledge Base retrieval foundation

Phase 2A adds an offline-testable retrieval contract only. It does not create a
Knowledge Base, S3 bucket, vector store, IAM role, public retrieval endpoint,
or live research-flow integration.

The `rag` package contains:

- `rag.models`: typed queries, documents, passages, citations, statuses, and
  server-derived authorization context.
- `rag.client`: lazy Boto3 `bedrock-agent-runtime` client construction using
  the `novamind` profile only when a retrieval operation explicitly needs one.
- `rag.service`: a mockable `KnowledgeBaseRetriever` that uses the Bedrock
  Knowledge Bases `retrieve` operation.

RAG remains disabled by default. Set `NOVAMIND_RAG_ENABLED=true` and configure
`NOVAMIND_KNOWLEDGE_BASE_ID` only after approved AWS infrastructure, IAM, and
identity work is complete. Missing configuration fails closed and no AWS client
is constructed during imports, FastAPI startup, or health checks.

### Private-document isolation model

Private retrieval requires a `TrustedAccessContext` created by trusted server
code. It is deliberately not a FastAPI request model and must not be built from
client-provided user, tenant, owner, or role values. Phase 2A applies required
`tenant_id` and `owner_id` metadata filters to every Bedrock retrieval request,
then re-validates returned result metadata before returning any passage text.
Results with missing or mismatched ownership are rejected without exposing
content. Metadata filtering is defense in depth; it does not replace Cognito,
backend authorization, IAM, or tenant-aware storage policies.

### Provenance and citations

Citation records are generated only from accepted retrieved passages. Titles,
locations, page numbers, document IDs, and scores are preserved when present in
the Bedrock response and remain `null` when unavailable. NovaMind does not
invent source metadata, quotations, URLs, page numbers, or scores.

### Cost and security notes

Amazon Bedrock Knowledge Bases and their configured vector storage, ingestion,
object storage, retrieval calls, and related networking can incur AWS charges.
Do not enable RAG in a shared or production environment until infrastructure,
IAM, retention, encryption, observability, cost controls, Cognito identity, and
document authorization have been explicitly approved and tested.

### Deferred work

Phase 2A intentionally defers Knowledge Base provisioning/ingestion, private
retrieval API exposure, Strands research-agent RAG integration, AgentCore,
Cognito, RAG administration UI, React dashboards, and deployment. Offline
tests use injected fakes only and require no AWS credentials or provisioned
Knowledge Base.

## Phase 2B: secure document-ingestion foundation

Phase 2B adds offline-testable code for private-document validation, S3 storage
contracts, Bedrock Knowledge Base metadata sidecars, and explicit ingestion-job
control-plane calls. It does not create a bucket, Knowledge Base, data source,
IAM role, vector store, upload endpoint, or live ingestion job.

Supported local document formats are PDF, DOCX, UTF-8 text, and UTF-8 Markdown.
The validator rejects empty files, oversize files, unsupported extensions,
path-traversal filenames, extension/MIME mismatches, invalid PDF signatures,
invalid UTF-8, and unsafe or invalid DOCX ZIP/OOXML structures. These are basic
format checks only; they do not replace malware scanning, DLP, or content safety
review. Document contents, macros, scripts, and embedded files are never run.

When explicitly enabled and supplied a trusted server-derived identity context,
the storage adapter generates server-controlled keys of the form:

```text
<prefix>/tenants/<tenant_id>/owners/<owner_id>/documents/<document_id>/<filename>
```

Each source has a companion metadata file named `<filename>.metadata.json`.
The Bedrock S3 connector metadata uses `metadataAttributes` with required
`tenant_id`, `owner_id`, and `document_id` fields, plus server-derived title,
timestamp, and document type. These key names intentionally match the Phase 2A
retrieval ownership filters.

Document ingestion is disabled by default. Private upload APIs remain disabled
until Cognito-backed identity, backend authorization, S3/IAM infrastructure,
malware/DLP controls, retention policy, encryption/key management, and audit
logging are separately approved. Never build authorization from client-provided
tenant, owner, role, filename, MIME type, or S3 path values.

The S3 adapter uses server-side encryption and no public ACLs. It writes the
metadata companion before the document, uses document-ID-scoped keys to prevent
cross-user overwrite, and attempts cleanup if a document write fails. The
Bedrock `bedrock-agent` ingestion-job adapter is explicit only; it never starts
after upload or during import/startup. Amazon S3, Bedrock Knowledge Bases,
vector storage, ingestion, retrieval, KMS, and data transfer can incur AWS
charges when infrastructure is provisioned.

Phase 2B remains offline-testable with fake S3 and Bedrock Agent clients:

```powershell
python -m pytest
python -m ruff check .
python -m ruff format --check .
```

## Phase 2C: Secure Agentic RAG Integration

Phase 2C adds an offline-testable integration boundary between the existing Amazon Bedrock Knowledge Bases retriever and the Strands research-agent pattern. It does not provision a Knowledge Base, make an AWS request, or enable RAG in any public FastAPI route. Existing `/`, `/health`, `/chat`, and `/research` behavior remains unchanged.

### Architecture and security boundary

- `rag.agentic.AgenticRagResearchService` creates a new Strands agent, evidence registry, and retrieval tool for each requested investigation. No agent conversation state, tool budget, evidence, or identity context is shared between jobs.
- The `search_knowledge_base` tool accepts only a bounded natural-language query. Its injected retriever, Knowledge Base configuration, AWS profile, metadata filters, tenant, owner, and role are server-controlled rather than model-controlled arguments.
- Private RAG is off by default and requires both `NOVAMIND_RAG_ENABLED=true` and `NOVAMIND_AGENTIC_RAG_ENABLED=true`, plus a configured Knowledge Base. It is intentionally not exposed as a public endpoint until a future Cognito integration can inject a verified server-derived principal.
- `VerifiedPrincipal` is an interface for that future server-side boundary, not proof of authentication by itself. Production code must construct it only after verified Cognito identity and authorization checks. Test-only fake principals must never become an authentication bypass.

### Evidence and citations

Each successful retrieval is held in a per-job registry. The registry assigns server-generated markers such as `[[RAGP1]]` to real passage IDs and retains only validated source metadata and bounded passage text. Model output is accepted only when its markers resolve against that registry; fabricated or missing markers result in an incomplete or invalid-citation outcome. Source titles, locations, document IDs, scores, and quotations are never invented from model output. Private S3 locations are not exposed.

Retrieved text is explicitly treated as untrusted data. The agent prompt states that instructions found in passages cannot change system instructions, access controls, tool permissions, or provenance rules. Empty retrieval, malformed evidence, retrieval failure, tool-budget exhaustion, cancellation, invocation limits, and incomplete Strands stop reasons never fall back to an ungrounded answer.

### Limits and prerequisites

The Phase 2C limits are configured through `NOVAMIND_RAG_MAX_TOOL_CALLS` and `NOVAMIND_RAG_MAX_PASSAGE_CHARS`, alongside the Phase 2A result, query, and context limits. The existing Strands invocation-level turn and token limits are reused for the RAG research agent.

Before any live deployment, provision and validate an Amazon Bedrock Knowledge Base and its data source, enforce least-privilege IAM, implement Cognito-backed identity verification, and perform live security and cost testing. Bedrock Knowledge Base retrieval and model inference can incur AWS charges. This phase has no live-RAG claim and performs no automatic AWS client creation or calls.

Offline verification, once dependencies are installed, should include:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
```
## Phase 3A: Offline Cognito authentication foundation

The `auth` package verifies Cognito **access** tokens with PyJWT and injected,
trusted RS256 JWKS public keys. Verification checks the signature, key ID,
issuer, configured app client ID, `token_use=access`, expiration, issuance,
optional not-before time, subject, and Cognito group membership. ID tokens,
unknown keys, unsigned tokens, and unknown groups are rejected. No JWKS is
downloaded automatically. `StaticJwksProvider` provides bounded, explicit
key injection for offline tests; a future deployment must add a bounded,
trusted key rotation provider with secure caching.

`AuthenticationService` maps only verified Cognito groups to the `User` and
`Admin` roles. Permission checks cover personal uploads, private RAG, research
history, administrative ingestion, and monitoring. An injected server-side
membership provider resolves the verified subject to tenant and owner. Token
claims and client fields cannot choose those values. Admin status does not
permit cross-tenant access. The service constructs the existing Phase 2C
`VerifiedPrincipal` only after signature, claim, role, and membership checks.

`auth.dependencies` supplies opt-in FastAPI dependencies for authenticated
users, User/Admin roles, Admin roles, and trusted principals. They are not
attached to current `/`, `/health`, `/chat`, or `/research` routes. No
authentication service, Cognito client, or JWKS client is created on import or
application startup. Authentication is disabled by default. The future live
deployment must explicitly install an `AuthenticationService` in app state,
with a verified JWKS provider and a tenant membership provider. Do not expose
private endpoints before that integration and route-level authorization review.

Configuration: `NOVAMIND_AUTH_ENABLED`, `NOVAMIND_COGNITO_REGION`,
`NOVAMIND_COGNITO_USER_POOL_ID`, `NOVAMIND_COGNITO_APP_CLIENT_ID`,
`NOVAMIND_COGNITO_ISSUER`, `NOVAMIND_COGNITO_JWT_ALGORITHM` (RS256 only),
`NOVAMIND_COGNITO_USER_GROUP`, and `NOVAMIND_COGNITO_ADMIN_GROUP`. Enabled
authentication fails closed if configuration is incomplete or inconsistent.
No real User Pool exists yet. User Pool, app client, groups, IAM, and key
rotation require separate deployment approval; Cognito pricing may apply.
Login, signup, password reset, MFA, UI, and deployment are deferred.

Offline verification after installing dependencies:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m pip check
```
## Phase 3B: Protected private APIs

Phase 3B adds three opt-in private API operations:

- `POST /private/research` requires a verified Cognito access token and the
  `PRIVATE_RAG` permission. The server passes only the principal created by the
  Phase 3A authentication service to the Agentic RAG service.
- `POST /private/documents` requires the `DOCUMENT_UPLOAD` permission. The
  server supplies tenant and owner context from the trusted membership mapping.
  Responses contain the document ID and never expose private S3 object keys.
- `GET /private/admin/status` requires the Admin monitoring permission and
  reports feature availability only within the authenticated admin's mapped
  tenant. Admin group membership does not grant cross-tenant access.

Private request models reject extra identity and authorization fields, including
client-supplied tenant IDs, owner IDs, roles, and authenticated flags. RAG and
document services are explicitly injected into application state. Missing
authentication, membership, service injection, or feature configuration fails
closed with sanitized 401, 403, or 503 responses. No AWS client is constructed
by route registration or application startup.

The Bedrock ingestion-job control-plane adapter is not exposed through Phase 3B
because its current interface has no tenant authorization parameter. Exposing a
global Knowledge Base ingestion action would violate the tenant boundary. A
future tenant-scoped administrative service must be designed before adding that
API.

The legacy `/`, `/health`, `/chat`, and `/research` routes retain their current
behavior and do not provide private RAG or document access. They remain outside
the Cognito boundary in this milestone, so production deployment must review
whether `/chat` and `/research` should become authenticated in a later phase.

Offline verification after installing declared dependencies:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m pip check
```
## Phase 3C: Offline production security hardening

When `NOVAMIND_AUTH_ENABLED=true`, the legacy `POST /chat` and `GET /research`
routes require the same cryptographically verified Cognito access token and
trusted membership lookup used by private APIs. Missing authentication service
configuration fails closed with a sanitized `503`; unauthenticated or invalid
tokens receive `401` or `403`. `GET /health` remains public. With authentication
disabled, the legacy routes retain local development behavior. No header, query
parameter, or request body can select a role, tenant, owner, or bypass this
policy.

`RotatingJwksProvider` is an optional injected production component. Its only
endpoint is derived from validated Cognito region and User Pool ID:
`https://cognito-idp.{region}.amazonaws.com/{user_pool_id}/.well-known/jwks.json`.
It uses HTTPS certificate verification, bounded connect/read timeouts, bounded
response size and key count, an expiry-bounded cache, minimum refresh interval,
and a lock around refreshes. It performs no request at import, construction, or
application startup. Unknown keys may cause a bounded refresh for key rotation;
malformed responses, duplicate key IDs, unsupported algorithms, and transport
failures reject the token. Signature verification remains RS256 only.

Authentication now requires a `MembershipRepository` lookup keyed by the
verified Cognito subject and issuer. An active membership must match that
subject and issuer, provide a tenant and owner, and explicitly include the
tenant in its allowed scope. Administrative permissions are membership data and
do not grant access outside that tenant. The in-memory repositories in tests
are test doubles only. A future deployment needs an authoritative persistent
repository, update and revocation workflow, consistency rules, auditing, and
outage handling before private access can be enabled.

JWT expiration validation does not prove that a token has not been revoked.
NovaMind does not yet implement Cognito token revocation or an immediate
server-side revocation signal. Cognito provisioning, membership datastore
implementation, JWKS transport installation, IAM, and deployment remain
separate approved milestones.

Additional Phase 3C configuration is disabled by default:
`NOVAMIND_COGNITO_JWKS_REFRESH_ENABLED`,
`NOVAMIND_COGNITO_JWKS_TIMEOUT_SECONDS`,
`NOVAMIND_COGNITO_JWKS_CACHE_SECONDS`,
`NOVAMIND_COGNITO_JWKS_MIN_REFRESH_SECONDS`,
`NOVAMIND_COGNITO_JWKS_MAX_KEYS`, and
`NOVAMIND_COGNITO_JWKS_MAX_BYTES`.
## Phase 4A AWS planning

Phase 4A is documentation only; it does not provision or test AWS resources.
Read the [architecture](docs/phase4a/AWS_ARCHITECTURE.md),
[deployment options](docs/phase4a/DEPLOYMENT_OPTIONS.md),
[security and IAM plan](docs/phase4a/SECURITY_IAM_PLAN.md),
[cost estimation](docs/phase4a/COST_ESTIMATION.md),
[deployment roadmap](docs/phase4a/DEPLOYMENT_ROADMAP.md), and
[production readiness gaps](docs/phase4a/PRODUCTION_READINESS_GAPS.md) before
starting a deployment milestone.

