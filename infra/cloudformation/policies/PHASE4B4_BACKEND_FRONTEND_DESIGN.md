# Phase 4B4 Backend, API, Frontend, and Observability Design

## Status and dependency order

All Phase 4B4 templates are **NOT APPROVED FOR AWS DEPLOYMENT** and contain
always-failing rules. They do not contain Lambda code, a FastAPI adapter, a
deployment package, an API endpoint, a public Function URL, a frontend build,
or a CloudFront distribution configuration.

Future order: validate packaging and adapter; pre-create finite-retention log
groups; approve runtime IAM; deploy Lambda; validate protected API integration;
build and validate the frontend; configure private frontend bucket and OAC;
configure CloudFront and custom domain only after HTTPS/DNS review; then run
synthetic tenant tests, alarms, rollback, and teardown evidence.

## Lambda contract

The intended runtime is Python 3.12. The existing FastAPI application needs a
reviewed FastAPI-to-Lambda adapter and a tested handler/package artifact; neither
exists. Memory, timeout, reserved concurrency, ephemeral storage, cold-start
behavior, dependency/package size, Strands initialization, Bedrock latency, and
cost require measurement before setting deployable values. Authentication must
be enabled for sensitive endpoint deployments. Environment configuration must
contain no credentials and obtain sensitive values only through an approved
configuration/secrets design.

No Lambda Function URL is permitted. The API Lambda role must be separate from
deployment and worker roles. Future permissions are limited to approved Bedrock
model ARNs, approved Knowledge Base retrieval, issuer/subject membership reads,
project document prefixes, and scoped log streams after current AWS action and
condition support is verified. It must not receive AdministratorAccess, Cognito
administration, arbitrary model invocation, unrelated S3 access, or cross-project
permissions.

## HTTP API contract

API Gateway HTTP API uses a future Lambda proxy integration. `GET /health` is
the only intended public route. `/private/*`, `POST /chat`, and `GET /research`
require verified access-token and membership validation when authentication is
enabled. A Cognito JWT authorizer may reject invalid tokens at the perimeter;
FastAPI retains existing cryptographic checks and membership authorization.

HTTP API is buffered and has a 30-second integration timeout. It is not a
native response-streaming solution. Long-running research remains an
asynchronous-job design, not a Lambda/HTTP request extension. Configure only
approved CORS origins and Authorization/Content-Type headers. Validate request
size, timeout, throttling, access logs, and error metrics after measured tests.

## Frontend delivery contract

The frontend bucket is separate from the private document bucket. It blocks all
public access and permits read access only through a reviewed CloudFront Origin
Access Control (OAC) policy scoped to the approved distribution. The bucket
policy must have no anonymous Allow statement. CloudFront must enforce HTTPS
viewer access, restrict origin access, define cache behavior for immutable assets
and dynamic entry documents, and apply reviewed response security headers.
The private frontend S3 bucket must be accessed through CloudFront Origin Access Control (OAC),
with a restrictive bucket policy scoped to the approved CloudFront distribution.
Confirm a real React production build and SPA fallback/error routing before
distribution properties are written. No public S3 URL is an acceptable frontend
delivery path.

## Observability and cost

Pre-create project-scoped log groups with a finite approved retention period.
Monitor API errors, Lambda errors, throttles, duration, concurrency, Bedrock
token/invocation telemetry where available, Knowledge Base failures, and budget
alerts. Never log JWTs, document content, private object keys, credentials, or
tenant secrets. Alert thresholds and notification targets require measured
baselines. Cost risks include Lambda duration/memory/concurrency, HTTP API
requests, CloudFront transfer, logs/metrics/alarms, Bedrock tokens, Knowledge
Base retrieval, and asynchronous worker infrastructure if introduced.

## Rollback and teardown

Rollback starts by disabling traffic before removing API/Lambda versions or
CloudFront configuration. Preserve only approved logs and data. Teardown needs a
tagged resource inventory, CloudFront disablement period, retained S3 version
review, document/vector deletion workflow, alarm cleanup, and billing evidence.
Stack deletion is not proof that retained data, log groups, versions, indexes,
or costs are gone.

## Phase 4B4 final review requirements

Only explicitly approved `GET /health` is public. `/private/*`, `POST /chat`,
`GET /research`, and any `$default` or catch-all route capable of reaching a private
handler must require JWT authorization and existing FastAPI token and membership
validation. Before a future authorizer is configured, approve issuer, audience/client
ID, required scopes, authorizer behavior, and error handling.
`AuthenticationEnabled=false` must never expose sensitive endpoints.

A future Lambda invocation permission is design-only: its principal is
`apigateway.amazonaws.com`, its action is `lambda:InvokeFunction`, and it must be
limited to the approved API execution ARN and source account where supported. Do not
allow unrestricted or cross-account API Gateway invocation. FastAPI membership
validation remains mandatory after perimeter authorization.

Use an S3 REST origin compatible with CloudFront OAC, never an S3 website endpoint.
The restrictive bucket policy must grant only the approved CloudFront distribution
access. Block Public Access remains enabled; anonymous S3 access is never allowed.
SPA fallback must serve frontend routes only and must not mask API authentication
failures. Authenticated API responses must not receive public or inappropriate
CloudFront caching behavior.

The future backend Lambda stack is the sole owner of
`/aws/lambda/novamind-aiagent-api-<environment>`. Observability resources must
reference that log group and must not recreate it. Select finite retention and
encryption treatment through approved operations policy before deployment.
