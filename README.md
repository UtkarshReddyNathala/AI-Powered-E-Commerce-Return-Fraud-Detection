# ReturnGuard – AI-Powered Return & Refund Fraud Detection

ReturnGuard is an AI-powered e-commerce return review system that combines **multi-agent AI, machine learning, image similarity, RAG and policy-based governance** to detect suspicious return requests and support faster, safer decisions.

It analyses customer history, return policies, product images and behavioural signals before recommending whether a return should be approved, denied or escalated for human review.

**Key Highlights**
- Multi-agent investigation using LangGraph.
- Approximately **25 seconds** for return processing.
- ML-based fraud risk prediction.
- Product image matching using CLIP and cosine similarity.
- Policy retrieval using RAG and Qdrant.
- Four configurable automation levels.
- Human-in-the-loop review, authentication and audit tracking.

## System Architecture

![ReturnGuard System Architecture](docs/architecture.png)

The system consists of three main application components:

| Component | Technology | Responsibility |
|---|---|---|
| Frontend | Next.js, React, TypeScript | Customer portal and reviewer dashboard |
| Backend | FastAPI, Python | APIs, authentication, database operations and job creation |
| AI Worker | Python, LangGraph | Background AI investigation, ML, RAG and governance |

**Supporting infrastructure:** PostgreSQL, Redis, ARQ, Qdrant, MinIO, Keycloak, HashiCorp Vault, OPA, IBM ContextForge, Bifrost, Langfuse, Prometheus and Grafana.

## How a Return Is Reviewed

```mermaid
flowchart TD
    C[Customer submits a return<br/>with a photo] --> API[FastAPI backend]
    API --> Q[(Redis queue)]
    Q --> DQ{Data-quality check}
    DQ -- not enough data --> GG
    DQ -- ok --> PL[Planner]
    PL --> IN[Intake]
    IN --> PO[Policy<br/>RAG on Qdrant]
    PO -- photo to check --> IM[Image<br/>CLIP + AI detector]
    PO -- no photo check --> BE
    IM --> BE[Behaviour<br/>risk model + ring check]
    BE --> DE[Decision]
    DE --> CR[Critic]
    CR --> EX[Explanation]
    EX --> GG{Governance Gate<br/>OPA rules}
    GG -- safe and allowed --> AA[Auto-approved]
    GG -- everything else --> HR[Human reviewer<br/>dashboard]
```

### Workflow Summary

| Step | Process |
|---|---|
| 1. Return submission | Customer submits return details and a product photo. |
| 2. Validation & storage | FastAPI validates the request; PostgreSQL stores the data and MinIO stores images. |
| 3. Background processing | Redis queues the review job; the ARQ Worker picks it up asynchronously. |
| 4. Investigation | LangGraph coordinates the agents using shared workflow state. |
| 5. Evidence analysis | Agents check order details, policies, images and customer behaviour. |
| 6. Decision & review | Decision Agent proposes an outcome; Critic independently checks it. |
| 7. Governance | OPA determines whether automatic approval is permitted. |
| 8. Final handling | Eligible returns are auto-approved; other cases go to a human reviewer. |

## AI Agents and Their Responsibilities

| Agent | Responsibility |
|---|---|
| Data Quality | Checks whether required return information is available |
| Planner | Creates the investigation plan |
| Intake | Retrieves and validates order information |
| Policy | Uses RAG and policy rules to check return eligibility |
| Image | Checks product-image similarity and AI-generated image likelihood |
| Behaviour | Analyses fraud risk, customer history and shared fingerprints |
| Decision | Recommends approve, deny or escalate |
| Critic | Independently reviews and can veto the proposed decision |
| Explanation | Generates a clear explanation of the investigation |
| Governance | Applies OPA rules to control the final workflow outcome |

## Machine Learning & Image Analysis

| Model / Technique | Purpose |
|---|---|
| `HistGradientBoostingClassifier` | Predicts return fraud risk using customer and return-related features |
| `CalibratedClassifierCV` with isotonic calibration | Calibrates predicted fraud probabilities |
| CLIP `ViT-B-32` | Compares original product and uploaded return images |
| Cosine similarity | Measures similarity between CLIP image embeddings |
| `haywoodsloan/ai-image-detector-deploy` | Estimates whether an uploaded image may be AI-generated |
| Gemini Vision | Performs additional analysis for borderline image matches |
| Gemini models | Support agent reasoning, decision review and explanations |

**CLIP similarity thresholds**

