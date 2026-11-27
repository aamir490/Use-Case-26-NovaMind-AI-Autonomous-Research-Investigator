<div align="center">

# 🚀 How NovaMind AI Works

### AWS-Powered Autonomous Research Investigator

**Business problem • System design • Agentic RAG • Security • LLMOps • Engineering lifecycle**

![AWS](https://img.shields.io/badge/AWS-Cloud-FF9900?logo=amazonwebservices&logoColor=white)
![AgentCore](https://img.shields.io/badge/Bedrock-AgentCore-7357C7)
![Strands](https://img.shields.io/badge/Agent-Strands_SDK-2563EB)
![RAG](https://img.shields.io/badge/RAG-Private_Documents-16803C)
![Python](https://img.shields.io/badge/Python-Backend-3776AB?logo=python&logoColor=white)

**Built By Aamir** · [Project README](README.md)

</div>

> **Study guide:** This document explains the final, previously deployed NovaMind AI portfolio application. Read it from beginning to end before studying individual source files. The AWS environment was decommissioned after validation on 27 November 2026. The guide describes that historical deployment, not a currently running service.

## 📑 Contents

1. [What we built and why](#1-what-we-built-and-why)
2. [Who can use NovaMind](#2-who-can-use-novamind)
3. [Architecture and AWS service responsibilities](#3-architecture-and-aws-service-responsibilities)
4. [How we built the application](#4-how-we-built-the-application)
5. [Authentication and authorization](#5-authentication-and-authorization)
6. [Document upload and indexing](#6-document-upload-and-indexing)
7. [How Agentic RAG works](#7-how-agentic-rag-works)
8. [A complete research request walkthrough](#8-a-complete-research-request-walkthrough)
9. [Security and document deletion](#9-security-and-document-deletion)
10. [LLMOps and observability](#10-llmops-and-observability)
11. [Source code and API map](#11-source-code-and-api-map)
12. [Deployment, testing and recovery](#12-deployment-testing-and-recovery)
13. [Limitations and future improvements](#13-limitations-and-future-improvements)
14. [Interview preparation](#14-interview-preparation)
15. [Learning roadmap and references](#15-learning-roadmap-and-references)

---

## 1. What we built and why

NovaMind AI is a private-document research application. An authenticated user can upload a document, ask a natural-language question about it, and receive an answer supported by evidence retrieved from authorized sources. A separate administrator workspace displays operational measurements.

### The business problem

Imagine an engineering team has hundreds of manuals, design specifications, meeting notes and technical reports. Someone asks: “What was the acceptance target for the latest equipment test?” A person may have to open several files, locate the right table, check the revision and compare values manually. A generic chatbot may not have those private documents, may mix information from different sources, or may provide a plausible but unsupported answer.

NovaMind addresses the workflow by connecting a language model to a searchable, access-controlled document collection. It does not train a new foundation model. It retrieves relevant text at request time and uses that text to produce a report.

| Problem | NovaMind design response | Boundary |
|---|---|---|
| Time spent searching files | Natural-language research over indexed documents | No measured business time-saving claim |
| Unsupported answers | Retrieved evidence and citations | Citations and prompts do not guarantee factual correctness |
| Mixing documents | Explicit filename scoping and document eligibility checks | Broad questions can still retrieve irrelevant authorized evidence |
| Confidential content | Identity, membership and ownership checks | Not a formal security certification |
| Operational blind spots | CloudWatch-backed admin metrics | Not a complete production monitoring or incident-response system |
| Repeated manual infrastructure setup | CloudFormation templates and versioned deployment artifacts | A fresh-account restoration has not been tested |

**One-sentence explanation:** NovaMind connects authorized private documents to an AWS-hosted AI agent that retrieves evidence, produces a cited response and exposes measured operational signals.

## 2. Who can use NovaMind

These are potential use cases, not existing customers or verified business outcomes.

| Intended user | Typical documents | Example research question |
|---|---|---|
| Engineering and R&D team | Specifications, test reports | Compare two designs and cite the measured values. |
| IT and DevOps engineer | Runbooks, incident reports | What changed during the last incident? |
| HR staff | Approved policies and handbooks | What does the uploaded leave policy say about eligibility? |
| Customer support team | Product manuals, troubleshooting guides | What troubleshooting steps are documented for this error? |
| Research analyst | Reports and benchmark tables | Extract the results and summarize the limitations. |
| Training team | Learning materials and internal guides | Explain this workflow to a new employee. |

### Two application roles

- **User:** authenticates, manages eligible private documents, initiates research, and reviews answers and evidence. Access is bounded by the user's server-verified permissions and document ownership.
- **Admin:** accesses protected monitoring functions. Selecting the Admin button in the browser does not grant the Admin role. Monitoring rights are not a blanket permission to read other users' documents.

This is a research and decision-support application, not a system that automatically makes hiring, medical, financial or operational decisions.

---

## 3. Architecture and AWS service responsibilities

![NovaMind AWS architecture](docs/architecture/NovaMind-AWS-Architecture.png)

*High-level portfolio illustration. For the precise separation between authentication, document ingestion and research, use the technical diagram and flows below.*

<details>
<summary>View technical architecture diagram</summary>

![NovaMind technical architecture](docs/architecture/NovaMind-Technical-Architecture.png)

</details>

### 3.1 Logical architecture in plain text

The following diagrams are conceptual text diagrams, not exact network or IAM topology. They avoid reliance on a Mermaid renderer.

```text
                         AUTHENTICATION
 Browser  <---- Authorization Code + PKCE ---->  Cognito
    |
    | HTTPS: load frontend
    +----> CloudFront ---- OAC ----> Private frontend S3
    |
    | HTTP API request + access token
    v
 API Gateway (JWT authorizer)
    |
    v
 Application Lambda (Python / FastAPI)
    |           |                     |
    |           |                     +--> CloudWatch / admin metrics
    |           +--> DynamoDB membership and document lifecycle
    +--> Private document S3 (upload / authorized content access)
    |
    | IAM-authorized invocation
    v
 AgentCore Runtime (ARM64 Docker image from ECR)
    |
    +--> DynamoDB (resolve trusted membership / document context)
    |
    v
 Strands Agent ---- retrieval tool ----> Bedrock Knowledge Base
    |                                          |
    |                                          +--> S3 Vectors
    |                                          +--> Titan V2 embeddings
    |
    +----> Amazon Bedrock: Nova 2 Lite (answer generation)
    |
    v
 Structured result / evidence / citations -> Lambda -> browser
```

```text
                      DOCUMENT INDEXING
 Authenticated upload -> Application Lambda -> Private S3
                                  |
                                  v
                          DynamoDB lifecycle record
                                  ^
                                  |
 EventBridge Scheduler -> Indexer Lambda (due work)
                                  |
                                  +--> Prepare approved source / metadata
                                  +--> Submit document to Bedrock Knowledge Base
                                                    |
                                          Titan V2 embeddings
                                                    |
                                               S3 Vectors
```

### 3.2 Why each technology is used

| Technology | Responsibility | Why it fits |
|---|---|---|
| HTML, CSS, JavaScript | Browser screens and user interactions | A lightweight frontend does not need a dedicated web server |
| Chart.js | Admin data visualization | Displays operational time series and counts |
| CloudFront + S3 + OAC | Deliver static frontend via HTTPS, protect origin | Managed delivery with private bucket access |
| Cognito | Identity and sign-in | Managed OAuth flow instead of custom password storage |
| API Gateway HTTP API | Request routing and JWT gate | Separates the public API boundary from compute |
| Lambda + FastAPI | Business operations and HTTP handlers | Event-driven compute for document and research requests |
| DynamoDB | Membership and lifecycle records | Managed key-value access for authorization and workflow state |
| Private S3 | Original and immutable document content | Durable object storage distinct from vector search |
| EventBridge Scheduler | Periodic indexing worker trigger | Asynchronous work independent of browser requests |
| Bedrock Knowledge Bases | Managed ingestion and retrieval | Avoids implementing the full embedding/indexing pipeline ourselves |
| Titan Text Embeddings V2 | Text-to-vector representation | Enables semantic similarity search (1024 dimensions in this deployment) |
| S3 Vectors | Store/search vectors | Managed vector storage with cosine distance in the deployed index |
| Strands Agents SDK | Agent orchestration and retrieval tool calls | Lets the model choose bounded retrieval actions |
| Bedrock AgentCore Runtime | Managed hosting for the agent application | Separates agent execution from the application Lambda |
| Amazon Nova 2 Lite via Bedrock | Foundation model for answer synthesis | Generates language from retrieved context |
| ECR + Docker ARM64 | Agent container storage and packaging | Versioned, reproducible runtime distribution |
| IAM | AWS service authorization | Controls which service identities may access each resource |
| CloudWatch | Metrics and logs | Supplies operational data for troubleshooting and dashboards |
| CloudFormation | Infrastructure as Code | Versionable configuration and dependency-aware deployment |

### 3.3 Important distinctions

- **S3 vs S3 Vectors:** the former stores source files; the latter stores numerical representations used for similarity search.
- **Bedrock vs AgentCore:** Bedrock provides foundation model inference and managed Knowledge Bases; AgentCore hosts the agent application. They are not interchangeable.
- **Strands vs Nova 2 Lite:** Strands manages the tool-enabled agent loop; Nova is the model making language-generation and tool-selection decisions.
- **Authentication vs authorization:** authentication establishes identity; authorization decides what that identity may do.
- **Lambda vs AgentCore:** Lambda hosts the application API and indexing worker; the final research agent executes in AgentCore, not inside the browser.

## 4. How we built the application

The following is a learning-oriented reconstruction of the implementation layers, not an exact chronological commit log.

| Stage | What we implemented | Resulting capability |
|---|---|---|
| 1. Application foundation | Python configuration, API contracts, frontend screens | Consistent application structure |
| 2. Identity and storage | Cognito, membership data, private buckets and lifecycle records | Authorized private workspaces |
| 3. RAG foundation | Knowledge Base, Titan embeddings, S3 Vectors | Search over indexed document content |
| 4. Document ingestion | Upload validation, durable records, indexing worker and scheduler | Automatic ingestion and status tracking |
| 5. Agent integration | Strands tools, AgentCore bridge, runtime image | Tool-enabled research with model synthesis |
| 6. Secure API and UI | Protected document/research operations, role checks and reporting | End-to-end user workflow |
| 7. Observability | Protected metrics API, CloudWatch, Chart.js | Admin view of measured outcomes |
| 8. Validation and release | Scoped retrieval, deletion tests, checksums, PDF fixtures | Verified development deployment |
| 9. Recovery and teardown | Backups, runbook and controlled deletion | Offline portfolio with recovery assets |

Infrastructure and application code solve different problems. CloudFormation creates the AWS components and permissions. Python implements the runtime behavior. The browser displays the interface and calls the API. Docker packages the agent code and its dependencies.

## 5. Authentication and authorization

![Workspace sign-in](docs/screenshots/Project_Picss/APP-03-Launch-To-Sign-In-Local.png)

1. A visitor opens the static frontend. It does not contain AWS access keys.
2. The user selects a workspace and enters the Cognito managed sign-in flow. Authorization Code + PKCE binds the code exchange to the initiating client.
3. Cognito issues tokens after successful authentication. The browser sends the appropriate bearer access token with private API calls.
4. API Gateway validates the JWT according to its authorizer configuration. The application also verifies the trusted identity and resolves membership/permissions.
5. For document operations the backend checks the owner and lifecycle record. For monitoring it checks the required monitoring permission.
6. The Lambda-to-AgentCore bridge sends the server-resolved identity context. AgentCore independently resolves membership before research.

A valid JWT is not sufficient to access every document. For example, User A must not be able to download User B's file by changing a document ID. The same principle applies to retrieval: a model prompt must not be allowed to override the server-controlled identity context.

**Study these files:** [`auth/`](auth/), [`runtime_app.py`](runtime_app.py), [`private_api.py`](private_api.py), [`agentcore_invoker.py`](agentcore_invoker.py), [`agentcore_runtime.py`](agentcore_runtime.py).

## 6. Document upload and indexing

![Document management](docs/screenshots/Project_Picss/APP-05-Document-Management.png)

### 6.1 From a file to a searchable document

The browser accepts PDF, DOCX, TXT and Markdown uploads. The observed development UI used a 3 MiB file limit. An upload is not immediately equivalent to a successfully indexed document.

1. User chooses a file and the browser sends a protected upload request. The API validates the request and decodes the submitted file content.
2. The service creates or updates a lifecycle record associated with the authorized owner and stores content in S3.
3. The scheduler periodically invokes the indexing Lambda. The worker processes eligible pending work in bounded batches rather than keeping the upload request open for the entire ingestion process.
4. The indexing workflow prepares the approved source and its associated metadata. The final design uses direct document ingestion into the Knowledge Base.
5. Bedrock parses/chunks supported document content and invokes the embedding model. The resulting vectors are indexed in S3 Vectors; associated metadata supports filtering.
6. Once processing is confirmed, the application marks eligible content as indexed/ready and the user can research it. The UI checks the document status through the backend.

```text
User-facing progress: Upload -> Validate -> Store -> Process -> Index -> Ready
```

This is a UI-level progression, not a claim that these are the exact DynamoDB enum values. The source contains the internal lifecycle implementation.

### 6.2 What is an embedding?

An embedding is a numerical representation of text. For example, the phrases “battery capacity” and “energy storage capability” can have related representations even though they use different words. The deployed Titan V2 configuration produces vectors of 1024 dimensions. Cosine distance helps identify vectors pointing in similar directions.

The original document is still needed for evidence and recovery. An embedding is not a reversible copy of the PDF. A vector search returns candidate matches, not proof that an answer is true.

### 6.3 Why asynchronous indexing?

Parsing and embedding may take longer than an ordinary API request. Keeping upload separate from ingestion reduces coupling to a browser session and enables the worker to resume pending work. It also gives a natural place for status transitions, retries and failure handling. The worker's actual runtime behavior is bounded by configuration and remaining Lambda execution time.

**Study:** [`ingestion/`](ingestion/), [`lambda_ingestion_worker.py`](lambda_ingestion_worker.py), [`rag/`](rag/).

---

## 7. How Agentic RAG works

### 7.1 Traditional RAG and tool-enabled RAG

| Traditional fixed retrieval flow (conceptual) | NovaMind's tool-enabled approach |
|---|---|
| Application retrieves context once, then calls a model | Agent can call a permitted retrieval tool within configured limits |
| Retrieval query is typically prepared by application code | Model can propose a search query through the tool interface |
| Context is supplied to the model for answering | Tool evidence is registered and supplied to the agent for synthesis |
| Access control must still be enforced | Access control remains application-controlled, never delegated to the model |

This is a **single tool-enabled agent**, not a multi-agent system, an unrestricted web-search agent, or a chatbot that can perform arbitrary AWS actions. The landing-page Plan / Investigate / Verify / Synthesize presentation is a conceptual research workflow; it does not establish four separately running agents or a separate verification model.

### 7.2 Research control flow

```text
Question + trusted user identity
            |
            v
Resolve authorized document scope
            |
            v
Construct agent with Bedrock model and bounded retrieval tool
            |
            v
      Model selects tool? ---- no ---> produce response / handle no evidence
            |
           yes
            v
Search Knowledge Base using trusted filters
            |
            v
Register retrieved evidence and source references
            |
            v
Model synthesizes result within configured budget
            |
            v
Return structured answer, evidence and citations
```

The agent's retrieval tool accepts a search query. Identity and allowed documents are captured by backend code rather than supplied as model-controllable parameters. A scope error must not silently trigger unrestricted search. Retrieved passages are associated with evidence markers, which help link generated references to returned sources. A citation indicates a retrieved source, not a mathematical proof of every sentence.

Selected code in [`rag/agentic.py`](rag/agentic.py) demonstrates scope resolution, an evidence registry and the retrieval tool. [`strands_runtime.py`](strands_runtime.py) constructs the agent and applies turn/token limits. [`agentcore_invoker.py`](agentcore_invoker.py) bridges the protected API to the runtime without automatic direct-RAG fallback on invocation failure.

### 7.3 What happens when there is no answer?

For a document-grounded request the desired response is to say that the information is unavailable if it is not supported by the retrieved material. Failure to retrieve a source, missing permissions and absence of a fact in a valid document are different situations. The application should not confuse them. Some missing-document error messages remain a known UI limitation.

## 8. A complete research request walkthrough

Use the actual synthetic ATLAS PDF validation as an example. This is historical testing evidence, not a current live demo.

![Extracted benchmark table](docs/validation/atlas/03-Benchmark-Table-Extraction.png)

**User question:** “Using only ATLAS-Enterprise-AI-Test-Report.pdf, extract all eight performance benchmark metrics with measured values and acceptance targets in a table. Include source citations.”

| Step | Component | What happens |
|---|---|---|
| 1 | Research Workspace | User submits the question with the filename |
| 2 | API Gateway | JWT authorizer protects the HTTP route |
| 3 | Application Lambda | FastAPI research handler checks permission and validates the question |
| 4 | AgentCore bridge | Invokes the configured runtime with server-derived identity and a correlation identifier |
| 5 | AgentCore runtime | Resolves the membership, then starts the research service |
| 6 | Document scope resolver | Resolves the named file within eligible authorized documents |
| 7 | Strands agent | Uses the Knowledge Base tool to retrieve relevant passages |
| 8 | Knowledge Base and S3 Vectors | Semantic retrieval returns passages with associated source information |
| 9 | Evidence registry and Nova model | Retrieved context supports the generated table and citation markers |
| 10 | Lambda and browser | Structured result is returned and displayed as a research report |
| 11 | CloudWatch | Available research and retrieval outcome metrics support monitoring |

A few values from the fixture are 240 research requests, 234 successful requests, 3.46 seconds median latency, and 96.25% citation accuracy. These were deliberately fictional facts in the PDF. Correct extraction of them does **not** mean NovaMind itself achieved those performance numbers.

See [ATLAS source PDF](docs/validation/atlas/ATLAS-Enterprise-AI-Test-Report.pdf) and the README validation section for all six tested scenarios.

## 9. Security and document deletion

### 9.1 Defense in depth

| Layer | Purpose |
|---|---|
| Cognito + PKCE | Authenticate users and protect the authorization code exchange |
| JWT and membership checks | Validate requests and resolve application permissions |
| Tenant / owner / lifecycle scope | Restrict listing, content access and retrieval |
| Scoped IAM roles | Limit AWS service access to required actions and resources |
| Private S3 + OAC | Keep origins and documents from direct public access |
| Encryption and document versioning | Protect stored content and support controlled lifecycle operations |
| Evidence/tool restrictions | Keep retrieval identity and document scope outside model control |
| Protected admin routes | Prevent ordinary user requests from accessing monitoring data without permission |

### 9.2 Why deletion is more than deleting a PDF

A document can exist in multiple forms: original content, prepared indexing source, metadata, lifecycle record and vectorized passages. Removing only one copy may leave stale retrieval results or inconsistent application state.

In NovaMind, a protected deletion request transitions eligible content out of retrieval and schedules controlled cleanup. The worker coordinates removal of indexed content and storage versions with lifecycle tracking. The exact state transitions and worker logic are in the ingestion code. The user-facing API returns acceptance of the deletion request, not a promise that all background cleanup completed instantly.

During the real infrastructure teardown, an immutable-source bucket policy blocked deletion by the deployment user. A narrow, temporary teardown exception was applied to the identified version-deletion restriction; the original policy was restored before deleting the remaining stack. This demonstrates why policies and lifecycle protections must be considered even during authorized teardown. The private policy snapshots and credentials are deliberately not published.

## 10. LLMOps and observability

![GenAI observability dashboard](docs/screenshots/Project_Picss/ADMIN-04-Observability-Overview.png)

LLMOps is the operational discipline of deploying, monitoring, evaluating and maintaining LLM-powered applications. It is not simply training an ML model. NovaMind demonstrates a subset of that discipline through release integrity, retrieval validation and measured telemetry.

| Admin view | Questions it helps answer |
|---|---|
| Overview | How many research requests succeeded or failed? Are dependencies healthy? |
| AgentCore | Which available runtime measurements are reported? |
| LLM Analytics | How many model invocations and tokens were recorded? What latency data is available? |
| API & Lambda | Are application requests and functions showing errors or latency? |
| RAG | How often did retrieval succeed, and what evidence and citation counts were measured? |
| Infrastructure | What available dependency and service metrics indicate health? |

The dashboard uses backend-returned measurements rather than invented frontend statistics. Some Bedrock metrics are model-level AWS measurements and can include usage outside NovaMind. The dashboard does not establish a production SLO. Logs, costs and alerts were not fully integrated, and native AgentCore tracing did not display data during the observed console check.

**Latency example:** complete research latency includes application routing, runtime execution, retrieval and model generation; it is not equivalent to model invocation latency or time to first token. Compare metrics only when their measurement scope and time window are understood.

**Study:** [`admin_monitoring.py`](admin_monitoring.py), [`runtime_app.py`](runtime_app.py), [`frontend/`](frontend/), [`logging_config.py`](logging_config.py).

## 11. Source code and API map

### 11.1 Where to study the code

| Path | What to look for |
|---|---|
| [`frontend/`](frontend/) | Screens, API calls, sign-in handling and chart rendering |
| [`lambda_application.py`](lambda_application.py) | Lambda handler and cached API adapter |
| [`lambda_adapter.py`](lambda_adapter.py) | HTTP API event adaptation |
| [`runtime_app.py`](runtime_app.py) | Service composition and AWS clients |
| [`private_api.py`](private_api.py) | Protected research, document and admin routes |
| [`auth/`](auth/) | Identity, membership and permission logic |
| [`agentcore_contract.py`](agentcore_contract.py) | Structured invocation/result contract |
| [`agentcore_invoker.py`](agentcore_invoker.py) | `AgentCoreResearchService` and runtime invocation |
| [`agentcore_runtime.py`](agentcore_runtime.py) | Private runtime `/ping` and `/invocations` handlers |
| [`rag/agentic.py`](rag/agentic.py) | Agentic research service, evidence handling, retrieval tool |
| [`rag/`](rag/) | Scope resolution and Knowledge Base retrieval |
| [`strands_runtime.py`](strands_runtime.py) | Agent construction, invocation limits and stop handling |
| [`bedrock.py`](bedrock.py) | Bedrock model integration |
| [`ingestion/`](ingestion/) | Document source, lifecycle, indexing and deletion logic |
| [`lambda_ingestion_worker.py`](lambda_ingestion_worker.py) | Scheduled worker entry point |
| [`admin_monitoring.py`](admin_monitoring.py) | Operational metrics and dependency monitoring |
| [`config.py`](config.py), [`.env.example`](.env.example) | Settings and configuration contract |
| [`Dockerfile.agentcore`](Dockerfile.agentcore) | Container build instructions |
| [`requirements-agentcore.lock`](requirements-agentcore.lock), [`requirements-lambda.lock`](requirements-lambda.lock) | Locked dependencies |
| [`infra/cloudformation/`](infra/cloudformation/) | IaC templates and deployment documentation |
| [`scripts/`](scripts/), [`tests/`](tests/) | Verification scripts and test cases |

This is a reading map, not a claim that every branch or module was executed during the final deployment. Legacy/offline paths may also exist in the source.

### 11.2 Private API routes

The following routes are present in the private router. Authentication and feature configuration determine availability.

| Method | Path | Purpose |
|---|---|---|
| POST | `/private/research` | Run document-grounded research |
| GET | `/private/documents` | List authorized documents |
| POST | `/private/documents` | Upload a document |
| GET | `/private/documents/uploads/{request_id}` | Check upload status |
| GET | `/private/documents/{document_id}` | Check document status |
| GET | `/private/documents/{document_id}/preview` | Read supported preview content |
| GET | `/private/documents/{document_id}/download` | Download eligible content |
| DELETE | `/private/documents/{document_id}` | Request controlled deletion |
| GET | `/private/admin/status` | Read protected service status |
| GET | `/private/admin/research-metrics` | Read monitoring data |

The separate runtime `/ping` and `/invocations` endpoints belong to AgentCore's private container service; they are not additional public browser routes. The recorded API Gateway audit counted 19 routes, including 10 JWT-protected non-CORS routes, eight OPTIONS routes and a health route.

### 11.3 Read the research call in this order

```text
lambda_application.handler
    -> API Gateway event adapter / composed FastAPI app
    -> private_research (private_api.py)
    -> AgentCoreResearchService.research (agentcore_invoker.py)
    -> AgentCore /invocations (agentcore_runtime.py)
    -> AgenticRagResearchService.research (rag/agentic.py)
    -> scope resolver + EvidenceRegistry + search_knowledge_base tool
    -> bounded Strands agent / Bedrock model
    -> structured result returned through the API
```

This is a simplified call map for learning. The actual runtime includes validation, service construction, error conversion and telemetry around these calls.

---

## 12. Deployment, testing and recovery

### 12.1 Six CloudFormation stacks

| Stack suffix | Purpose |
|---|---|
| `prerequisites-dev` | Cognito, membership/lifecycle tables and document storage |
| `knowledge-base-dev` | Bedrock Knowledge Base, data source, vector bucket and index |
| `agentcore-dev` | AgentCore runtime and execution policy |
| `application-dev` | Application Lambda and protected HTTP API |
| `document-indexer-dev` | Indexing Lambda, scheduler and execution permissions |
| `frontend-dev` | Private frontend bucket, CloudFront and OAC |

The deployed stack names used the `ai-agent-novamind-` prefix. ECR and deployment artifact storage were also part of the delivery process, including resources outside these stacks.

### 12.2 How deployment was performed

The release workflow used PowerShell and AWS tooling to prepare deployment packages, upload artifacts, review CloudFormation change sets and verify successful updates. The agent was built as a Linux ARM64 container, stored in ECR, and deployed to AgentCore. The final validated runtime version was 3. Frontend assets were uploaded to the private origin and served through CloudFront. Release checks compared deployed artifacts with expected checksums.

For a future deployment, the conceptual order is identity/storage, Knowledge Base/vector storage, packaged agent runtime, API and worker, then frontend/configuration reconciliation. Actual stack parameters, artifact locations, permissions and dependencies must be inspected first. This is not a copy-paste deployment runbook.

### 12.3 What we actually tested

| Verification | Observed result |
|---|---|
| Selected infrastructure and security audit | 79/79 checks passed, before final chart-only update |
| CloudFormation deployment | Six stacks shown successful; final scripted audit covered four |
| API routes | 19 verified; 10 protected non-CORS routes |
| Research | Named single/multiple-document retrieval tested |
| Document deletion | Synthetic document cleanup and retrieval absence tested |
| Searchable PDF extraction | Earlier Orion 3/3; ATLAS 6/6 functional scenarios |
| ATLAS structured extraction | All eight benchmark values and nine cost entries matched the fixture |
| Admin visualization | Six chart views checked, final chart-only update independently verified |

### ATLAS validation categories

| Scenario | Expected behavior |
|---|---|
| Basic facts | Return the project reference, region, user and document counts |
| Architecture | Return model, embedding, vector and indexing facts from the PDF |
| Tables | Preserve measured values and targets |
| Costs | Extract line items and compute budget utilization |
| Incident | Connect event details to the benchmark without double counting |
| Missing facts | Do not invent concurrent capacity, November bill or recovery RTO |

The ATLAS suite passed all six manually reviewed cases. It is evidence of a small fixture-based functional test, not a statistical estimate of universal answer accuracy. Test document figures are fictional and distinct from actual monitoring measurements.

### 12.4 Controlled teardown and future redeployment

After successful validation, the environment was decommissioned to reduce ongoing costs. All six project stacks and identified residual resources, including object/vector storage, ECR and tables, were removed. The public repository now documents an offline deployment.

Private recovery assets were preserved: verified deployed Lambda ZIPs, AgentCore image, CloudFormation configurations, Git bundle, current S3 content, database exports, Cognito user metadata and deployment artifacts. These are kept outside public Git. Historical S3 document versions and Cognito passwords were not preserved. Restoring users requires recreating identity and remapping ownership; embeddings must be regenerated. New AWS resource IDs and endpoints will require configuration updates.

**Recovery is supported, but a complete restoration has not been tested.** The public repository and this guide are not substitutes for the private recovery material. Do not commit private backups, credentials or document content.

## 13. Limitations and future improvements

| Known gap | Appropriate next step |
|---|---|
| Broad questions may retrieve irrelevant authorized evidence | Retrieval relevance evaluation and reranking experiments |
| Missing-document errors may look like sign-in errors | Improve error classification and frontend messages |
| Raw math formatting and duplicate/long citations | Improve safe rendering and citation deduplication |
| Scanned PDFs and complex layouts not validated | OCR/layout evaluation with separate fixtures |
| Small manual functional suite | Automated regression and grounding evaluation |
| Native tracing absent in observed window; alarms not enabled | Add and verify tracing, alerting and operational runbooks |
| No production load/resilience test | Controlled load testing, timeout and recovery experiments |
| No full restore rehearsal | Fresh deployment with validated configuration and test data |

These are future improvements, not features already delivered. Avoid calling the portfolio application fully production-ready, hallucination-free, formally compliant or proven at enterprise scale.

## 14. Interview preparation

### 60-second project explanation

> I built NovaMind AI to help users research their private documents instead of relying on a model's general knowledge. The browser uses Cognito for authentication and calls a protected API Gateway and Lambda backend. Documents are stored in S3, with ownership and indexing state in DynamoDB. A scheduled Lambda submits documents to Bedrock Knowledge Bases, which uses Titan embeddings and S3 Vectors. For research, the backend invokes an AgentCore-hosted Strands agent. Its retrieval tool uses server-controlled document scope to collect evidence, and Nova 2 Lite generates a cited answer. I also implemented protected CloudWatch-backed monitoring and used CloudFormation, Docker and ECR for deployment. I validated six ATLAS PDF test scenarios and completed a controlled teardown while preserving recovery assets.

### Questions you should be able to explain in your own words

| Interview question | Key answer points |
|---|---|
| What problem did you solve? | Faster access to private document information; evidence and scoped access; operational visibility |
| Why RAG rather than fine-tuning? | Retrieve changing private knowledge at runtime; no need to train a model for every document update |
| Why AgentCore and Strands? | Managed runtime hosting versus tool-enabled agent orchestration; separate responsibilities |
| How does a PDF become searchable? | Upload, ownership/state, asynchronous ingestion, text chunks, embeddings, vector index |
| Why DynamoDB when S3 already stores files? | Business state and authorization records differ from object storage |
| What prevents cross-user leakage? | Verified identity, membership checks, owner/lifecycle restrictions, retrieval filters, tool context |
| How do you handle absent evidence? | Report unavailable information; distinguish missing facts from technical failures; validate with negative questions |
| Why two Lambda functions? | Interactive API operations versus asynchronous indexing/deletion work |
| How does the agent use citations? | Evidence registry associates source passages with markers; returned references support verification |
| What did your 79/79 and 6/6 results prove? | Selected configuration checks and a small functional suite, not universal reliability |
| How do you monitor the application? | CloudWatch, protected monitoring APIs, request outcomes, token and retrieval metrics, dependency health |
| How can you redeploy after teardown? | Restore or rebuild artifacts, provision new infrastructure, update identifiers and rerun tests; full restore untested |
| What would you improve for production? | Broader security, retrieval evaluation, observability, scalability, resilience, alerting and restore rehearsal |

**Interview rule:** explain what you implemented and tested, why you chose it, what failed, how you fixed it, and what remains unverified. Do not memorize only the list of AWS service names.

## 15. Learning roadmap and references

### Study order

| Session | Topic | Exercise |
|---|---|---|
| 1 | Business problem and architecture | Draw the request and indexing flows without looking |
| 2 | Cognito, JWT and IAM | Explain why choosing Admin in the browser does not grant privileges |
| 3 | S3, DynamoDB and indexing | Trace one uploaded PDF from upload handler to ready status |
| 4 | Embeddings, Knowledge Base and vector retrieval | Explain how semantic matching differs from answer generation |
| 5 | AgentCore and Strands | Trace the research request, tool call and evidence return |
| 6 | Observability and testing | Compare measured dashboard data to fictional PDF fixture data |
| 7 | IaC, recovery and interview practice | Explain the six stacks, dependency order and restoration caveats |

### Source and documentation references

This guide uses the project's [public README](README.md), selected public source files inspected from the repository (including the application handler, private API router, runtime composition, AgentCore bridge/runtime, Strands runtime and agentic RAG implementation), and the recorded deployment/validation/teardown results. The architecture and business rationale are explanatory summaries, not independent certification. Not every source file or deployed AWS setting was audited for this guide.

Further reading (official documentation):

- [Amazon Bedrock](https://docs.aws.amazon.com/bedrock/latest/userguide/what-is-bedrock.html)
- [Amazon Bedrock AgentCore](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/what-is-bedrock-agentcore.html)
- [Strands Agents SDK](https://strandsagents.com/)
- [Amazon Cognito](https://docs.aws.amazon.com/cognito/)
- [AWS Lambda](https://docs.aws.amazon.com/lambda/)
- [AWS CloudFormation](https://docs.aws.amazon.com/cloudformation/)
- [Amazon CloudWatch](https://docs.aws.amazon.com/cloudwatch/)

---

<div align="center">

**NovaMind AI · Built By Aamir**

From private documents to evidence-grounded research.

[Back to project README](README.md) · [Back to top](#-how-novamind-ai-works)

</div>
