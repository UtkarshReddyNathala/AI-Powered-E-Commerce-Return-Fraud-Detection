# ReturnGuard

**AI-Powered E-Commerce Return Fraud Detection and Review System**

ReturnGuard combines multi-agent AI, machine learning, image analysis, RAG, and policy-based governance to investigate suspicious return requests and support reliable return decisions.

## Table of Contents

1. [Problems Addressed](#1-problems-addressed)
2. [System Architecture](#2-system-architecture)
3. [Return Processing Workflow](#3-return-processing-workflow)
4. [FastAPI Backend](#4-fastapi-backend)
5. [Multi-Agent AI Pipeline](#5-multi-agent-ai-pipeline)
6. [Machine Learning, Image Analysis and RAG](#6-machine-learning-image-analysis-and-rag)
7. [Governance and Security](#7-governance-and-security)
8. [Database, Audit and Monitoring](#8-database-audit-and-monitoring)
9. [Deployment](#9-deployment)
10. [Running the Project](#10-running-the-project)

---

## 1. Problems Addressed

- **Return fraud:** False damage claims, wrong-item claims, and manipulated evidence.
- **Image manipulation:** Uploaded images that do not match the ordered product or may be AI-generated.
- **Policy violations:** Returns submitted outside the allowed return period or against business rules.
- **Suspicious customer activity:** Repeated returns and shared device, address, or payment fingerprints.
- **Manual review delays:** Time-consuming investigations and inconsistent decisions.
- **Limited transparency:** Difficulty understanding and auditing return decisions.

## 2. System Architecture

![ReturnGuard System Architecture](docs/architecture.png)

The system has three main application components:

- **Frontend:** Next.js, React, TypeScript.
- **Backend:** Python, FastAPI.
- **AI Worker:** Python, LangGraph.

Supporting services include PostgreSQL, Redis, ARQ, MinIO, Qdrant, Keycloak, OPA, HashiCorp Vault, and IBM ContextForge.

## 3. Return Processing Workflow

```mermaid
flowchart TD
    A[Customer Submits Return] --> B[FastAPI Validation]
    B --> C[Store Return and Image]
    C --> D[Create Background Job]
    D --> E[Redis and ARQ Worker]
    E --> F[LangGraph Investigation]
    F --> G[Governance Gate]
    G --> H{Final Route}
    H --> I[Eligible for Approval]
    H --> J[Human Review]
    H --> K[Further Information Required]
    J --> L[Reviewer Decision]
    I --> M[Return Status Update]
    L --> M
```

## 4. FastAPI Backend

The backend manages API requests, authentication, database operations, image uploads, and background-job creation.

**Main router modules:**

| Router | Responsibility |
|---|---|
| `shop.py` | Products and shopping |
| `orders.py` | Order operations |
| `returns.py` | Return submission and tracking |
| `dashboard.py` | Reviewer and admin operations |
| `appeals.py` | Return appeals |
| `analytics.py` | Analytics |
| `ws.py` | WebSocket updates |
| `health.py` | Health checks |

**Return submission:** `POST /returns`

The backend validates the request, verifies ownership, checks duplicate returns, processes the uploaded image, and stores the return in PostgreSQL. An Outbox record and Redis job queue help prevent investigation jobs from being lost if job delivery is interrupted.

The Next.js API proxy forwards authenticated requests to FastAPI.

## 5. Multi-Agent AI Pipeline

LangGraph coordinates the investigation through **10 specialized agents**:

| Agent | Responsibility |
|---|---|
| Data Quality | Checks whether required information is available |
| Planner | Selects the required investigation steps |
| Intake | Examines order and return information |
| Policy | Checks return-policy eligibility using RAG |
| Image | Verifies product-image similarity and AI-generated image likelihood |
| Behaviour | Evaluates customer history and fraud risk |
| Decision | Combines investigation results and recommends an outcome |
| Critic | Reviews the proposed decision |
| Explanation | Generates a clear decision explanation |
| Governance | Applies hard rules and controls the final route |

The Image Agent runs conditionally when an image is available and required.

**Background processing:**

- Redis and ARQ execute `review_return(return_id)`.
- LangGraph maintains shared investigation state.
- PostgreSQL checkpointing supports workflow recovery.
- Failed jobs are retried up to **3 times** before dead-letter handling and human escalation.

## 6. Machine Learning, Image Analysis and RAG

**Fraud risk prediction**

- `HistGradientBoostingClassifier` from Scikit-learn.
- `CalibratedClassifierCV` with isotonic calibration.
- Uses customer, order, return, and shared-fingerprint features.
- Produces a fraud-risk score.

**Image verification**

- CLIP ViT-B-32 (`laion2b_s34b_b79k`) compares the uploaded image with the original product image.
- `haywoodsloan/ai-image-detector-deploy` estimates AI-generated image likelihood.
- Gemini Vision provides an additional check for borderline image matches.

**CLIP similarity thresholds**

| Similarity Score | Result |
|---|---|
| **≥ 0.75** | Match |
| **0.60 to < 0.75** | Borderline |
| **< 0.60** | Mismatch |

**Retrieval-Augmented Generation (RAG)**

- Gemini Embedding 001 converts policy sections into embeddings.
- Qdrant stores and retrieves relevant policy information.
- The Policy Agent retrieves the **top 3** relevant sections.
- MCP `check_policy` verifies business rules, including the **30-day** return window and the high-value refund threshold of **above $250**.

## 7. Governance and Security

### Four AI Automation Levels

ReturnGuard supports **4 levels of AI autonomy**, allowing businesses to control how much authority AI receives.

| Level | Behaviour |
|---|---|
| **Shadow** | AI observes and logs recommendations; humans make all decisions. |
| **Suggest** | AI recommends an action; a human reviews and performs it. |
| **Assist** | Eligible low-risk returns are automatically approved, with random human quality checks. |
| **Auto** | Eligible returns are automatically approved without routine human quality checks. |

These levels provide a gradual path from human-controlled decisions to controlled AI automation.

**Governance safeguards**

- AI cannot independently finalize a return denial.
- Refunds **above $250** require human review.
- Data-quality failures and OPA failures prevent automatic approval.
- Critic vetoes and the kill switch block automatic approval.
- Appeals are assigned to a different reviewer from the original denial reviewer.

**Security controls**

- Keycloak with JWT authentication (RS256/JWKS).
- Role-based access control for customers, reviewers, and admins.
- Open Policy Agent (OPA) for authorization and governance rules.
- IBM ContextForge controls access to MCP tools.
- HashiCorp Vault manages application secrets and credentials.
- Agent-level tool permissions follow the principle of least privilege.
- Secure image uploads include file validation, an **8 MB** size limit, JPEG re-encoding, and EXIF removal.
- Prompt-injection protections keep customer-provided text separate from system instructions.

## 8. Database, Audit and Monitoring

**Data and storage**

- PostgreSQL – Application data, workflow records, and audit logs.
- Redis – Background jobs and caching.
- MinIO – Product and return images.
- Qdrant – Policy embeddings.
- Alembic – Database migrations.

**Audit integrity**

- SHA-256 hash-chained audit logs make record tampering detectable.
- Database triggers prevent audit-log updates and deletions.
- Verification script: `scripts/verify_audit_chain.py`.

**Monitoring**

- Langfuse – LLM calls, agent traces, prompts, token usage, and latency.
- Prometheus – Application metrics.
- Grafana – Monitoring dashboards.
- ClickHouse – Langfuse analytics.
- WebSockets – Live investigation updates.
- MailHog – Development email testing.

## 9. Deployment

- Docker and Docker Compose for containerization.
- GitHub Actions for CI/CD.
- Amazon ECR for container image storage.
- AWS EC2 for application deployment.
- Automated build, push, deployment, migrations, and health checks.

**Performance note:** Approximately **25 seconds** is the current estimated return-investigation processing time, not a measured benchmark. Validate it using `make loadtest` before presenting it as an actual performance result.

**Note:** The demo refund processor updates the return status and sends notifications; it does not execute real payment refunds. Demo-mode security settings should be replaced with production configurations before deployment.

## 10. Running the Project

Configure the required environment variables and credentials before starting.

```bash
# Generate development secrets
python scripts/gen_secrets.py

# Start services
make up

# Run database migrations
make migrate

# Seed initial data
make seed

# Set up AI models, policies, and MCP
make ai-setup

# Start the frontend
cd frontend
npm install
npm run dev
```


**Author**: Utkarsh Reddy Nathala

**Linkedin**: https://www.linkedin.com/in/utkarshreddynathala/

**Contact**: utkarshnathala@gmail.com , 8977011784
