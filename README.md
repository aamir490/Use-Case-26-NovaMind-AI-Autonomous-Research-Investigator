<div align="center">

<img src="docs/screenshots/Project_Picss/novamind-logo.png" alt="NovaMind AI — Built By Aamir" width="760" />

# NovaMind AI — Autonomous Research Investigator

**AWS Generative AI · Agentic AI · Secure RAG · LLMOps**

*From private documents to evidence-grounded research.*

**Built By Aamir**

[![GitHub](https://img.shields.io/badge/GitHub-aamir490-181717?style=for-the-badge&logo=github&logoColor=white)](https://github.com/aamir490)
[![LinkedIn](https://img.shields.io/badge/LinkedIn-Aamir%20Imran-0A66C2?style=for-the-badge&logo=linkedin&logoColor=white)](https://www.linkedin.com/in/aamir-imran)
![AWS Deployment](https://img.shields.io/badge/AWS%20Deployment-Validated-15803D?style=for-the-badge&logo=amazonwebservices&logoColor=white)
![Infrastructure](https://img.shields.io/badge/Infrastructure-Decommissioned-64748B?style=for-the-badge)
![Recovery](https://img.shields.io/badge/Recovery%20Assets-Preserved-2563EB?style=for-the-badge)

![AWS](https://img.shields.io/badge/AWS-Cloud-232F3E?style=flat-square&logo=amazonwebservices&logoColor=white)
![Bedrock](https://img.shields.io/badge/Amazon%20Bedrock-Nova%202%20Lite-7C3AED?style=flat-square)
![AgentCore](https://img.shields.io/badge/Bedrock-AgentCore-7C3AED?style=flat-square)
![Strands](https://img.shields.io/badge/Agent%20SDK-Strands%20Agents-6D28D9?style=flat-square)
![RAG](https://img.shields.io/badge/RAG-S3%20Vectors-569A31?style=flat-square)
![Cognito](https://img.shields.io/badge/Auth-Cognito%20%2B%20JWT-DD344C?style=flat-square)

![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Backend-009688?style=flat-square&logo=fastapi&logoColor=white)
![Lambda](https://img.shields.io/badge/AWS-Lambda-FF9900?style=flat-square)
![Docker](https://img.shields.io/badge/Docker-ARM64-2496ED?style=flat-square&logo=docker&logoColor=white)
![IaC](https://img.shields.io/badge/IaC-CloudFormation-FF9900?style=flat-square)
![CloudWatch](https://img.shields.io/badge/LLMOps-CloudWatch-E7157B?style=flat-square)
![Chart.js](https://img.shields.io/badge/Charts-Chart.js-FF6384?style=flat-square&logo=chartdotjs&logoColor=white)

![Audit](https://img.shields.io/badge/Audit-79%2F79%20checks-15803D?style=flat-square)
![Stacks](https://img.shields.io/badge/CloudFormation-6%20stacks-232F3E?style=flat-square)
![API](https://img.shields.io/badge/API-19%20routes-2563EB?style=flat-square)
![Runtime](https://img.shields.io/badge/AgentCore-v3%20verified-15803D?style=flat-square)

[Deployment status](#deployment-status) · [GitHub repository](https://github.com/aamir490/Use-Case-26-NovaMind-AI-Autonomous-Research-Investigator) · [Architecture](#1-aws-architecture) · [Application gallery](#2-application-showcase) · [AWS gallery](#3-aws-deployment-showcase) · [Technical details](#4-project-overview) · [PDF validation](#end-to-end-pdf-extraction--rag-validation)

</div>

---

## Deployment status

**Successfully deployed and validated on AWS; currently offline by design.**

On 27 November 2026, the development/portfolio environment was intentionally decommissioned after successful testing to avoid unnecessary ongoing cloud costs.

| Milestone | Result |
| --- | --- |
| AWS deployment | Six CloudFormation stacks successfully deployed |
| Infrastructure verification | 79/79 checks passed (pre-teardown audit) |
| Searchable PDF and RAG validation | 6/6 fixture-based scenarios passed |
| Controlled teardown | All six stacks and identified residual project resources removed |
| Recovery assets | Source, templates, verified Lambda packages, AgentCore image, private configuration and application data backups preserved |
| Live demonstration | Offline; screenshots and validation evidence below document the previous deployment |

Future redeployment is supported by the preserved recovery assets and requires new resource identifiers, configuration updates and validation. A full recovery deployment has not yet been tested. Private recovery files are not published in this repository.

---

## 1. AWS Architecture

<img src="docs/architecture/NovaMind-AWS-Architecture.png" alt="NovaMind AI AWS architecture infographic — Built By Aamir" width="100%" />

*High-level portfolio illustration. The technical flow below clarifies the authentication, indexing and model invocation paths; the infographic is not an exact network or IAM topology.*

<details>
<summary><strong>Technical architecture — expand to view diagram</strong></summary>

![NovaMind AI technical architecture](docs/architecture/NovaMind-Technical-Architecture.png)

In the validated deployment, CloudFormation managed six stacks. In this architecture, the browser receives the static UI from CloudFront, signs in with Cognito, and sends protected requests to API Gateway. AgentCore runs the Strands agent, while Bedrock provides model inference and Knowledge Base retrieval. The indexing worker submits documents to the Knowledge Base, which handles embedding generation and vector indexing.

</details>

---

## 2. Application showcase

The screenshots below were captured before teardown. The final application includes a branded landing page, secure user and admin workspaces, private document management, evidence-grounded research and measured monitoring. Research examples use fictional test fixtures; the landing-page animation illustrates the workflow, not a live execution trace.

### Branded landing page

![Branded landing page](docs/screenshots/Project_Picss/APP-01-Landing-Page.png)

### Animated agent workflow illustration

![Animated agent workflow illustration](docs/screenshots/Project_Picss/APP-02-Agent-Workflow-Demonstration.png)

### Private document management

![Private document management](docs/screenshots/Project_Picss/APP-05-Document-Management.png)

### Live multi-document RAG report

![Live multi-document RAG report](docs/screenshots/Project_Picss/APP-20-Live-Multi-Document-RAG-Comparison.png)

### Final GenAI Observability Dashboard

![Final GenAI Observability Dashboard](docs/screenshots/Project_Picss/ADMIN-04-Observability-Overview.png)

<details>
<summary><strong>Authentication and landing-page sections — 6 screenshots</strong></summary>

### Local workspace launch

![Local workspace launch](docs/screenshots/Project_Picss/APP-03-Launch-To-Sign-In-Local.png)

### Cognito managed sign-in

![Cognito managed sign-in](docs/screenshots/Project_Picss/APP-04-Cognito-Managed-Sign-In.png)

### Restricted Admin sign-in

![Restricted Admin sign-in](docs/screenshots/Project_Picss/ADMIN-02-Admin-Sign-In.png)

### Enterprise use cases

![Enterprise use cases](docs/screenshots/Project_Picss/APP-06-Enterprise-Use-Cases.png)

### Technology stack

![Technology stack](docs/screenshots/Project_Picss/APP-07-Technology-Stack.png)

### Built By Aamir

![Built By Aamir](docs/screenshots/Project_Picss/APP-08-Developer-Profile.png)

</details>

<details>
<summary><strong>Detailed monitoring views — 6 screenshots</strong></summary>

### Interactive chart tooltip

![Interactive chart tooltip](docs/screenshots/Project_Picss/ADMIN-05-Observability-Interactive-Tooltip.png)

### AgentCore runtime metrics

![AgentCore runtime metrics](docs/screenshots/Project_Picss/ADMIN-06-AgentCore-Metrics.png)

### LLM analytics

![LLM analytics](docs/screenshots/Project_Picss/ADMIN-07-LLM-Analytics.png)

### API and Lambda

![API and Lambda](docs/screenshots/Project_Picss/ADMIN-08-API-Lambda-Metrics.png)

### RAG analytics

![RAG analytics](docs/screenshots/Project_Picss/ADMIN-09-RAG-Analytics.png)

### Infrastructure metrics

![Infrastructure metrics](docs/screenshots/Project_Picss/ADMIN-10-Infrastructure-Metrics.png)

</details>

<details>
<summary><strong>Research validation and development history — 6 screenshots</strong></summary>

These are earlier development and validation captures, not all final-release screens. The benchmark table is extracted from a synthetic PDF, not an actual performance benchmark. Earlier broad questions returned unrelated evidence; private evidence and citation identifiers are masked.

### Detailed battery report and limitations

![Detailed battery report and limitations](docs/screenshots/Project_Picss/APP-10-Detailed-Research-Report.png)

### Synthetic PDF benchmark extraction

![Synthetic PDF benchmark extraction](docs/screenshots/Project_Picss/APP-14-Research-Metrics-Table.png)

### Earlier battery research test

![Earlier battery research test](docs/screenshots/Project_Picss/APP-17-Research-Response-Test-01.png)

### Earlier solar research test

![Earlier solar research test](docs/screenshots/Project_Picss/APP-18-Research-Response-Test-02.png)

### Observability before chart correction

![Observability before chart correction](docs/screenshots/Project_Picss/ADMIN-01-Observability-Overview-Before-Chart-Fix.png)

### Earlier measured dashboard snapshot

![Earlier measured dashboard snapshot](docs/screenshots/Project_Picss/ADMIN-03-Observability-Overview-Earlier.png)

</details>

---

## 3. AWS deployment showcase

All 17 AWS console screenshots are included below. They document the previous deployment and selected settings, not currently active resources, certification or load-test results. Sensitive identifiers are masked in the portfolio copies.

### Bedrock AgentCore runtime — DEFAULT endpoint version 3

![Bedrock AgentCore runtime — DEFAULT endpoint version 3](docs/screenshots/Projects_Picss_aws/01-AgentCore-Configuration.png)

### AgentCore runtime configuration

![AgentCore runtime configuration](docs/screenshots/Projects_Picss_aws/02-AgentCore-Configuration2.png)

### Bedrock Knowledge Base — Titan V2 embeddings

![Bedrock Knowledge Base — Titan V2 embeddings](docs/screenshots/Projects_Picss_aws/03-Bedrock-Knowledge-Base.png.png)

### S3 Vectors — 1024 dimensions and cosine distance

![S3 Vectors — 1024 dimensions and cosine distance](docs/screenshots/Projects_Picss_aws/05-Amazon-S3-Vectors.png)

<details>
<summary><strong>Storage, identity, serverless API and database — 7 screenshots</strong></summary>

### Amazon S3 — private storage components

![Amazon S3 — private storage components](docs/screenshots/Projects_Picss_aws/06-Amazon-S3-Buckets.png)

### Cognito user pool

![Cognito user pool](docs/screenshots/Projects_Picss_aws/07-Cognito-User-Pool.png)

### Cognito OAuth app client

![Cognito OAuth app client](docs/screenshots/Projects_Picss_aws/09-Cognito-App-Client.png)

### Lambda application and indexer functions

![Lambda application and indexer functions](docs/screenshots/Projects_Picss_aws/10-AWS-Lambda-Functions.png)

### Lambda application deployments

![Lambda application deployments](docs/screenshots/Projects_Picss_aws/11-AWS-Lambda-Applications.png)

### API Gateway HTTP API

![API Gateway HTTP API](docs/screenshots/Projects_Picss_aws/12-API-Gateway-Overview.png)

### DynamoDB document and membership tables

![DynamoDB document and membership tables](docs/screenshots/Projects_Picss_aws/16-Amazon-DynamoDB-Tables.png)

</details>

<details>
<summary><strong>Observability, containers, infrastructure and automation — 6 screenshots</strong></summary>

### CloudWatch log groups

![CloudWatch log groups](docs/screenshots/Projects_Picss_aws/18-CloudWatch-Log-Groups.png)

### ECR versioned container images

![ECR versioned container images](docs/screenshots/Projects_Picss_aws/20-Amazon-ECR-Images.png)

### CloudFormation — six deployed stacks

![CloudFormation — six deployed stacks](docs/screenshots/Projects_Picss_aws/22-AWS-CloudFormation-Stacks.png)

### CloudFront distribution

![CloudFront distribution](docs/screenshots/Projects_Picss_aws/23-Amazon-CloudFront.png)

### IAM execution roles

![IAM execution roles](docs/screenshots/Projects_Picss_aws/24-AWS-IAM-Roles.png)

### EventBridge Scheduler — document indexing

![EventBridge Scheduler — document indexing](docs/screenshots/Projects_Picss_aws/25-EventBridge-Scheduler.png)

</details>

---

## 4. Project overview

NovaMind AI is an end-to-end Generative AI engineering portfolio project that enables authorized users to upload private documents, investigate their contents using an AI agent, and receive research reports supported by retrieved evidence and source citations. It combines managed AWS AI services with a secure, serverless application and a dedicated observability dashboard.

> The landing page is public. Research and administration require authorized accounts. Sample documents are owner-scoped. Do not publish demo credentials or private documents.

### Business problem

Enterprise knowledge is often scattered across documents. Manual research is slow, and general-purpose chatbots may answer without reliable evidence or appropriate access controls. NovaMind AI demonstrates a private document research platform that combines agentic reasoning, retrieval-augmented generation (RAG), document lifecycle management and operational monitoring.

Potential applications include internal IT documentation, HR policies, engineering knowledge, research reports, customer support knowledge bases and training material. These are intended use cases, not claims of existing enterprise customers.

### Key features

- Animated introductory website and separate authenticated User and Admin workspaces.
- Private document upload, automatic indexing, preview, download and controlled deletion.
- Agentic research using the Strands Agents SDK on Amazon Bedrock AgentCore Runtime.
- Amazon Bedrock Knowledge Bases with Amazon S3 Vectors for retrieval.
- Single-document and multi-document research with explicit filename scoping.
- Evidence and source citations, Markdown reports and comparison tables.
- Text-based PDF research and extraction.
- Admin observability with measured research outcomes, dependency status and available runtime, model, API, retrieval and infrastructure telemetry.
- Repeatable infrastructure deployment, versioned runtime images and deployment verification.

### Technology stack

| Layer | Technologies |
|---|---|
| Frontend | HTML, CSS, JavaScript, Chart.js, Amazon S3, Amazon CloudFront |
| Identity and authorization | Amazon Cognito, JWT authorization, IAM, DynamoDB membership records |
| Application API | Amazon API Gateway HTTP API, AWS Lambda, Python, FastAPI, boto3 |
| Agent orchestration | Strands Agents SDK, Amazon Bedrock AgentCore Runtime |
| Foundation models | Amazon Bedrock — Amazon Nova 2 Lite |
| Retrieval | Amazon Bedrock Knowledge Bases, Titan Text Embeddings V2 (1024 dimensions), Amazon S3 Vectors (cosine similarity) |
| Document processing | Amazon S3, AWS Lambda indexing worker, Amazon EventBridge Scheduler, Amazon DynamoDB |
| Observability | Amazon CloudWatch, protected monitoring APIs, custom admin dashboard |
| Infrastructure and delivery | AWS CloudFormation, Docker ARM64, Amazon ECR, PowerShell |

## 5. How NovaMind works

### Document lifecycle

1. An authenticated user uploads a supported document through the protected application API.
2. The application records ownership and document lifecycle information in DynamoDB and stores the content in private S3 storage.
3. The indexing worker processes the document and submits it to the Bedrock Knowledge Base. Bedrock handles embedding and vector indexing in S3 Vectors.
4. Authorized, retrieval-eligible documents can be used for research. Preview and download are subject to access checks.
5. The controlled deletion workflow removes the selected document from retrieval and cleans up its stored versions, with lifecycle tracking.

### Agentic research workflow

1. A user submits a question using an authenticated research endpoint.
2. The application invokes AgentCore Runtime. The runtime resolves the caller's membership and document access context.
3. When a question names specific files, the document-scope resolver identifies eligible documents and constrains retrieval to them.
4. The Strands-based agent uses the Bedrock Knowledge Base as a retrieval tool to gather evidence. Tenant, owner and document eligibility checks constrain access.
5. A Bedrock model synthesizes the retrieved evidence into a research report. The application returns evidence and source references for display.

The agent is a tool-enabled research workflow; it is not presented as a multi-agent system or as an unrestricted autonomous decision-maker.

## 6. Security design

| Control | Implementation |
|---|---|
| Authentication | Cognito Authorization Code flow with PKCE |
| API access | JWT authorizer on private API routes; server-side authorization |
| Role separation | User and Admin groups with membership and permission checks |
| Document isolation | Tenant/owner-scoped access, lifecycle checks and retrieval filters |
| Storage protection | Private S3 buckets, public access blocking, encryption at rest and document versioning |
| Frontend delivery | HTTPS through CloudFront and Origin Access Control for the private S3 origin |
| Execution permissions | Scoped IAM permissions and reviewed CloudFormation updates |
| Document deletion | Authorized lifecycle workflow with restricted deletion permissions and retrieval exclusion |
| Release integrity | Immutable ECR tags, image digest verification and deployed file checksum checks |
| Monitoring access | Protected monitoring endpoints with server-side authorization |

## 7. GenAI observability

The separate Admin Dashboard presents real measured values returned by protected APIs, rather than fabricated dashboard data. Its chart views cover research outcomes, AgentCore, LLM analytics, API and Lambda, RAG, and infrastructure. Charts maintain consistent heights and preserve gaps where measurements are unavailable. Different chart types and axes are used according to the available telemetry.

Example metrics include research request counts, success and failure counts, success rate, average latency and dependency health. Additional service metrics appear only when available. The dashboard supports time-range selection and automatic refresh. Logs, costs and alerts should not be described as complete operational integrations without separate verification.

## 8. Deployment approach

Infrastructure is managed with CloudFormation. The application and indexing worker run on Lambda, while the agent runtime is packaged in an ARM64 Docker image and deployed from ECR to AgentCore. Static frontend files are served by CloudFront from a private S3 bucket.

Deployment practices demonstrated in this project include:

- Reviewed CloudFormation change sets before infrastructure updates.
- Local syntax, regression and browser tests before deployment.
- Runtime image verification by digest and retention of the previous recovery image.
- Conditional S3 uploads, CloudFront invalidation and live checksum verification.
- Before/after snapshots to verify preservation of documents and selected backend configurations.

The validated environment was a development/portfolio environment and is now offline. Deployment templates, private configuration and recovery artifacts have been preserved. A fresh deployment has not been verified from this README alone, and a complete restoration has not yet been tested.

## 9. Demo questions

These questions use synthetic test documents and require a demo account with access to them.

1. What are the energy density, cycle life and electrolyte material of the Aurora-X battery in `novamind-battery-facts.txt`?
2. What is the efficiency and cell technology of the Helios-7 solar panel in `novamind-solar-facts.txt`?
3. Using only `novamind-battery-facts.txt` and `novamind-solar-facts.txt`, compare the two technologies in a table with source citations.
4. Using `novamind-pdf-extraction-test.pdf`, explain the Orion Research Assistant's architecture and workflow.
5. Extract the seven benchmark metrics from `novamind-pdf-extraction-test.pdf` and compare measured values with their targets in a table.

The sample battery, solar and Orion facts are fictional test fixtures, not real-world engineering specifications or measurements of NovaMind itself.

## 10. Verification and results

| Verification | Observed result |
|---|---|
| Final infrastructure and selected security audit | 79 of 79 checks passed |
| CloudFormation | Six deployed stacks shown as successful in the console; four covered by the final scripted audit |
| API Gateway | 19 routes verified, including the approved deletion route |
| Private non-CORS API routes | 10 JWT-protected routes |
| Anonymous access | Rejected on tested document and admin endpoints |
| AgentCore | Runtime version 3 READY; previous version 2 recovery configuration preserved |
| Research | Single-file and multi-file scoped retrieval, evidence and citations tested |
| Document deletion | Synthetic document removed; retrieval absence and storage cleanup verified |
| PDF research | Three earlier Orion cases and six ATLAS searchable-PDF scenarios passed |
| Introductory page routing | 12 simulated routing cases passed |
| Admin chart layout | Six chart types passed local sizing tests; live dashboard retested successfully |
| Latest frontend release | Both changed files matched S3 and CloudFront; selected backend and document snapshots unchanged |

The 79-check audit preceded the final chart-only release. That release was separately verified for deployed file integrity and preservation of selected backend and document state. These are functional and configuration verification results, not an enterprise load-test report, comprehensive IAM review, penetration test or compliance certification.

### End-to-End PDF Extraction & RAG Validation

![PDF validation](https://img.shields.io/badge/PDF%20validation-6%2F6%20scenarios%20passed-15803D?style=flat-square)
![PDF pages](https://img.shields.io/badge/Test%20fixture-6%20pages-2563EB?style=flat-square)
![Scope](https://img.shields.io/badge/RAG-Document%20scoped-7C3AED?style=flat-square)

On 27 November 2026, NovaMind AI was tested through its deployed, authenticated Research Workspace using a six-page searchable PDF containing fictional enterprise architecture, performance tables, billing data and incident records. All six scenarios passed the manual comparison with the source document. The responses displayed evidence and citations from the requested PDF; no unrelated document was shown in the six captured responses.

**Reproduce the test:** [ATLAS Enterprise AI Test Report (PDF)](docs/validation/atlas/ATLAS-Enterprise-AI-Test-Report.pdf). Upload it using an authorized User account, wait for indexing, and ask the questions below with the prefix `Using only ATLAS-Enterprise-AI-Test-Report.pdf,`.

| Scenario | Verified result | Outcome |
|---|---|---|
| Basic extraction | ATLAS-ENG-047, us-east-1, 48 users, 186 documents | PASS |
| Architecture extraction | Nova 2 Lite, Titan V2, 1024 dimensions, cosine distance, 4-minute indexing schedule | PASS |
| Structured table | All 8 benchmark values and 8 acceptance targets matched | PASS |
| Cost and arithmetic | All 9 cost line items; $76.00 total, $14.00 remaining, 84.44% budget used | PASS |
| Incident reasoning | 12 minutes, retrieval limit 9 → 7, 3 timeouts already counted, exact verification phrase | PASS |
| Missing information | Concurrent capacity, November bill and recovery RTO correctly reported as unavailable | PASS |

#### Source PDF vs. live agent response

| Original benchmark (page 3) | NovaMind AI — extracted benchmark |
|---|---|
| <img src="docs/validation/atlas/00-Source-PDF-Benchmark-Page.png" alt="Source PDF benchmark and targets" width="100%" /> | <img src="docs/validation/atlas/03-Benchmark-Table-Extraction.png" alt="Live research request and correctly extracted eight-row benchmark table" width="100%" /> |

*The table values (including 96.25% citation accuracy and zero unauthorized retrievals) are fictional inputs to the extraction test, not measured NovaMind performance or security outcomes.*

<details>
<summary><strong>View the other five live test responses</strong></summary>

#### Test 1 — Basic information extraction

Question: Tell me the project name, project reference, deployment region, number of authorized users and approved documents.

![Basic information extraction](docs/validation/atlas/01-Basic-Information-Extraction.png)

#### Test 2 — Technical architecture extraction

Question: Explain the technical architecture, including the foundation model, embedding model, vector dimensions, distance metric and indexing schedule.

![Technical architecture extraction](docs/validation/atlas/02-Technical-Architecture-Extraction.png)

#### Test 4 — Cost extraction and numerical reasoning

Question: Extract all nine AWS service costs, calculate the total monthly cost, remaining budget and percentage of budget used.

![AWS cost and budget reasoning](docs/validation/atlas/04-AWS-Cost-and-Budget-Reasoning.png)

#### Test 5 — Multi-page reasoning and exact identifier

Question: Explain incident ATLAS-INC-019, its duration, the retrieval configuration change and whether those failures were already included in the benchmark. Provide the exact verification phrase.

![Incident and exact identifier](docs/validation/atlas/05-Incident-and-Exact-Identifier.png)

#### Test 6 — Grounding and missing information

Question: What is the maximum supported concurrent-user capacity, November AWS bill and disaster recovery RTO?

![Missing information correctly identified](docs/validation/atlas/06-Missing-Information-Grounding.png)

</details>

**Scope and limitations:** 6/6 is the pass rate for this small, manually reviewed fixture-based test suite, not a universal accuracy or hallucination-free guarantee. The billing figures and operational settings are synthetic, not actual AWS charges or NovaMind configuration. The screenshots are cropped to show requests and answers without internal document IDs; the full live responses also displayed evidence and source citations. Raw LaTeX equation rendering, lengthy evidence excerpts and occasional duplicate citations remain minor presentation limitations. Scanned PDFs and OCR were not tested.

### Engineering highlights

- Integrated an AWS-native RAG system with a containerized, tool-enabled agent runtime.
- Implemented document ownership and lifecycle authorization at application and retrieval boundaries.
- Developed a measured observability interface for an agentic application.
- Used infrastructure as code, versioned deployments and evidence-based release checks.
- Preserved recovery assets and completed a controlled AWS teardown to reduce ongoing cloud costs.
- Diagnosed and corrected a document-scoping issue and a Chart.js resizing issue through targeted tests.

## 11. Known limitations and future work

- Missing-document authorization errors can display a misleading sign-in message.
- Broad, unscoped questions can retrieve unrelated evidence; relevance and grounding need additional evaluation.
- Scanned PDFs, OCR and complex document layouts have not been validated.
- Native AgentCore tracing showed no data in the observed console time range; the custom CloudWatch-backed dashboard is a separate monitoring view.
- CloudWatch alarms and DynamoDB deletion protection were not enabled in the observed development configuration.
- Enterprise-scale throughput, resilience, cost optimization and formal security testing are future work.
- Fresh-account deployment documentation and public repository packaging require review.

## 12. Author

**Built By Aamir** — AWS Generative AI, Agentic AI, Cloud Engineering and DevOps portfolio project.

[![GitHub](https://img.shields.io/badge/GitHub-aamir490-181717?style=for-the-badge&logo=github&logoColor=white)](https://github.com/aamir490)
[![LinkedIn](https://img.shields.io/badge/LinkedIn-Aamir%20Imran-0A66C2?style=for-the-badge&logo=linkedin&logoColor=white)](https://www.linkedin.com/in/aamir-imran)

---

<div align="center">

**NovaMind AI · Built By Aamir**

*Agentic intelligence. Grounded research. AWS-native engineering.*

</div>
