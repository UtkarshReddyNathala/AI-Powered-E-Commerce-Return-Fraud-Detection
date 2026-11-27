# ReturnGuard – AI-Powered Return & Refund Fraud Detection

ReturnGuard is an AI-powered e-commerce return review system that uses **multi-agent AI, machine learning, image similarity, RAG, and policy-based governance** to detect suspicious return requests and support faster, safer decisions.

It analyses customer history, return policies, product images, and behavioural signals before recommending whether a return should be approved, denied, or escalated for human review.

**Key highlights**
- Multi-agent investigation using LangGraph.
- Approximately **25 seconds** for return processing.
- ML-based fraud risk prediction.
- Product image matching using CLIP and cosine similarity.
- Policy retrieval using RAG and Qdrant.
- Controlled automation with four governance levels.
- Human-in-the-loop review and audit tracking.

## System Architecture

![ReturnGuard System Architecture](docs/architecture.png)

The system consists of three main application components:

| Component | Technology | Responsibility |
|---|---|---|
| Frontend | Next.js, React, TypeScript | Customer portal and reviewer dashboard |
| Backend | FastAPI, Python | APIs, authentication, return submission and job creation |
| AI Worker | Python, LangGraph | Multi-agent investigation, ML, RAG and governance |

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

**Workflow summary:**
1. Customer submits a return request and product photograph.
2. FastAPI validates the request, stores the data and uploads the image to MinIO.
3. Redis and ARQ send the review job to the AI Worker.
4. LangGraph coordinates the agents through a shared workflow state.
5. The agents investigate order details, policies, images and customer behaviour.
6. The Decision Agent proposes an outcome, and the Critic checks it.
7. The Governance Gate determines whether automatic approval is allowed or human review is required.
8. The result and investigation details are recorded for auditing.

## AI Agents & Intelligence

| Agent | Responsibility |
|---|---|
| Data Quality | Checks whether the required return information is available |
| Planner | Creates the investigation plan |
| Intake | Retrieves and validates order information |
| Policy | Uses RAG and policy rules to check return eligibility |
| Image | Checks product-image similarity and AI-generated image likelihood |
| Behaviour | Analyses fraud risk, customer history and shared fingerprints |
| Decision | Recommends approve, deny or escalate |
| Critic | Independently reviews and can veto the proposed decision |
| Explanation | Generates a clear explanation of the investigation |
| Governance | Applies OPA rules to control the final workflow outcome |

### Machine Learning & Image Analysis

**1. Fraud Risk Prediction**
- Algorithm: `HistGradientBoostingClassifier` (Scikit-learn).
- Probability calibration: `CalibratedClassifierCV` with isotonic calibration.
- Uses return amount, customer return history, account information and shared fingerprints.
- Produces a fraud risk score between 0 and 1.

**2. Product Image Similarity**
- Model: CLIP `ViT-B-32` with `laion2b_s34b_b79k` pretrained weights.
- Converts the original product image and uploaded return image into embeddings.
- Uses **cosine similarity** to measure how closely the images match.

| Similarity score | Result |
|---|---|
| ≥ 0.75 | Match |
| 0.60 – below 0.75 | Borderline |
| Below 0.60 | Mismatch |

**3. AI-Generated Image Detection**
- Model: `haywoodsloan/ai-image-detector-deploy`.
- Estimates whether an uploaded photograph may be AI-generated.
- Gemini Vision provides an additional check for borderline image matches.

**4. LLM Reasoning**
- Gemini models support policy analysis, behavioural reasoning, decision proposals, critic review and explanations.
- Bifrost provides the model gateway.

## RAG & MCP

**Retrieval-Augmented Generation (RAG)**
- Stores return-policy embeddings in Qdrant.
- Uses `gemini-embedding-001` for policy embeddings.
- Retrieves the top three relevant policy sections for the Policy Agent.
- Combines retrieved policy context with exact rule checks.

**Model Context Protocol (MCP)**

The MCP server exposes four read-only tools:

| Tool | Purpose |
|---|---|
| `get_order` | Retrieves order details |
| `check_policy` | Checks return-window and high-value rules |
| `get_customer_history` | Retrieves customer return history |
| `flag_ring` | Identifies accounts sharing address, device or payment fingerprints |

IBM ContextForge controls agent access to these tools, while OPA enforces authorization.

## Governance & Automation

ReturnGuard uses **OPA (Open Policy Agent)** to control which actions are permitted.

| Automation level | Behaviour |
|---|---|
| `shadow` | AI investigates and records results; humans make decisions |
| `suggest` | AI recommends a decision; a human takes action |
| `assist` | Eligible low-risk returns can be auto-approved, with random human QA sampling |
| `auto` | Eligible returns can be auto-approved without QA sampling |

**Mandatory governance rules**
- AI cannot independently finalize a denial.
- Refunds above **$250** require human approval.
- The kill switch sends all cases to human review.
- Failed data-quality checks require human review.
- If OPA is unavailable, the case is escalated.
- A Critic veto blocks automatic approval.

Human reviewers can approve, deny or request additional information. Appeals and review actions are tracked through the application.

*The demonstration refund processor updates the refund status and sends an email; it does not transfer real money through a payment provider.*

## Security, Monitoring & Reliability

- **Authentication:** Keycloak and JWT.
- **Authorization:** Role-based access control and OPA policies.
- **Secrets:** HashiCorp Vault.
- **Tool access:** IBM ContextForge and MCP.
- **Workflow persistence:** PostgreSQL and LangGraph checkpoints.
- **Background processing:** Redis and ARQ, with retries and dead-letter handling.
- **File storage:** MinIO.
- **Observability:** Langfuse, Prometheus and Grafana.
- **Auditability:** Agent events, decisions and important actions are recorded.

## Technology Stack

| Area | Technologies |
|---|---|
| Frontend | Next.js, React, TypeScript |
| Backend | FastAPI, Python |
| Agent orchestration | LangGraph, LangChain |
| LLM | Gemini, Bifrost |
| Fraud prediction | Scikit-learn, HistGradientBoostingClassifier |
| Image analysis | CLIP, cosine similarity, AI-image detector |
| RAG | Qdrant, Gemini Embeddings |
| Agent tools | MCP, IBM ContextForge |
| Governance | Open Policy Agent (OPA) |
| Database | PostgreSQL |
| Queue | Redis, ARQ |
| Storage | MinIO |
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
