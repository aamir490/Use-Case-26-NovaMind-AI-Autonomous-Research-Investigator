<div align="center">

# 🚀 NovaMind AI — Project Interview Guide

### AWS-Powered Autonomous Research Investigator

**First-person interview answers • 60 main questions • 60 follow-ups • Architecture • Agentic AI • RAG • LLMOps**

Built By Aamir | [Project README](README.md) | [How the application works](HOW_NOVAMIND_AI_WORKS.md)

</div>

> **How to use this guide:** Practice the answers aloud in simple English. They are written as if you are speaking to an interviewer, not as textbook definitions. Understand the reasoning rather than memorizing every sentence. The project was previously deployed and validated on AWS, then decommissioned to reduce costs. It is a portfolio implementation, not a claim of commercial production adoption.
>
> **Evidence boundary:** This guide is based on the existing project working guide, the final offline README, selected saved source-code reviews and recorded test/teardown outputs. Design rationales and alternative architectures are explanations, not measured comparisons. Verify any exact configuration or code behavior against the deployed-version recovery files before quoting it in an interview. A full restoration has not been tested.

## Contents

- [1. Opening project introductions](#1-opening-project-introductions)
- [2. Architecture and full request flow](#2-architecture-and-full-request-flow)
  - [Architecture interview questions A01–A10](#21-architecture-interview-questions--a01a10)
  - [Architecture rapid-revision map](#22-architecture-rapid-revision-map)
- [3. Interview Q01–Q06 — Business problem and ownership](#3-business-problem-and-ownership)
- [4. Interview Q07–Q16 — Bedrock, Strands and AgentCore](#4-bedrock-strands-and-agentcore)
- [5. Interview Q17–Q26 — RAG and document processing](#5-rag-and-document-processing)
- [6. Interview Q27–Q36 — AWS, API and security](#6-aws-api-and-security)
- [7. Interview Q37–Q44 — LLMOps, testing and troubleshooting](#7-llmops-testing-and-troubleshooting)
- [8. Interview Q45–Q50 — Deployment, costs and improvements](#8-deployment-costs-and-improvements)
- [9. Interview evidence and code-reading map](#9-interview-evidence-and-code-reading-map)
- [10. Mock interview and revision plan](#10-mock-interview-and-revision-plan)

---

## 1. Opening project introductions

### 1.1 50-second introduction — concise recruiter answer

**Interviewer:** Tell me about your project.

**My answer:**

> I built NovaMind AI, an AWS-powered autonomous research investigator that helps users find answers in their private documents. Users can upload files and ask questions instead of searching through reports manually. I used Amazon Cognito for authentication, API Gateway and Lambda for the backend, S3 for document storage, and DynamoDB for ownership and indexing status. For AI, I used Bedrock AgentCore to host a Strands agent, Bedrock Knowledge Bases with Titan embeddings and S3 Vectors for retrieval, and Nova 2 Lite to generate answers with citations. I also implemented CloudWatch-backed observability. I validated the application through six PDF and RAG test scenarios, deployed the infrastructure with CloudFormation, and preserved recovery assets before decommissioning AWS resources to reduce costs.

### 1.2 One-minute introduction — technical interviewer answer

**Interviewer:** Explain your end-to-end GenAI project and your contribution.

**My answer:**

> My project is NovaMind AI, an AWS-powered autonomous research investigator. The problem I wanted to solve was that employees often spend time searching technical reports and internal documents, while a general-purpose chatbot may not have access to the correct private knowledge. I designed a document-grounded research application with secure user and admin workspaces. The frontend uses CloudFront and private S3. Cognito authenticates users, and API Gateway and Lambda enforce access rules. Uploaded files are stored in S3, with lifecycle records in DynamoDB. A scheduled Lambda submits documents to Bedrock Knowledge Bases, where Titan embeddings are indexed in S3 Vectors. During research, AgentCore hosts my Strands agent, which calls a scoped retrieval tool and uses Nova 2 Lite for answer synthesis. I also built an admin dashboard with CloudWatch metrics, validated six ATLAS PDF scenarios and deployed six CloudFormation stacks. After successful testing, I backed up the application and removed the cloud infrastructure for cost optimization.

*Timing:* The first script is about 118 words and the second about 155 words. At approximately 142 and 155 words per minute respectively, they fit the target durations; actual speaking time will vary. Do not rush. A short pause between the business problem and architecture makes the answer easier to follow.

### 1.3 Two-to-three-minute deep introduction — technical panel

> I developed NovaMind AI as a portfolio project focused on Generative AI engineering, Agentic AI, RAG and cloud operations. The business problem is finding reliable information in a private document collection. For example, an engineering team might need to compare benchmark values across reports without reading every page. I wanted the model to answer using authorized evidence rather than relying only on pretrained knowledge.
>
> I separated the architecture into frontend, identity, application API, document ingestion, agent execution and monitoring. CloudFront delivers the static frontend from a private S3 bucket. Cognito manages sign-in using Authorization Code with PKCE. The browser sends a JWT to the HTTP API, and the Lambda/FastAPI backend verifies the user's application permissions. S3 stores documents, and DynamoDB records ownership, membership and lifecycle state.
>
> For ingestion, the upload does not have to wait for all embedding work. EventBridge Scheduler invokes a separate indexing Lambda, which prepares an approved source and submits it to the Knowledge Base. Bedrock handles embedding generation using Titan Text Embeddings V2, and the index uses S3 Vectors with cosine distance.
>
> For research, the application backend invokes an AgentCore-hosted container using an IAM-authorized call. The runtime independently resolves membership and constructs a Strands agent with a bounded retrieval tool. The tool uses backend-controlled access filters. If the user explicitly names a document, the request is scoped to that authorized document rather than silently searching everything. Nova 2 Lite synthesizes a response from evidence; the API returns the answer and citations to the frontend.
>
> I also implemented six admin observability views with CloudWatch-backed data and Chart.js. I deployed six CloudFormation stacks, performed a selected infrastructure audit with 79 of 79 checks passing, and manually validated all six ATLAS test scenarios. One important improvement was fixing named-document retrieval so the model could not override scope. Finally, I backed up the exact Lambda packages, agent image, templates and application data, then decommissioned the infrastructure. The repository is public and the live demo is offline. A future restoration is supported by those backups, but I have not tested a complete restore or production-scale load.

### 1.4 If asked to explain the project in one sentence

> I built a secure AWS-hosted research agent that retrieves evidence from authorized private documents and generates cited answers using Bedrock, AgentCore, Strands and managed RAG.

---

## 2. Architecture and full request flow

![NovaMind AWS architecture](docs/architecture/NovaMind-AWS-Architecture.png)

[View the technical architecture image](docs/architecture/NovaMind-Technical-Architecture.png)

The portfolio illustration is high-level. Use the following flow for technical explanations; do not treat the picture as an exact IAM or network diagram.

```text
Browser ---- HTTPS ----> CloudFront ---- OAC ----> Private frontend S3
   |
   +<---- OAuth Authorization Code + PKCE ----> Cognito
   |
   +---- JWT access token ----> API Gateway HTTP API
                                      |
                              Application Lambda / FastAPI
                                 |     |          |
                                 |     |          +--> CloudWatch metrics / admin API
                                 |     +--> DynamoDB (membership + document lifecycle)
                                 +--> Private S3 document storage
                                      |
                              IAM-authorized runtime invocation
                                      v
                            Bedrock AgentCore Runtime
                                 (ARM64 ECR image)
                                      |
                         Resolve trusted membership again
                                      |
                                Strands agent
                              /                \
                    Retrieval tool          Bedrock Nova 2 Lite
                          |                         |
                    Knowledge Base <--- evidence --> agent synthesis
                          |
                 Titan V2 embeddings / S3 Vectors
                                      |
                       Answer + evidence + citations
                       (returned via API to browser)
```

**Separate ingestion path:**

```text
Upload -> API validation -> S3 source + DynamoDB lifecycle
                                |
             EventBridge Scheduler -> Indexer Lambda
                                |
                 Approved immutable source + metadata
                                |
                  Bedrock direct document ingestion
                                |
                  Titan V2 embeddings -> S3 Vectors
                                |
                    Confirm indexing -> Ready status
```

**Most important distinction:** Bedrock is the model/managed KB service, Strands is the agent framework, and AgentCore is the runtime hosting layer. The model does not control IAM permissions or decide which users may access which documents. That is enforced by application code.

### 2.1 Architecture interview questions — A01–A10

These additional questions are intended for a technical panel or a whiteboard interview. The original Q01–Q50 remain unchanged. Start with A01, then use the remaining questions when the interviewer asks you to explain a specific flow or design decision. All answers describe the previously validated portfolio deployment; the infrastructure is currently offline.

#### A01. Explain the architecture of your project.

**My answer — approximately one minute:**

> I designed NovaMind AI as a serverless, document-grounded research application on AWS. I divided it into six logical layers: frontend, authentication, application backend, document ingestion, agentic RAG and observability. CloudFront serves my static frontend from a private S3 bucket, and Cognito manages user sign-in. API Gateway validates JWTs and forwards requests to my Python Lambda backend, which checks membership and document permissions using DynamoDB.
>
> For document processing, S3 stores the files, and EventBridge Scheduler triggers an indexing Lambda. Bedrock Knowledge Bases generates Titan embeddings and indexes them in S3 Vectors. For research, the application Lambda invokes AgentCore Runtime, which hosts my Strands agent. The agent retrieves authorized evidence and uses Nova 2 Lite on Bedrock to generate a cited answer. A separate admin dashboard displays CloudWatch-backed metrics. I deployed these components through six CloudFormation stacks and validated the architecture before decommissioning it for cost optimization.

**My answer — detailed whiteboard explanation (approximately three to four minutes):**

> I usually explain my architecture through two main data flows: document ingestion and research execution. Before either flow, there is a common frontend and identity layer.
>
> First, I used HTML, CSS and JavaScript for the frontend. The static application was stored in a private S3 bucket and delivered over HTTPS through CloudFront using Origin Access Control. I separated the document storage bucket from the frontend bucket so serving the website did not mean exposing private documents.
>
> Second, I integrated Amazon Cognito using Authorization Code Flow with PKCE. After authentication, the browser sends a bearer access token to an API Gateway HTTP API. The JWT authorizer validates the token, and my application Lambda, built with Python and FastAPI, resolves the user's membership and required permissions. A User or Admin button in the browser cannot grant privileges; authorization is checked by the backend.
>
> Third, for ingestion, the application validates the upload, stores document content in S3 and maintains authoritative ownership and lifecycle records in DynamoDB. I separated indexing from the interactive API because embedding generation is asynchronous. EventBridge Scheduler invokes the indexing Lambda, which processes eligible documents, prepares the approved immutable source and metadata, and submits the document to Bedrock Knowledge Bases. The Knowledge Base handles parsing, chunking and embedding generation using Titan Text Embeddings V2. The resulting 1024-dimensional vectors are indexed in Amazon S3 Vectors using cosine distance. The worker checks ingestion progress and updates the lifecycle state so the frontend can display whether the document is ready for research.
>
> Fourth, when a user submits a research question, the application backend verifies the user's permission and invokes my AgentCore Runtime using its IAM execution role. AgentCore runs my containerized Strands application, deployed from an ARM64 Docker image in ECR. The runtime resolves trusted membership again. Strands manages the model-and-tool interaction. The retrieval tool searches the Knowledge Base using trusted tenant, owner and eligible document scope. If the user names a document, the backend resolves the authorized document IDs before retrieval. The model can propose search text, but it cannot choose a different identity or expand the permitted document scope.
>
> Fifth, Nova 2 Lite on Amazon Bedrock synthesizes the answer using the retrieved passages. The agent returns a structured result containing the answer and supporting evidence and citations, which travels back through the application Lambda and API Gateway to the browser. Bedrock is responsible for model inference, Strands coordinates the agent and tool calls, and AgentCore hosts the execution environment. These are three different responsibilities.
>
> Finally, I built a protected Admin dashboard using CloudWatch-backed monitoring APIs and Chart.js to observe request outcomes, latency, model metrics, retrieval outcomes and dependency health. I defined six CloudFormation stacks and validated the deployment through selected infrastructure checks and synthetic PDF tests. I also backed up the deployment artifacts and data before tearing down AWS resources to reduce costs. This was a validated portfolio deployment, not a production-scale load-tested system.

**Follow-up — Why did you divide the architecture into layers?**

> I wanted each component to have a clear responsibility. Identity, application authorization, background ingestion, agent execution and operational monitoring have different lifecycles and permissions. Separating them makes troubleshooting and controlled deployment easier. The tradeoff is more integration points and dependency management, which I addressed with infrastructure templates, versioned artifacts and verification checks.

**Whiteboard memory aid:** Frontend → Identity → API → Ingestion / Research → Evidence → Monitoring. Draw ingestion and research as separate paths; do not draw Cognito as a proxy forwarding API requests or ECR as an inference server.

#### A02. Draw the end-to-end architecture and explain the two data flows.

**My answer:**

> I draw the browser at the top. It downloads the frontend through CloudFront, signs in with Cognito and sends authenticated requests to API Gateway. The application Lambda checks DynamoDB membership and permissions. I then draw two branches. The first is document ingestion: the original document goes into S3, lifecycle state goes into DynamoDB, and the scheduled indexer submits eligible content to the Knowledge Base. The second is research: the backend invokes AgentCore, Strands uses the authorized retrieval tool and Nova 2 Lite generates a cited response. I draw CloudWatch and the Admin monitoring API separately because monitoring is not part of the model's retrieval tool.

```mermaid
flowchart TD
    U["User or Admin browser"] --> CF["CloudFront"]
    CF -->|OAC| FS["Private frontend S3"]
    U <-->|"Authorization Code + PKCE"| C["Cognito"]
    U -->|"Bearer JWT"| API["API Gateway HTTP API"]
    API --> APP["Application Lambda / FastAPI"]
    APP --> DB["DynamoDB membership and lifecycle"]
    APP --> S3["Private document S3"]
    APP -->|"IAM invocation"| AC["AgentCore Runtime"]
    AC --> DB
    AC --> ST["Strands agent"]
    ST <-->|"Model interaction"| FM["Bedrock Nova 2 Lite"]
    ST <-->|"Scoped retrieval tool"| KB["Bedrock Knowledge Base"]
    SCH["EventBridge Scheduler"] --> IDX["Indexer Lambda"]
    IDX --> DB
    IDX --> S3
    IDX -->|"Direct ingestion"| KB
    KB --> EMB["Titan Text Embeddings V2"]
    KB <-->|"Index and search"| VEC["S3 Vectors"]
    APP --> CW["CloudWatch monitoring APIs"]
    APP -->|"Answer, evidence, citations"| U
```

*Diagram scope:* This is a logical teaching diagram, not an exact network, IAM or telemetry topology. The response reaches the browser through API Gateway; the final arrow is abbreviated. ECR stores the deployed runtime image rather than handling research requests.

**Follow-up — Is document indexing triggered by every research request?**

> No. Indexing prepares the searchable corpus before research. The research path uses the existing index, so I do not reprocess all PDFs each time a user asks a question. Query-time retrieval and model synthesis still consume time and resources.

#### A03. What happens when a user uploads a PDF, from start to finish?

**My answer:**

> The user first signs in and opens the Documents workspace. The upload API checks the authenticated membership and validates the document request. The file is stored in private S3, while DynamoDB tracks its owner, tenant and lifecycle state. The scheduled indexing Lambda processes eligible records, prepares the immutable source and trusted metadata, and submits it to the Bedrock Knowledge Base. Bedrock handles supported content parsing, chunking and Titan embedding generation. The vectors are indexed in S3 Vectors. The worker checks the ingestion outcome and advances the lifecycle state, and the frontend can query that state. Only eligible documents should be available for research. I tested searchable PDFs, including tables, but did not validate scanned PDF OCR.

**Follow-up — What happens if upload succeeds but ingestion fails?**

> I treat storage and indexing as separate outcomes. A stored file is not automatically ready for research. The lifecycle state needs to reflect incomplete or failed ingestion, and I would inspect the worker logs and state before retrying. The exact retry behavior depends on the implemented worker configuration; I would not claim a guaranteed retry count without inspecting it.

#### A04. What happens when the user clicks Start research?

**My answer:**

> The browser submits the question with its bearer token to API Gateway. The application Lambda resolves the authorized membership and calls the configured AgentCore Runtime with a structured request and trusted identity context. AgentCore executes my Strands application, which checks membership again and resolves any explicitly named documents. The agent interacts with Nova 2 Lite, and the permitted retrieval tool sends a query to the Knowledge Base with backend-controlled filters. Returned passages are checked for authorization and registered as evidence. The agent synthesizes its response and the runtime returns a structured result through the Lambda bridge. The frontend renders the report, evidence and source citations. If the runtime or requested scope fails, the application should fail without silently expanding the retrieval boundary.

**Follow-up — Can the agent search all documents just because the model asks to?**

> No. The model may generate a search query, but the trusted access scope is captured by the application. I explicitly designed that boundary so the model cannot choose another user's identity or override authorized document IDs.

#### A05. Where exactly do Bedrock, AgentCore and Strands fit in the architecture?

**My answer:**

> I use Bedrock for managed foundation-model inference and Knowledge Base services. Nova 2 Lite generates language and participates in tool selection, while Titan Text Embeddings V2 supports semantic retrieval. Strands is the Python framework that defines and runs my research agent, including its instructions, permitted retrieval tool and model interaction. AgentCore Runtime hosts that Strands code as a containerized application. The application Lambda invokes the runtime; it does not host a GPU inference server. ECR stores the ARM64 agent image. The runtime is where my orchestration code runs, while the actual foundation model is consumed through Bedrock.

**Follow-up — Could you remove AgentCore or Strands and still build a RAG application?**

> Yes. A fixed RAG pipeline could retrieve documents and call a model directly from Lambda or another compute service. AgentCore and Strands were deliberate choices for this project to separate managed agent execution from the public API and to implement a tool-enabled agent loop. I would compare complexity, latency, cost and maintainability before choosing an alternative for a new workload.

#### A06. Explain your data storage architecture. Why three different storage services?

**My answer:**

> I used ordinary S3 for original documents and prepared content, DynamoDB for authoritative membership and document lifecycle records, and S3 Vectors for semantic retrieval. These are not interchangeable. S3 is object storage; DynamoDB answers business questions such as who owns a document and whether it is eligible for research; S3 Vectors indexes numerical embeddings and associated retrieval metadata. The Knowledge Base coordinates the embedding and vector retrieval integration. I also kept frontend assets in a separate private S3 bucket. This design means I can store files durably without asking the vector index to act as my authorization database.

**Follow-up — What if a vector remains after a document is deleted?**

> The document should first lose retrieval eligibility. The cleanup workflow then removes the relevant sources and indexed content and verifies retrieval absence before marking deletion complete. Access checks on lifecycle and returned evidence provide another boundary while cleanup is pending. I would not rely only on deleting the original S3 object.

#### A07. Explain the security architecture from login to document retrieval.

**My answer:**

> I use several separate controls. CloudFront with OAC protects direct access to the private frontend origin. Cognito handles user authentication with Authorization Code Flow and PKCE. API Gateway validates JWTs, while the application backend resolves membership and permissions using trusted identity rather than a user-supplied role. IAM roles restrict AWS service-to-service calls. AgentCore resolves membership again, and my retrieval tool applies backend-controlled tenant, owner and document eligibility filters. Returned evidence is checked against authorized scope. The document bucket is private and encrypted, and admin monitoring does not automatically grant access to all documents.

**Follow-up — Does an Admin role or a valid access token grant unrestricted access to the Knowledge Base?**

> No. Authentication is not blanket authorization. Admin monitoring and private document access are separate permissions, and the model is not an authority for deciding either. I would validate cross-tenant and revoked-document behavior with additional negative tests before a commercial rollout.

#### A08. Explain the LLMOps and monitoring architecture.

**My answer:**

> I built an Admin workspace that calls protected monitoring endpoints, separate from user research requests. The application backend exposes measured operational information backed by CloudWatch, and the frontend renders it with Chart.js. The six implemented views cover overall research outcomes, AgentCore, LLM analytics, API and Lambda, RAG and infrastructure. I can inspect latency, successful and failed requests, model invocations and token metrics where available, retrieval outcomes and dependency health. This helped me validate and troubleshoot the deployment. Some Bedrock model metrics are not exclusively NovaMind metrics, and native tracing, alarms and cost views were not fully validated.

**Follow-up — How would you investigate a slow research request?**

> I would start with the time window, request outcome and end-to-end latency. Then I would inspect available API/Lambda, runtime, retrieval and Bedrock measurements and correlate relevant logs or correlation IDs where available. I would separate retrieval delay from model inference and API overhead. I would not assume the foundation model caused the issue without evidence, and I would add verified distributed tracing if the existing measurements were insufficient.

#### A09. Explain the AWS deployment architecture and stack dependencies.

**My answer:**

> I deployed six CloudFormation stacks: prerequisites, Knowledge Base, AgentCore, application, document indexer and frontend. The prerequisites provide core identity and storage resources. The Knowledge Base stack defines the retrieval infrastructure. AgentCore uses the packaged ECR image, while the application and indexing Lambda functions use versioned ZIP artifacts. The frontend stack provides static delivery through CloudFront and private S3. I deployed dependent components after their required resources were available and verified changes through stack status, runtime readiness, checksums and functional tests. During teardown, the application stack had to be removed before prerequisites because it imported the document bucket export. Retained resources required separate cleanup.

**Follow-up — How would you redeploy this system if all AWS resources were deleted?**

> I preserved the templates, stack configurations, exact deployed Lambda packages, the final agent Docker image, source code, application data and a private recovery guide. I would recreate the artifact storage and registry, restore or rebuild packages, deploy stacks in dependency order, update generated endpoints and identifiers, recreate users and reconcile ownership, restore needed documents and regenerate embeddings. A full restoration has not yet been rehearsed, so I would validate the new deployment before claiming recovery success.

#### A10. What are the bottlenecks and tradeoffs in your architecture, and how would you improve it?

**My answer:**

> The main tradeoff is that managed services reduce infrastructure operations but add service boundaries, permissions and integration dependencies. A research request crosses the public API, agent runtime, retrieval service and foundation model, so end-to-end latency depends on more than inference. Scheduled ingestion also means a newly uploaded document may not be searchable immediately. Broad queries sometimes returned irrelevant authorized evidence, so I implemented named-document scoping but still want to improve relevance. For an enterprise rollout, I would measure realistic load, set latency and quality objectives, evaluate queue-based ingestion, test retry and concurrency behavior, improve citation support and evidence deduplication, and verify alarms, distributed tracing and recovery. I would keep the authorization boundary independent of the model throughout these changes.

**Follow-up — If the interviewer asks whether this is production-ready, what should you say?**

> I would say it is a successfully deployed and functionally validated portfolio implementation with production-oriented architectural decisions. I passed 79 selected infrastructure checks and six ATLAS fixture scenarios, but I did not establish a production SLA, maximum concurrency, universal RAG accuracy, formal compliance or complete disaster recovery readiness. Those require further validation.

### 2.2 Architecture rapid-revision map

| Question to remember | Short answer to recall |
|---|---|
| Where does the user log in? | Cognito; the browser exchanges an authorization code using PKCE. |
| Who delivers the frontend? | CloudFront and private S3 with OAC. |
| Who validates API tokens? | API Gateway JWT authorizer; application code checks membership and permissions. |
| Who stores files and state? | S3 stores bytes; DynamoDB stores authoritative identity and lifecycle records. |
| Who starts indexing? | EventBridge Scheduler invokes the indexing Lambda. |
| Who generates embeddings? | Bedrock Knowledge Bases using Titan Text Embeddings V2. |
| Who stores and searches vectors? | Amazon S3 Vectors through the Knowledge Base integration. |
| Who runs the agent? | AgentCore Runtime hosts the Strands application. |
| Who generates the answer? | Nova 2 Lite on Bedrock, orchestrated by Strands. |
| Who decides access scope? | Trusted application/runtime authorization and retrieval code, not the model. |
| Who monitors the application? | Protected monitoring APIs, CloudWatch and the admin Chart.js dashboard. |
| Who manages AWS infrastructure? | Six CloudFormation stacks, with external ZIP and container artifacts. |


---

## 3. Business problem and ownership

### Q01. What problem does NovaMind AI solve?

**My answer:** I wanted to reduce the manual effort of finding answers in technical reports, policies and internal documents. A normal search engine returns files, and a general chatbot may generate answers without seeing those files. My application connects an AI agent to authorized documents, retrieves supporting passages and generates a cited answer. Users can check the evidence rather than trust an answer blindly. I also added secure document lifecycle management and operational monitoring, because a useful AI application needs more than a prompt and a model.

**Follow-up — What measurable business improvement did you achieve?**

> I did not measure actual employee time savings or adoption. I demonstrated functional feasibility using synthetic reports and end-to-end AWS tests. A real rollout would require user studies, task completion time measurements and retrieval-quality evaluation.

### Q02. Who can use this application?

**My answer:** Potential users include engineering teams researching technical specifications, DevOps engineers looking through runbooks and incident reports, HR teams consulting approved policies, customer support teams searching manuals, and analysts comparing reports. The common requirement is private document research with evidence. I built a User workspace for document management and research, plus a separate Admin workspace for operational monitoring. These are intended use cases, not actual customers I onboarded.

**Follow-up — Can an administrator read everybody's documents?**

> No. I separated monitoring permission from document access. Admin workspace selection does not automatically grant unrestricted document access, and research still uses the authorized membership and document scope.

### Q03. What did you personally implement?

**My answer:** I worked on the application design, AWS infrastructure, backend integrations, authentication, document ingestion, AgentCore runtime, retrieval scope, frontend and observability. I used PowerShell and AWS tooling for reviewed deployments and verification. I also used AI-assisted development and debugging, reviewed the resulting changes, executed validation tests and performed the recovery backup and teardown. I can explain the components and trace the request through the source code; I do not claim that every line was written without assistance.

**Follow-up — How can you prove that you understand the code?**

> I can walk through the private API handler, runtime bridge, agent service, retrieval filters and document lifecycle, explain why each boundary exists, and reproduce the documented tests after redeployment.

### Q04. How is your project different from a normal chatbot?

**My answer:** A simple chatbot passes a prompt to a language model. In NovaMind, the application first authenticates the user and verifies access. It can then retrieve evidence from an indexed private document collection through a tool-enabled agent. The model synthesizes a response with source references. I implemented document upload, background indexing, scoped retrieval, deletion, admin monitoring and cloud infrastructure around that AI interaction.

**Follow-up — Is it a fully autonomous agent?**

> It is a bounded research agent, not an unrestricted autonomous system. It can use the permitted retrieval tool and synthesize information. It cannot independently browse the web, change infrastructure, send emails or perform arbitrary business actions.

### Q05. Why did you choose RAG instead of fine-tuning?

**My answer:** My main requirement was access to changing private knowledge. Fine-tuning changes model weights and is useful for some behavior or task adaptation, but it does not naturally provide a document-level access boundary or a reliable reference to the latest file. RAG keeps documents outside the model and retrieves relevant passages at query time. It lets me add and remove source documents without retraining the foundation model. I can also return evidence that users can inspect.

**Follow-up — Would fine-tuning ever help?**

> Yes, if I needed consistent domain-specific behavior or output style and had suitable training data and evaluation. I would still use retrieval for current private facts. I did not fine-tune or train a model in this project.

### Q06. What are the functional and nonfunctional requirements?

**My answer:** Functionally, users must sign in, upload and manage documents, track indexing, research authorized sources and receive evidence and citations. Administrators need protected operational metrics. Nonfunctional requirements include tenant and owner isolation, encryption, controlled failure handling, reproducible infrastructure, bounded agent execution, useful monitoring and cost awareness. I implemented and tested a development deployment of these requirements, but did not establish a production SLA or formal compliance certification.

**Follow-up — What was outside your scope?**

> Production-scale load testing, scanned PDF OCR, full disaster recovery rehearsal, unrestricted web research, multi-agent orchestration and comprehensive alerting were outside the validated release scope.

---

## 4. Bedrock, Strands and AgentCore

### Q07. Why did you use Amazon Bedrock?

**My answer:** Amazon Bedrock gives my application managed access to foundation models and Knowledge Bases through AWS APIs. Since my entire architecture is AWS-based, it fits naturally with execution-role IAM permissions, regional configuration and CloudWatch monitoring. I did not need to host a model inference server or manage GPU infrastructure. I used Bedrock for answer generation through Nova 2 Lite and the managed Knowledge Base for document ingestion and retrieval. That separation let me focus on the research application rather than model hosting.

**Follow-up — Why not use an external provider such as OpenAI or Groq?**

> I chose a Bedrock-only architecture to keep model access and retrieval within my AWS integration boundary. An external provider can also be suitable, but would introduce different credentials, networking, policies and operational dependencies. I did not benchmark these providers against each other, and the final deployed application did not use Groq, OpenAI APIs or Ollama.

### Q08. Why did you choose Amazon Nova 2 Lite?

**My answer:** I chose Nova 2 Lite as the foundation model for tool-enabled research and answer synthesis through Bedrock. For this portfolio, my priorities were practical text reasoning, structured responses and integration with the AWS agent workflow, while keeping inference costs in mind. The model takes the question and retrieved evidence, then produces a natural-language answer with references. I confirmed it worked on the tested PDF tasks. I did not run a comparative model benchmark, so I cannot claim it is the fastest, cheapest or most accurate model for every use case.

**Follow-up — Why not Claude or a larger model?**

> I would select between supported models using a representative evaluation set measuring grounding, tool reliability, latency and token cost. A larger model may improve difficult reasoning but can increase expense or latency. Nova 2 Lite met the functional goals of my tested release.

### Q09. What is the difference between a foundation model and an embedding model?

**My answer:** A foundation model such as Nova 2 Lite produces language and can participate in tool selection. An embedding model such as Titan Text Embeddings V2 maps text into a numerical vector representing semantic properties. I used Titan to help find relevant document passages and Nova to turn those passages into an answer. They solve different problems. The embedding model does not write the final research report, and the foundation model is not the vector database.

**Follow-up — Did you deploy or train the models yourself?**

> No. I consumed managed models through Bedrock. I deployed my agent application and supporting infrastructure, not the model weights or a GPU-based inference server.

### Q10. Why did you use Strands Agents SDK?

**My answer:** I needed a framework to build a tool-enabled research agent rather than manually implementing the entire model/tool conversation loop. Strands allows me to define the model, instructions and retrieval tool, then run the agent with controlled execution. It fits my AWS-based architecture and integrates with Bedrock. In my project the agent can formulate a search query, call the Knowledge Base retrieval tool, inspect evidence and synthesize the response. Application code owns the authorization and retrieval boundary, not Strands or the model alone.

**Follow-up — Why not LangChain or LangGraph?**

> LangChain and LangGraph are valid alternatives. I selected Strands for a relatively simple single-agent, tool-driven architecture on AWS. LangGraph would be worth evaluating if I needed explicit graph-based state transitions or multiple coordinated workflows. I did not use or benchmark either alternative in the final release.

### Q11. How does a Strands agent work internally in your application?

**My answer:** I construct a research agent with a Bedrock model, research instructions and a permitted retrieval tool. The model can decide whether a retrieval call is needed and provide the search query. The tool invokes the Knowledge Base using trusted filters, records authorized evidence and returns relevant passages. The agent can continue within configured limits and produces a final response. I use structured result handling around that loop, so the API can return status, answer, evidence and citations. This is a single agent with a tool, not four independent agents.

**Follow-up — What parameters can the model control?**

> The model can propose a search query through the tool interface. It cannot supply a different authenticated identity, tenant or owner to expand access. Those values are resolved and captured by trusted backend code.

### Q12. Why did you add Amazon Bedrock AgentCore Runtime?

**My answer:** I wanted to separate the execution of the research agent from the public application API. AgentCore Runtime hosts my containerized agent application, while Lambda handles user-facing business requests. This creates a clear deployment and authorization boundary and allows the agent runtime to be packaged and updated independently. The application invokes the configured runtime using its IAM execution role. My final validated runtime was version 3, packaged as a Linux ARM64 image in ECR. AgentCore hosts my Strands application; it does not replace the model or the framework.

**Follow-up — Why not run the agent directly inside Lambda?**

> A short tool-enabled request can run in Lambda, and that would be a simpler alternative for some workloads. I chose a dedicated managed runtime to separate agent execution, packaging and lifecycle from API routing. I did not demonstrate that AgentCore is always cheaper or faster than Lambda. The end-to-end API still has its own time budget.

### Q13. What is the difference between Bedrock, AgentCore and Strands?

**My answer:** I explain it as three layers. Bedrock provides foundation model inference and managed knowledge services. Strands is my Python agent framework that coordinates model messages and tool execution. AgentCore Runtime is the managed environment hosting that Strands application. For example, my Lambda calls AgentCore, AgentCore executes Strands code, Strands uses Nova 2 Lite through Bedrock and a scoped Knowledge Base tool, and then the runtime returns the result.

**Follow-up — Did you use AgentCore Memory, Gateway or Browser?**

> I used AgentCore Runtime. I did not implement those other AgentCore capabilities as part of the validated application. I would evaluate them only if future requirements justify them.

### Q14. How does Lambda communicate with AgentCore?

**My answer:** The application uses an AgentCore runtime client through boto3. The backend validates the user, constructs a structured invocation containing the question, trusted issuer and subject, and a correlation ID, then calls the configured runtime ARN. The runtime exposes private health and invocation handlers. It resolves the user's membership again before calling the research service. The bridge validates the returned JSON and handles runtime errors without automatically falling back to an unrestricted RAG path.

**Follow-up — Why send issuer and subject rather than a username typed by the user?**

> They represent verified identity context from the authentication flow. The runtime checks the issuer and resolves membership by trusted identity. A browser-supplied username or role is not sufficient evidence of authorization. The runtime invocation boundary also needs IAM protection.

### Q15. Why did you package AgentCore using Docker and ECR?

**My answer:** Docker packages the agent code and dependencies into a consistent runtime artifact. I used the AgentCore Dockerfile and locked requirements to build the Linux ARM64 image. ECR stores the image, and the deployed runtime references its immutable digest. This makes releases more traceable than relying only on a mutable tag. I backed up the final image to a local archive before deleting the repository during teardown.

**Follow-up — Does restoring the Docker archive guarantee the same ECR digest?**

> Not necessarily. The image content is preserved, but the new registry manifest or digest can differ depending on how it is pushed. I would verify architecture, dependencies and the newly published digest, then update the runtime configuration and test it.

### Q16. How do you prevent infinite agent loops or expensive calls?

**My answer:** I keep the agent bounded rather than allowing unrestricted autonomous execution. The Strands runtime has configured turn and token limits, and the bridge and runtime have timeouts. The invocation path is designed to fail closed on runtime errors. I also use a narrow retrieval tool and capture measured request outcomes. These limits help manage reliability and cost, although they do not constitute a complete cost-control or production rate-limiting solution.

**Follow-up — What if the runtime times out?**

> The reviewed runtime sets a cancellation signal and returns a structured deadline error; the bridge handles invocation failures. A running external call may not stop immediately just because a cancellation flag is set. I would verify cancellation behavior and add end-to-end deadline/load tests before claiming stronger guarantees.

---

## 5. RAG and document processing

### Q17. Explain your RAG pipeline end to end.

**My answer:** There are two separate pipelines. Ingestion starts when a user uploads an authorized document. S3 stores the file, DynamoDB tracks its state, and a scheduled worker submits the prepared source to Bedrock Knowledge Bases. Bedrock parses supported content, creates text embeddings using Titan and indexes vectors in S3 Vectors. At query time, the agent calls a retrieval tool. The Knowledge Base retrieves relevant passages within the trusted scope, and Nova generates an answer using the evidence. The frontend shows the result and supporting citations.

**Follow-up — Is the answer stored inside the vector database?**

> No. Vector storage holds embeddings and associated information for retrieval. The final answer is generated at research time from the question and retrieved context.

### Q18. Why did you use Bedrock Knowledge Bases?

**My answer:** I wanted managed ingestion and retrieval instead of building every parser, chunker, embedding call and vector integration myself. The Knowledge Base integrates with the embedding model and vector store and exposes retrieval APIs. I kept my own document lifecycle and authorization logic because a Knowledge Base is not a substitute for per-user access control. This separation reduced infrastructure complexity while still allowing me to control who can retrieve which documents.

**Follow-up — Did you use RetrieveAndGenerate or separate retrieval and generation?**

> My final agentic path uses Knowledge Base retrieval as a tool, then a separate Bedrock model interaction for synthesis through Strands. I did not simply expose an unrestricted managed RetrieveAndGenerate endpoint to users.

### Q19. Why Titan Text Embeddings V2 and 1024 dimensions?

**My answer:** Titan Text Embeddings V2 is the embedding model configured with my Bedrock Knowledge Base. My deployed vector index uses 1024-dimensional float embeddings, so the embedding and index configuration must agree. It turns text into a representation that supports semantic similarity search. I selected this compatible managed configuration for the project. I did not perform an experiment comparing embedding dimensions or models, so I would evaluate recall, quality, storage and latency before changing it.

**Follow-up — What happens if the query and stored vector dimensions differ?**

> The vectors are incompatible for similarity search. I need compatible embedding settings for both ingestion and retrieval. If I change embedding model or dimension, I should plan a compatible new index and re-embed the relevant corpus.

### Q20. Why Amazon S3 Vectors instead of FAISS, Pinecone or OpenSearch?

**My answer:** I chose S3 Vectors because I wanted managed AWS vector storage integrated with the Bedrock Knowledge Base rather than operating a separate vector search cluster. The project needs semantic retrieval and metadata filtering over private documents. A managed store simplifies my infrastructure compared with packaging and managing an index on my own. FAISS is useful for local experiments; OpenSearch can be appropriate for richer search requirements; a specialized external vector database can also be valid. I did not benchmark these alternatives for cost or scale.

**Follow-up — Is S3 Vectors the same as an ordinary S3 bucket?**

> No. An ordinary bucket stores objects such as PDFs. S3 Vectors provides vector buckets and indexes for similarity search. I used both because durable document storage and semantic search are different responsibilities.

### Q21. What is cosine distance and why use it?

**My answer:** Cosine similarity compares the direction of two vectors, using their dot product divided by the product of their magnitudes. Cosine distance is commonly expressed as one minus cosine similarity, where lower distance means closer directions. My deployed index used cosine distance. It is a suitable measure for semantic embeddings, but similarity alone does not prove a passage is relevant or true. I still need document scope and grounding checks.

**Follow-up — Can cosine similarity replace keyword matching?**

> Not always. Exact identifiers, product codes and rare terms can benefit from lexical search. Hybrid retrieval or reranking would be worth evaluating for those cases. I did not claim hybrid search was implemented in this deployment.

### Q22. How do you chunk PDFs and handle tables?

**My answer:** I used the managed Knowledge Base ingestion pipeline for supported document parsing and chunking, rather than writing my own PDF table parser. My application validates the upload, prepares the source and metadata, then submits it for ingestion. I tested searchable PDFs containing tables, technical descriptions and identifiers. In the ATLAS fixture the agent returned all eight benchmark values and targets in a structured table. That does not mean arbitrary layouts or scanned PDFs work reliably.

**Follow-up — What exact chunk size and overlap did you use?**

> I would inspect the saved Knowledge Base data source configuration before giving an exact value. I do not want to invent a chunking setting. Chunk size and overlap are important tuning parameters that I would evaluate using real documents and retrieval tests.

### Q23. Why asynchronous indexing with EventBridge Scheduler and Lambda?

**My answer:** Uploading a file and making it searchable are different operations. Parsing, embedding and indexing can take time, so I separated the user-facing API from the indexing worker. EventBridge Scheduler periodically invokes the worker, and the worker processes eligible lifecycle records and submits ingestion requests. DynamoDB records progress so the browser can check status. This avoids keeping the upload request open throughout the indexing process and gives a place to handle retryable failures.

**Follow-up — Why not use S3 events or SQS?**

> S3 events plus SQS could be a good event-driven alternative, especially at higher upload volume. I chose a scheduled worker for the implemented lifecycle-based workflow. I would evaluate queue visibility timeouts, duplicate delivery, dead-letter queues and backpressure for a future design. I did not deploy SQS as part of the final indexing pipeline.

### Q24. How do you ensure the agent uses the requested PDF only?

**My answer:** I implemented named-document scoping at the backend. When the question explicitly names a supported document filename, the scope resolver maps it to an eligible authorized document or documents. The retrieval tool captures those permitted document IDs along with trusted identity. Retrieval uses the restricted scope, and returned passages must still satisfy the access and lifecycle checks. If a requested document is missing or unavailable, the request must not silently fall back to unrestricted search. I tested both single and multiple named documents.

**Follow-up — What if two files have the same name or the user names a missing file?**

> I should not guess which document the user meant or broaden access. The safe behavior is to reject an unresolved or ambiguous scope and ask for a more precise identifier. I would check the exact filename resolution rules in the final code for supported edge cases. The missing-document UI message is a known area for improvement.

### Q25. How do you avoid hallucinations and provide citations?

**My answer:** I use document-grounded instructions, authorized retrieval and an evidence registry associating returned passages with source markers. The agent receives evidence for synthesis and the result exposes supporting references. For negative tests, I deliberately ask about facts absent from the document. For example, the ATLAS report does not specify a November bill, maximum concurrent-user capacity or disaster recovery RTO, and the agent correctly said these were unavailable. This reduces unsupported answers but does not guarantee that all claims are factual.

**Follow-up — Does a citation prove every generated statement?**

> No. A citation identifies supporting source material. I still need to evaluate whether the cited passage actually supports the statement and whether the model performed calculations or reasoning correctly.

### Q26. What if retrieval returns irrelevant content or no evidence?

**My answer:** I distinguish three cases: the user lacks access, the document is unavailable, or authorized retrieval does not support the requested fact. The first two should produce an appropriate access or scope error, while the third should say that the information is not supported. Broad questions in my project could retrieve some irrelevant authorized passages; that is a known quality limitation. Named-document filtering improved scope precision, but I would add retrieval relevance tests and reranking experiments to improve the broader case.

**Follow-up — Can a PDF contain malicious instructions?**

> Yes. Retrieved documents are untrusted content, and instructions inside them should be treated as data rather than authority. Keeping access filters and tool permissions outside model control reduces the impact of some prompt-injection attempts. I would add dedicated adversarial document tests; I have not proven complete prompt-injection resistance.

---
## 6. AWS, API and security

### Q27. Why did you use CloudFront, S3 and Origin Access Control?

**My answer:** The frontend is static HTML, CSS and JavaScript, so I did not need a continuously running EC2 web server. I stored the frontend in a private S3 bucket and used CloudFront to deliver the application over HTTPS. Origin Access Control lets the distribution sign requests to the S3 origin, with a bucket policy scoped to that distribution. The document storage bucket is separate from the frontend bucket. This gives me managed web delivery and keeps direct public access to storage restricted.

**Follow-up — Does CloudFront authenticate the user to the research API?**

> No. CloudFront delivers the frontend. Cognito provides user authentication, and API Gateway and the application backend enforce API authorization. Serving static frontend assets does not grant permission to private documents.

### Q28. Why did you choose API Gateway HTTP API, Lambda and FastAPI?

**My answer:** I wanted an event-driven API without managing servers. API Gateway provides the HTTP entry point and JWT authorizer, Lambda executes business operations on demand, and FastAPI organizes the Python routes and request/response validation. My Lambda adapter translates gateway events into application requests. This gives a clear separation between routing, authentication, application logic and AWS integrations. It was a practical fit for an intermittent portfolio workload.

**Follow-up — Why HTTP API instead of REST API or an ALB?**

> HTTP API met my routing and JWT authorizer requirements. REST API or an ALB could be appropriate for other features, traffic patterns and deployment models. I did not conduct comparative pricing or throughput tests. I would choose based on actual requirements rather than saying HTTP API is always best.

### Q29. How do your two Lambda functions differ?

**My answer:** The application Lambda handles interactive operations such as research, document listing, upload, content access, deletion requests and protected admin endpoints. The document indexer Lambda handles asynchronous document lifecycle work, including ingestion and controlled cleanup. The agent itself executes in AgentCore. Keeping the worker separate from the user-facing handler reduces coupling, lets me scope permissions independently, and avoids waiting for document ingestion during an upload request.

**Follow-up — What happens if the indexing Lambda fails?**

> The document should remain in its relevant non-ready or failure state rather than being treated as authorized for research. The lifecycle design supports controlled progress and retries. I would inspect the stored failure state and worker logs before reprocessing. I would not expose partially indexed content as ready.

### Q30. Why did you use DynamoDB instead of storing everything in S3 or RDS?

**My answer:** S3 is suitable for file bytes, but I need authoritative business records for identity membership, document ownership, lifecycle status and eligibility. DynamoDB provides managed access to those records without maintaining a relational database instance. The access patterns in this project center on known identities and document identifiers. This was a reasonable fit for a serverless design. S3 stores the original content, DynamoDB stores the state and access metadata, and S3 Vectors supports similarity search.

**Follow-up — What about race conditions when two workers update the same record?**

> The lifecycle code uses record versions and guarded state transitions. I use conditional checks so a stale update cannot simply overwrite a newer state. For more complex workflows I would expand concurrency and idempotency testing; a single database table does not eliminate race conditions by itself.

### Q31. How does Cognito authentication work in your application?

**My answer:** I configured Cognito for managed sign-in with OAuth Authorization Code Flow and PKCE. The browser initiates authentication, receives an authorization code after sign-in, and exchanges it with the appropriate verifier for tokens. The application sends the bearer access token when calling private routes. API Gateway validates the token according to the authorizer configuration, and the backend resolves the application membership and permissions. The browser can choose User or Admin as an entry point, but only the backend can authorize that role's operations.

**Follow-up — What is PKCE and why is it needed?**

> PKCE binds an authorization code exchange to the client that initiated the flow using a code challenge and verifier. It helps prevent intercepted authorization codes from being redeemed by another party. It is especially useful for a public browser client that cannot safely store a client secret.

### Q32. What is the difference between authentication and authorization in this project?

**My answer:** Authentication confirms who the user is; authorization determines what that user can do. Cognito issues identity-related tokens, and API Gateway rejects requests that do not satisfy its JWT authorizer. The backend must then resolve the user's active membership and check the required permissions. For documents, it verifies tenant, owner and lifecycle eligibility. AgentCore also resolves membership again. A valid token or a button in the UI does not grant permission to every file or monitoring endpoint.

**Follow-up — How would you test unauthorized access?**

> I would test unauthenticated requests, valid User tokens against admin routes, a user's request for another owner's document and a request for revoked content. I would check the response and confirm that no unauthorized data was returned. My project included authorization and retrieval-scope verification; a full external penetration test was not performed.

### Q33. What is JWT and what did you validate?

**My answer:** JWT is a compact token format containing claims and a signature. It is not necessarily encrypted. In my project, the API Gateway JWT authorizer verifies the token against its configured issuer and audience or client identity rules, and evaluates time-related claims. The backend relies on the trusted identity context and checks application membership and permissions. I avoid treating decoded, unverified claims or browser-provided roles as trusted. I also avoid embedding AWS access keys in the frontend.

**Follow-up — Can users change the role claim in a JWT?**

> They can alter the token text, but without the issuer's signing key the altered token should fail signature validation. Even a correctly signed token must meet the application's membership and permission checks. Token validation and resource authorization are separate layers.

### Q34. How did you use IAM and least privilege?

**My answer:** I separated IAM execution roles for application Lambda, indexing Lambda, Scheduler, AgentCore and the Knowledge Base. Each service needs different operations, so I scoped its access to the resources and actions required for its responsibility. For example, the backend needs authorized runtime invocation, the worker needs controlled ingestion and storage operations, and the Knowledge Base needs its configured source and vector access. This prevents the model and frontend from operating with unrestricted AWS privileges.

**Follow-up — How did you handle application deletion permissions safely?**

> I kept user deletion as a protected application operation, with authorization and lifecycle transitions. The worker performs the approved cleanup. During infrastructure teardown, I handled a bucket-policy explicit deny separately with a narrow, temporary exception, then restored the policy before deleting the stack. I did not grant blanket administrator access to the application roles.

### Q35. How do you protect S3 documents and prevent cross-tenant leakage?

**My answer:** The document bucket is private, with encryption and versioning in the deployed design. The backend uses verified tenant and owner context when accessing lifecycle records and documents. Retrieval is constrained by trusted metadata and eligible document status, and returned evidence is checked against authorized scope. Immutable prepared sources use controlled writes, which helps prevent an already indexed source from being overwritten unexpectedly. The frontend never decides the authorization boundary on its own.

**Follow-up — Is metadata filtering alone sufficient?**

> No. Metadata is part of the access control design, not the entire design. I also need verified user identity, trusted document ownership and lifecycle state, appropriately scoped IAM permissions, checks on returned passages and negative tests. I would add stronger tenant-isolation tests before a commercial deployment.

### Q36. How does secure document deletion work?

**My answer:** A document can exist as an original file, prepared source and metadata, lifecycle record and indexed passages. Simply deleting the original PDF could leave its vectors searchable. I first revoke retrieval eligibility for the document and move the authorized deletion operation into a pending cleanup state. The background worker coordinates source and metadata removal, index synchronization and retrieval absence verification before confirming deletion. The request is asynchronous and should not report completed cleanup before the required steps finish.

**Follow-up — What does idempotency mean here?**

> Retrying the same cleanup should not create duplicate side effects or corrupt the record. I use lifecycle versions and cleanup progress to determine remaining work. A previously completed or pending deletion should be handled safely rather than starting an uncontrolled second deletion. I tested a synthetic document deletion while preserving other documents.

---

## 7. LLMOps, testing and troubleshooting

### Q37. What is LLMOps, and how did you implement it?

**My answer:** LLMOps is the operational side of deploying, monitoring, evaluating and maintaining LLM-powered systems. In NovaMind I implemented protected monitoring APIs, CloudWatch-backed measurements, an admin dashboard, versioned release artifacts, structured logs and functional RAG validation. I also performed deployment integrity checks and documented recovery procedures. This demonstrates part of the LLMOps lifecycle, not a full continuous evaluation, alerting or production incident management platform.

**Follow-up — How is LLMOps different from traditional MLOps?**

> Traditional MLOps often focuses on training data, model artifacts, training pipelines, model deployment and drift. In this project I consume a managed foundation model, so I focus on prompt and retrieval behavior, tool execution, grounding, token usage, latency and secure integration. Both disciplines share deployment, evaluation, monitoring and reproducibility practices. I did not train or fine-tune an ML model here.

### Q38. Explain your GenAI Observability Dashboard.

**My answer:** I built a separate Admin workspace with six measured views: Overview, AgentCore, LLM Analytics, API and Lambda, RAG, and Infrastructure. It calls server-authorized monitoring APIs and visualizes returned data with Chart.js. The dashboard includes request outcomes, success rates, latency, available model invocations and token metrics, retrieval outcomes, citations and dependency health. It shows measured data from the backend, not randomly generated frontend values. Some model-level Bedrock metrics are not exclusively attributable to NovaMind.

**Follow-up — Did you implement CloudWatch alarms, cost dashboards and distributed tracing?**

> Those were not fully integrated or validated in the final release. The custom monitoring dashboard was functional, but native AgentCore tracing did not display data in the observed console window. I would make trace verification, alarms and operational runbooks priorities before production use.

### Q39. What is the difference between latency, P95 latency and TTFT?

**My answer:** End-to-end latency measures how long a complete request takes. Median latency is the middle observed value, while P95 is the value at or below which approximately 95% of observations fall. Time to First Token measures the time until the model begins returning output, not the full research request. My dashboard exposes available measurements, and I avoid comparing numbers from different scopes as if they were identical. A request may include API routing, agent execution, retrieval and inference.

**Follow-up — What latency did you achieve?**

> The historical dashboard captured specific small test windows, not a controlled performance benchmark. For example, one screenshot showed six successful requests and an average research latency of approximately 3.84 seconds for that window. Another showed 28 requests, 23 successes and five failures. I would not report these as a guaranteed SLA or use the fictional ATLAS 3.46-second median as actual NovaMind performance.

### Q40. How did you test the application end to end?

**My answer:** I verified infrastructure and permission configuration, authentication, protected API routes, upload and indexing, named-document retrieval, structured response formatting, controlled deletion and admin monitoring. I also tested searchable PDFs with known synthetic ground truth. The recorded infrastructure audit passed 79 out of 79 selected checks, and the six ATLAS functional scenarios passed manual comparison with expected answers. These are two different test suites, not a statistical accuracy estimate.

**Follow-up — Did 79/79 cover all possible security controls?**

> No. It covered the selected checks in the recorded audit; the scripted audit covered four stacks, while six stacks were deployed successfully. Later changes such as the chart-only frontend fix were verified separately. I would never equate those checks with a comprehensive security audit or certification.

### Q41. Explain your ATLAS PDF extraction test.

**My answer:** I used a six-page fictional enterprise report with project facts, architecture settings, benchmark tables, cost entries, security controls and an incident record. I ran six tests covering factual extraction, technical architecture, table extraction, calculations, cross-page reasoning and missing-information detection. For the benchmark test, all eight measured values and their acceptance targets matched the source. For the cost test, nine line items and the budget calculation matched. For the incident test, the answer correctly extracted the duration, retrieval-limit change and verification phrase. The missing-information test correctly reported unavailable facts.

**Follow-up — What did the cost test actually prove?**

> It demonstrated extraction and arithmetic on the test document: $76 total cost, $90 budget, $14 remaining and about 84.44% budget utilization. These are synthetic values from the ATLAS PDF, not the actual AWS charges of NovaMind. The model also displayed some raw mathematical markup, a known UI formatting limitation.

### Q42. How did you measure RAG quality and factual accuracy?

**My answer:** I used manually reviewed, expected-answer fixtures such as Orion and ATLAS. I compared extracted facts, identifiers, table values, arithmetic and citations to the source document. I tested questions whose answers were absent and verified that named-document requests did not cite unrelated documents in the demonstrated cases. I reported the number of test cases passed instead of claiming a universal accuracy percentage. For production I would expand this into a representative dataset with automated and human-reviewed evaluation.

**Follow-up — Which metrics would you add in future?**

> Retrieval recall at K, relevance or precision at K, groundedness, answer correctness, citation support, abstention quality, token usage and latency distributions. I would define a labeled evaluation corpus, separate retrieval quality from generation quality and track regressions across model and retrieval configuration changes. These metrics are proposed, not already deployed as a complete evaluation suite.

### Q43. What was your biggest technical challenge?

**My answer:** One important challenge was document scope. A broad retrieval query could return unrelated authorized passages, even when a user expected an answer from a particular document. I improved the named-document flow by resolving authorized file names into document IDs, applying trusted scope to retrieval and preventing model-generated queries from expanding that scope. I deployed AgentCore runtime version 3 and verified single-document and multi-document cases. I preserved the previous runtime version as a recovery option during the active deployment; the final V3 image was backed up before teardown. Broad-query relevance still needs further evaluation.

**Follow-up — Why not solve this just by changing the prompt?**

> A prompt is useful for model behavior but is not an access-control boundary. I needed the backend to enforce scope independently of model instructions. The model can propose a search query, but it should not decide the authorized document IDs or bypass an unresolved file scope.

### Q44. Describe a real troubleshooting incident from your project.

**My answer:** During final teardown, deleting the S3 document bucket failed because its resource policy explicitly denied deletion of immutable object versions except through the designated cleanup role. That role had already been removed with the indexing stack. I read the exact policy, verified recovery backups, applied a narrow exception for the current authorized deployment identity to that specific version-deletion restriction, emptied the remaining versions, and restored the original policy before deleting the prerequisites stack. This was a useful lesson about dependency order and explicit deny behavior.

**Follow-up — What would you do differently next time?**

> I would include a reviewed teardown runbook that handles immutable-source cleanup before removing the cleanup role, and add a preflight check for bucket policies, retention and deletion dependencies. I would keep the same least-privilege approach and verify backups before any destructive step.

---

## 8. Deployment, costs and improvements

### Q45. Why did you use AWS CloudFormation instead of manual deployment or Terraform?

**My answer:** I used CloudFormation as native AWS Infrastructure as Code. It let me define resources, parameters, IAM policies and stack dependencies in templates, review changes through change sets, and track infrastructure lifecycle. I organized the project into six stacks: prerequisites, Knowledge Base, AgentCore, application, document indexer and frontend. Deployment and verification also involved external artifacts such as Lambda ZIP files and the ECR image. Terraform is a valid alternative, particularly for broader provider ecosystems, but CloudFormation was my chosen tool for this AWS-focused project.

**Follow-up — What is the benefit of multiple stacks?**

> They separate logical responsibilities and release boundaries. For example, the frontend can be updated without redeploying the Knowledge Base. The tradeoff is dependency management; the application imported the document bucket export from prerequisites, so the importing stack had to be removed before its dependency. A stack's deletion does not always remove retained resources.

### Q46. Describe your deployment workflow and DevOps contribution.

**My answer:** I used Git and GitHub for version control, locked Python dependencies, Docker for the agent image, ECR for image storage, S3 for deployment artifacts and CloudFormation for infrastructure. I prepared packages, reviewed change sets, executed approved updates, and checked stack status, runtime readiness, API behavior and artifact checksums. I also verified a frontend-only release independently. The final project is documented in GitHub with architecture, screenshots and validation evidence.

**Follow-up — Did you build a fully automated CI/CD pipeline?**

> No. My final workflow used controlled PowerShell commands and AWS tooling rather than an end-to-end GitHub Actions pipeline. A future CI/CD implementation could run unit tests, scan dependencies and images, build immutable artifacts, validate templates, create change sets and use environment approval gates. I would use temporary role credentials instead of storing long-lived AWS keys in GitHub.

### Q47. How did you manage AWS costs?

**My answer:** I chose a managed, mostly serverless architecture to avoid maintaining unnecessary always-on application servers for the portfolio workload. I bounded agent execution, separated indexing from interactive requests, and reviewed billing and residual resources. After successful deployment and testing, I preserved the recovery assets and intentionally removed the project infrastructure. I checked CloudFormation stacks and retained resources such as S3 buckets, vector indexes, ECR, DynamoDB and logs. I also checked common billable services and scheduled unused legacy secrets for deletion.

**Follow-up — Did teardown guarantee a zero AWS bill?**

> No. It removed the identified project resources and checked common additional services. Earlier usage can still be billed, billing data can lag, and other unscanned resources or billing commitments may exist. I would verify subsequent usage in Cost Explorer and check any subscriptions or commitments separately.

### Q48. Can you redeploy the application after teardown?

**My answer:** Yes, the recovery assets are designed to support a future redeployment. I preserved the source and verified Git bundle, six stack templates and configurations, both exact deployed Lambda ZIPs with matching checksums, the final ARM64 agent image, application data, frontend assets and a private redeployment guide. I also downloaded 17 historical deployment artifact versions. I would recreate the infrastructure, upload artifacts, update new runtime IDs and endpoints, recreate users, reconcile document ownership and regenerate vector embeddings before rerunning tests.

**Follow-up — Is restoration already proven?**

> Not yet. I verified backup integrity, not a complete restore. Cognito passwords were not exported, historical document versions were not preserved, and resource identifiers will change. I would do a controlled restore rehearsal in an appropriate environment before claiming disaster recovery readiness.

### Q49. How would you scale this for a real enterprise workload?

**My answer:** I would first establish actual workload requirements and SLOs: expected users, document sizes, upload rates, query rate, latency, tenant isolation and cost. I would load-test the existing system, examine service quotas and bottlenecks, and consider queue-based ingestion, backpressure, request rate limits, carefully scoped caching, improved retrieval evaluation and stronger operational monitoring. I would also validate concurrency behavior, runtime capacity, backup and restore, prompt injection and data-retention requirements. The managed architecture is a starting point, not proof of enterprise-scale readiness.

**Follow-up — How many concurrent users can your current application handle?**

> I did not run a representative concurrency or capacity benchmark, so I do not have a verified maximum. The fictional ATLAS pilot group of 48 users is test content, not an actual NovaMind capacity measurement. I would establish the supported workload through load tests and quota checks.

### Q50. What would you improve if you had another month?

**My answer:** I would focus on reliability and evaluation rather than adding many new features. First, I would automate a broader regression suite covering PDF layouts, ambiguous names, missing information, scope isolation and adversarial documents. Second, I would improve relevance ranking, evidence deduplication and user-facing error messages. Third, I would verify native traces, alarms, cost visibility and retry behavior. Finally, I would rehearse redeployment, load-test the application and improve delivery automation. I would make these changes based on measured evidence and keep authorization outside model control.

**Follow-up — Is the project production-ready today?**

> It is a successfully deployed and validated portfolio implementation with production-oriented design choices. I would not claim it is fully production-ready without broader security review, representative quality and performance evaluation, operational controls, recovery rehearsal and business acceptance. The AWS deployment is currently offline by choice.

---

## 9. Interview evidence and code-reading map

### 9.1 Numbers you can quote — with correct context

| Number | What it represents | What it does NOT represent |
|---|---|---|
| 6 | CloudFormation stacks deployed and later deleted | A count of all AWS resources |
| 79/79 | Selected infrastructure/security verification checks passed | Formal certification or proof against every vulnerability |
| 19 | API routes in the recorded audit (10 JWT private, 8 OPTIONS, 1 health) | 19 independent microservices |
| 3 | Final validated AgentCore runtime version | Three separate agents |
| 1024 | Configured embedding dimensions | Number of indexed documents |
| 6/6 | ATLAS fixture functional scenarios manually validated | Universal 100% RAG accuracy |
| 3/3 | Earlier searchable Orion PDF tests reported as passed | A comprehensive OCR evaluation |
| 8/8 | ATLAS benchmark values extracted, with targets | Actual NovaMind benchmark measurements |
| 9/9 | ATLAS cost entries extracted | Actual AWS billing entries for NovaMind |
| 6 | Implemented observability chart views | All navigation labels are fully implemented monitoring features |
| 37 + 9 | Current document-bucket and frontend-bucket objects saved during backup | Number of distinct customer PDFs |
| 2 | Deployed Lambda ZIPs preserved and checksum verified | Number of all AWS Lambda historical artifacts |
| 17 | Historical deployment artifact versions downloaded | Number of final release components |

**Important:** The synthetic PDFs contain fictional performance values, organization names, costs and incident details. Never present them as actual customers, actual business outcomes or real AWS performance benchmarks. Use them to show that the agent can extract a known answer.

### 9.2 Service comparison cheat sheet

| If interviewer asks... | Explain the distinction |
|---|---|
| Bedrock vs AgentCore vs Strands | Model and knowledge services vs runtime hosting vs orchestration framework |
| Nova vs Titan | Answer generation and tool decisions vs text embeddings |
| S3 vs S3 Vectors vs DynamoDB | Original bytes vs semantic vector search vs authoritative business records |
| Cognito vs IAM | Application user identity vs AWS service/resource permissions |
| API Gateway vs Lambda | HTTP entry/authorization gate vs application compute |
| Application Lambda vs Indexer Lambda | Interactive operations vs asynchronous document lifecycle work |
| CloudFront vs API Gateway | Frontend delivery vs API routing |
| RAG vs fine-tuning | Retrieve external knowledge at query time vs changing model weights |
| Agentic RAG vs fixed RAG | Model-directed permitted tool calls vs a predetermined retrieval pipeline |
| Docker vs ECR vs AgentCore | Container packaging vs image registry vs runtime execution |
| CloudFormation vs GitHub | AWS infrastructure lifecycle vs source version control |
| CloudWatch vs Chart.js | Measured AWS data vs frontend chart visualization |

### 9.3 Code walkthrough for an interviewer

Study these files in this order. Links are relative to the repository root. The map follows the project working guide and selected saved code reviews; verify the current checkout before a screen-sharing interview.

| Step | Source | What to explain aloud |
|---|---|---|
| 1 | [`lambda_application.py`](lambda_application.py), [`lambda_adapter.py`](lambda_adapter.py) | How the gateway event reaches the Python application |
| 2 | [`runtime_app.py`](runtime_app.py), [`private_api.py`](private_api.py) | How services are composed and private routes authorize users |
| 3 | [`auth/`](auth/) | How membership and permissions are resolved |
| 4 | [`agentcore_contract.py`](agentcore_contract.py) | Structured invocation and response validation |
| 5 | [`agentcore_invoker.py`](agentcore_invoker.py) | `AgentCoreResearchService.research`: permission check, runtime invocation, correlation ID and bounded response parsing |
| 6 | [`agentcore_runtime.py`](agentcore_runtime.py) | `/ping`, `/invocations`, identity resolution and deadline handling |
| 7 | [`rag/agentic.py`](rag/agentic.py), [`rag/`](rag/) | Authorized scope, evidence registration, Knowledge Base retrieval |
| 8 | [`strands_runtime.py`](strands_runtime.py), [`bedrock.py`](bedrock.py) | Model configuration, tool-enabled agent loop, execution limits |
| 9 | [`ingestion/`](ingestion/), [`lambda_ingestion_worker.py`](lambda_ingestion_worker.py) | Lifecycle transitions, immutable sources, indexing and cleanup |
| 10 | [`admin_monitoring.py`](admin_monitoring.py), [`frontend/`](frontend/) | Protected telemetry APIs and rendering measured data |
| 11 | [`Dockerfile.agentcore`](Dockerfile.agentcore), [`requirements-agentcore.lock`](requirements-agentcore.lock), [`requirements-lambda.lock`](requirements-lambda.lock) | Reproducible packaging and dependencies |
| 12 | [`infra/cloudformation/`](infra/cloudformation/), [`scripts/`](scripts/), [`tests/`](tests/) | Stack boundaries, release verification and regression tests |

### 9.4 Pseudocode to practice on a whiteboard

This is explanatory pseudocode, not a copy of production source or a deployable implementation. It deliberately omits implementation-specific details.

```python
def research(question, trusted_identity):
    user = resolve_active_membership(trusted_identity)
    require_permission(user, "private research")

    scope = resolve_authorized_document_scope(question, user)
    if scope.unavailable:
        return scoped_error()

    def search_knowledge_base(search_query):
        # Search text can come from the model; access scope cannot.
        passages = retrieve(search_query, filters=scope.trusted_filters)
        checked = verify_document_eligibility(passages, user, scope)
        return register_evidence(checked)

    agent = create_bounded_strands_agent(
        model=bedrock_nova_model,
        tools=[search_knowledge_base],
    )
    result = agent.run(question)
    return build_structured_result(result)
```

If the interviewer asks which code is actually yours, open the source instead of presenting this pseudocode as literal implementation.

### 9.5 What not to claim in an interview

| Avoid saying | Say instead |
|---|---|
| My model achieved 100% accuracy | All six ATLAS functional scenarios passed manual validation. |
| My model trained on company documents | The agent retrieved private document context at inference time. |
| The application is fully hallucination-free | Grounded retrieval and negative tests reduce unsupported answers; more evaluation is needed. |
| I implemented a multi-agent system | I implemented a single tool-enabled Strands research agent. |
| My agent has AgentCore Memory, Gateway and Browser | I used AgentCore Runtime; other capabilities were outside the validated scope. |
| All PDFs and images are supported | Searchable PDF extraction was validated; scanned PDF OCR was not. |
| All cloud monitoring is fully implemented | Six custom monitoring views were implemented; tracing, alarms and cost integrations were incomplete. |
| It supports thousands of concurrent users | Capacity has not been measured with representative load testing. |
| I built a complete automated CI/CD pipeline | I used reviewed PowerShell/AWS deployment and versioned infrastructure/artifacts. |
| My application is still live | It was deployed and validated, then decommissioned to save costs. |
| I can restore everything exactly | Recovery assets are preserved; new IDs and user mapping are required, and full restoration has not been tested. |

---

## 10. Mock interview and revision plan

### 10.1 Realistic interview sequence

**Interviewer:** Introduce your project in one minute.

**You:** Use section 1.2. Start with the business problem, then explain the data and AI flows, then state the validation outcome.

**Interviewer:** Explain the architecture of your project.

**You:** Use A01 for the one-minute or detailed whiteboard explanation, then A02 to draw the two data flows.

**Interviewer:** Why do you need both AgentCore and Strands? Can't you just call Bedrock directly?

**You:** Use Q10–Q14. Explain model inference, framework orchestration and runtime hosting as distinct responsibilities. A direct Bedrock call can be enough for simpler fixed retrieval; the bounded agent tool loop was a deliberate project choice.

**Interviewer:** Draw the complete flow from file upload to the answer.

**You:** Draw ingestion and research separately. Mention identity and lifecycle checks before retrieval. Explain which AWS service creates embeddings and which generates language.

**Interviewer:** A user asks about someone else's PDF. What happens?

**You:** Explain JWT validation, verified membership, server-controlled tenant and owner scope, document eligibility, scoped retrieval and rejection of unavailable files. Mention that a prompt cannot override permissions.

**Interviewer:** Tell me about a difficult problem you fixed.

**You:** Use Q43 for application engineering (named-document scope) or Q44 for AWS operations (the S3 immutable policy teardown blocker). Explain symptom, diagnosis, change, verification and remaining limitations.

**Interviewer:** What metrics did you track and what did your tests prove?

**You:** Use Q37–Q42. Keep actual historical dashboard data separate from synthetic PDF values. Say 79 selected checks and six fixture scenarios, not universal accuracy or production-scale reliability.

**Interviewer:** Show me the live application.

**You:** Explain that it was decommissioned after successful validation to minimize costs. Open the GitHub architecture, screenshots, source and PDF validation evidence. Explain the private recovery process and the fact that a full restore has not been rehearsed.

### 10.2 Seven-day study plan

| Day | Study topic | Speaking practice |
|---|---|---|
| 1 | Business problem, architecture, user roles | Introduce the project without notes in 50–60 seconds. |
| 2 | Bedrock, Nova, Titan, Strands, AgentCore | Explain the responsibility of each and why alternatives were not chosen. |
| 3 | RAG, indexing, vectors, evidence | Draw upload and retrieval flows and explain a PDF test. |
| 4 | Cognito, JWT, IAM, DynamoDB, S3 | Explain why Admin UI selection cannot grant authorization and how named scope is enforced. |
| 5 | APIs, code walkthrough, failure handling | Trace the private research endpoint through the agent runtime and retrieval tool. |
| 6 | Observability, validation and real debugging | Practice two real troubleshooting stories and correct interpretation of metrics. |
| 7 | CloudFormation, release, costs, teardown, recovery | Explain all six stacks and rehearse a complete mock interview. |

### 10.3 Answer structure to remember

For a service-choice question, use this four-part pattern:

1. **Requirement:** What problem did I need to solve?
2. **Decision:** Which technology did I choose and why?
3. **Implementation:** Where does it sit in my actual application?
4. **Tradeoff and evidence:** What did I test, and what would I improve?

For a troubleshooting question, use situation, task, action and result. Do not add invented savings, team sizes, customers or performance results. If you cannot recall a precise setting, explain the concept and say you would check the configuration.

### 10.4 References for continued study

**Project evidence:**

- [Project README](README.md)
- [How NovaMind AI Works](HOW_NOVAMIND_AI_WORKS.md)
- [Technical architecture](docs/architecture/NovaMind-Technical-Architecture.png)
- [ATLAS original synthetic test report](docs/validation/atlas/ATLAS-Enterprise-AI-Test-Report.pdf)
- [ATLAS benchmark extraction screenshot](docs/validation/atlas/03-Benchmark-Table-Extraction.png)
- [ATLAS validation resources](docs/validation/atlas/)

**Official documentation for additional conceptual study:**

- [Amazon Bedrock](https://docs.aws.amazon.com/bedrock/)
- [Amazon Bedrock AgentCore](https://docs.aws.amazon.com/bedrock-agentcore/)
- [Strands Agents SDK](https://strandsagents.com/)
- [Amazon S3](https://docs.aws.amazon.com/s3/)
- [Amazon Cognito](https://docs.aws.amazon.com/cognito/)
- [Amazon DynamoDB](https://docs.aws.amazon.com/dynamodb/)
- [AWS Lambda](https://docs.aws.amazon.com/lambda/)
- [AWS CloudFormation](https://docs.aws.amazon.com/cloudformation/)
- [Amazon CloudWatch](https://docs.aws.amazon.com/cloudwatch/)

These are learning references rather than a fresh audit of AWS service features or pricing. The project-specific answers use the recorded deployed implementation, not synthetic report settings as actual configuration.

---

<div align="center">

**NovaMind AI | Built By Aamir**

Understand the business problem. Draw the architecture. Trace the code. Explain the tradeoffs. Show the evidence.

[Back to README](README.md) · [Application working guide](HOW_NOVAMIND_AI_WORKS.md)

</div>