| Similarity score | Result |
|---|---|
| ≥ 0.75 | Match |
| 0.60 – below 0.75 | Borderline |
| Below 0.60 | Mismatch |

## RAG & MCP

| Component | Implementation | Purpose |
|---|---|---|
| RAG | LangChain + Qdrant | Retrieves relevant return-policy sections |
| Embeddings | `gemini-embedding-001` | Converts policy text into vectors |
| Policy retrieval | Top 3 relevant sections | Provides policy context to the Policy Agent |
| MCP | MCP Python SDK | Provides controlled tools to agents |
| MCP Gateway | IBM ContextForge | Controls agent access to tools |
| LLM Gateway | Bifrost | Routes model requests to Gemini |

**MCP tools**

| Tool | Purpose |
|---|---|
| `get_order` | Retrieves order details |
| `check_policy` | Checks return-window and high-value rules |
| `get_customer_history` | Retrieves customer return history |
| `flag_ring` | Identifies accounts sharing address, device or payment fingerprints |

All four MCP tools are read-only.

## Background Processing & Workflow Persistence

| Technology | Responsibility |
|---|---|
| Redis | Background job queue and caching |
| ARQ Worker | Executes return-review jobs asynchronously |
| Outbox Pattern | Helps prevent jobs from being lost when Redis is unavailable |
| PostgreSQL | Stores application data, agent results and audit records |
| LangGraph Checkpointer | Persists workflow checkpoints |
| WebSockets | Sends live investigation progress to the dashboard |

The backend queues `review_return(return_id)` in Redis. The ARQ Worker processes it independently of the customer-facing API request. Failed jobs are retried up to three times before dead-letter handling and human escalation.

## Authentication, Security & Governance

| Component | Responsibility |
|---|---|
| Keycloak | User authentication and identity management |
| JWT (RS256) | Signed access tokens for authenticated users |
| JWKS | Verifies Keycloak token signatures |
| RBAC | Restricts access based on customer, reviewer and admin roles |
| OPA | Enforces authorization and return-governance rules |
| HashiCorp Vault | Secure secrets management |
| IBM ContextForge | Controls agent access to MCP tools |

### Four Automation Levels

| Level | Behaviour |
|---|---|
| `shadow` | AI investigates and records results; humans make decisions |
| `suggest` | AI recommends a decision; a human takes action |
| `assist` | Eligible low-risk returns can be auto-approved, with random human QA sampling |
| `auto` | Eligible returns can be auto-approved without QA sampling |

**Mandatory governance rules**

- AI cannot independently finalize a denial.
- Refunds above **$250** require human approval.
- Kill switch sends all cases to human review.
- Failed data-quality checks require human review.
- If OPA is unavailable, the case is escalated.
- A Critic veto blocks automatic approval.

*The demonstration refund processor updates the refund status and sends an email; it does not transfer real money through a payment provider.*

## Monitoring & Reliability

| Technology | Responsibility |
|---|---|
| Langfuse | Tracks LLM calls, prompts, traces and latency |
| Prometheus | Collects application metrics |
| Grafana | Displays monitoring dashboards |
| ClickHouse | Stores Langfuse analytics data |
| Audit Logs | Record important actions and investigation decisions |
| Retry & Dead-letter Handling | Handles failed background jobs |
| Docker | Packages application services into containers |
| AWS ECS Fargate | Runs containerized application workloads |

## Technology Stack

| Area | Technologies |
|---|---|
| Frontend | Next.js, React, TypeScript |
| Backend | FastAPI, Python |
| Agent orchestration | LangGraph, LangChain |
| LLM | Gemini, Bifrost |
| Machine Learning | Scikit-learn, HistGradientBoostingClassifier |
| Image Analysis | CLIP, cosine similarity, AI-image detector |
| RAG | Qdrant, Gemini Embeddings |
| Agent Tools | MCP, IBM ContextForge |
| Governance | Open Policy Agent (OPA) |
| Database | PostgreSQL |
| Queue & Workers | Redis, ARQ |
| File Storage | MinIO |
| Authentication | Keycloak, JWT |
| Monitoring | Langfuse, Prometheus, Grafana |
| Deployment | Docker, AWS ECS Fargate, ECR, ALB |

## Testing

The project includes verification scripts for the return workflow, AI pipeline, security, audit integrity, retries, reviewer operations and frontend.

```bash
make smoke
make opa-test
make loadtest
```

---

**ReturnGuard combines multi-agent AI, machine learning, image analysis and policy-based governance to make e-commerce return reviews faster, more transparent and controlled.**
