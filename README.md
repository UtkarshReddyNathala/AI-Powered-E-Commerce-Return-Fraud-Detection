# ReturnGuard

**AI agents that review e-commerce return and refund requests, with a human always in control.**

A team of agents checks every return: policy, photo, customer history, fraud rings. Clearly legitimate returns can be auto-approved. Anything risky, unclear or expensive goes to a person in a fraud-review dashboard. Every decision is traceable to the model, prompt version, policy version, inputs and tokens that produced it.

Runs with Docker Compose, locally or on AWS EC2 (auto-deployed by GitHub Actions). All AI calls use the **free Gemini API tier**.

---

## Problem

| Problem | How ReturnGuard handles it |
|---|---|
| Reviewing returns by hand is slow and repetitive | Agents do the groundwork: policy check, photo check, history check |
| Fraud: fake damage photos, serial returners, accounts sharing an address or device | Image agent, behaviour risk model, fraud-ring lookup |
| An AI that can issue refunds can be tricked into issuing refunds | **The AI never moves money and can never deny.** It proposes; people decide |
| "Why was this refunded?" has no answer | Every step is logged; the audit log is hash-chained and tamper-evident |
| Teams can't trust automation on day one | Four automation levels, starting in `shadow` (log only) |

---

## Architecture

![ReturnGuard System Architecture](docs/architecture.png)

---

## How it works

1. Customer submits a return (reason, description, photo).
2. Backend saves it with an outbox row in one transaction and queues a review job. The outbox guarantees no review is lost.
3. The worker runs the LangGraph pipeline. State is checkpointed in Postgres after every step.
4. Each step writes an `agent_runs` row, streams live to the dashboard over WebSocket, and is traced in Langfuse.
5. The **Governance Gate** is the only step that finalizes a decision. Otherwise the case waits for a reviewer.
6. Reviewer actions (approve, deny, request info, claim, policy edit, level change) go to the audit log.

## Agents

| # | Agent | Job |
|---|---|---|
| 1 | **Data-quality** | Enough data to decide (photo, readable image, real product)? If not, stop and escalate. Never guesses |
| 2 | **Planner** | Picks which checks this case needs |
| 3 | **Intake** | Does the reason match the description? Is the amount sensible? |
| 4 | **Policy** | Retrieves the current policy version from Qdrant (RAG) and decides eligibility strictly from it |
| 5 | **Image** | CLIP compares return photo vs product photo; detects AI-generated images. One signal, never the sole reason to reject. Has **zero tools** |
| 6 | **Behaviour** | scikit-learn risk model on account stats, LLM reads the pattern, `flag_ring` finds accounts sharing address, device or payment fingerprint |
| 7 | **Decision** | Combines everything: approve, deny or escalate |
| 8 | **Critic** | Second model reviews the reasoning and can force escalation |
| 9 | **Explanation** | Plain-English reason for customer, reviewer and audit log |
| 10 | **Governance Gate** | Applies automation level, thresholds and hard rules. Final authority |

**MCP tools** (`mcp-server/`): `get_order`, `check_policy`, `get_customer_history`, `flag_ring`. All read-only; none can change payment state.

## Automation levels

Set by an admin globally or per product category. Move up only when the Analytics page shows agents and humans agree.

| Level | Behaviour |
|---|---|
| `shadow` (default) | Agents run and are logged. Humans do everything |
| `suggest` | Reviewer screen pre-filled with the agent's decision |
| `assist` | Auto-approves low-risk, high-confidence returns. A sample still goes to humans (QA sampling) |
| `auto` | Same as `assist`, no QA sampling |

**Hard rules at every level:** global kill switch sends everything to humans; automatic denial is impossible; refunds over **$250** always need a person.

## Cases handled

| Case | Outcome |
|---|---|
| Matching photo, clean history | Auto-approve (`assist` / `auto`) |
| Photo mismatch, AI-generated photo, worn item | Escalate |
| Serial returner, fraud ring | Escalate |
| Refund over $250, outside 30-day window | Escalate (proposed deny) |
| Missing photo or data | Escalate, no guessing |
| Prompt injection in return text or image | Escalate. Customer text is data, not instructions |

---

## Tech stack

| Layer | Tools |
|---|---|
| Frontend | Next.js 16, Auth.js + Keycloak (OIDC/PKCE), typed API client from OpenAPI |
| Backend | FastAPI, SQLAlchemy 2 async, Alembic, slowapi, WebSocket |
| Worker | arq on Redis, LangGraph with Postgres checkpointer, LangChain |
| AI | Gemini free tier via **Bifrost** gateway (fallback to lighter model), CLIP, scikit-learn |
| Tool governance | **ContextForge** (one virtual MCP server per agent), MCP |
| Policy engine | **OPA** (`infra/opa/*.rego`): tool and model permissions, auto-approve rule |
| RAG | Qdrant via `langchain-qdrant` |
| Observability | Langfuse v3 (traces, versioned prompts), Prometheus, Grafana |
| Identity and secrets | Keycloak (customer, reviewer, admin, per-agent service accounts), Vault |
| Storage | Postgres, Redis, MinIO, MailHog |

## Project structure

```
backend/      FastAPI API (shop, orders, returns, dashboard, appeals, analytics) + alembic/
worker/       LangGraph pipeline: nodes/ (agents), prompts/ (one versioned file per agent)
mcp-server/   the 4 read-only agent tools
frontend/     Next.js shop and reviewer/admin dashboard
ml/           synthetic fraud dataset + risk model training
seed/         products, product photos, policy text
infra/        OPA, Vault, Keycloak, Bifrost, Prometheus, Grafana configs
scripts/      setup, secrets and verify scripts
.github/workflows/deploy.yml   CI/CD to AWS
```

---

## Quick start

**Needs:** Git, Docker (Compose v2), Node 20+, Python 3.11+, `make`, ~9 GB free RAM. First run takes 15 to 20 minutes (Docker builds). On Windows use Git Bash.

```bash
git clone https://github.com/UtkarshReddyNathala/ReturnGuard.git && cd ReturnGuard
python -m pip install -r scripts/requirements.txt
python scripts/gen_secrets.py        # writes .env and frontend/.env.local
# add a free key from https://aistudio.google.com/apikey to GEMINI_API_KEY in .env

make up                              # ~18 containers, waits until healthy
make migrate                         # create tables
make seed                            # 29 products, photos, policy docs
make ai-setup                        # dataset, train model, embed policy, MCP setup, prompts

cd frontend && npm install && npm run dev    # http://localhost:3000
```

Verify (second terminal): `python scripts/smoke.py` (8 to 10 minutes, ends with `PASS`).

**Logins** (customers register at checkout):

| Email | Password | Role |
|---|---|---|
| reviewer1@returnguard.local | reviewer1 | reviewer |
| admin1@returnguard.local | admin1 | admin, reviewer |

**Consoles** (passwords in `.env`):

| URL | Service |
|---|---|
| :3000 | Shop + dashboard |
| :8000/docs | API docs |
| :3001 | Langfuse (agent traces) |
| :3002 | Grafana |
| :8081 | Keycloak |
| :6333/dashboard | Qdrant |
| :8025 | MailHog |
| :9001 | MinIO |

### Commands

| Command | Purpose |
|---|---|
| `make up` / `up-lite` | Start stack (`up-lite` skips Prometheus and Grafana) |
| `make down` / `nuke` | Stop / stop and **delete all data** |
| `make migrate` / `seed` / `ai-setup` | Setup steps above |
| `make reembed-policy` | Re-index policy in Qdrant after an edit |
| `make sync-prompts` | Push prompts to Langfuse |
| `make smoke` / `opa-test` / `loadtest` | Tests |
| `cd frontend && npm run gen:api` | Regenerate API types after an API change |

---

## Deployment

**Flow:** push to `main` → build `backend`, `worker`, `mcp-server` images → push to Amazon ECR → SSH to EC2, pull images, `compose up`, migrate → check `/health/deep`.

The deploy job runs only if the build succeeds. A fresh server needs no manual setup: Docker and AWS CLI are installed automatically, and the first deploy also seeds data and trains the model.

**One-time setup**

1. EC2: Ubuntu 24.04, **16 GB RAM+** (e.g. `t3.xlarge`), 40 GB disk. Open ports 22 and 8000 only.
2. IAM user with `AmazonEC2ContainerRegistryFullAccess`, plus an access key.
3. Add GitHub secrets: `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `EC2_HOST`, `EC2_USER` (`ubuntu`), `EC2_SSH_KEY` (.pem contents), `APP_ENV_FILE` (full `.env` contents).
4. Push to `main`. First deploy takes ~30 minutes.

API is then at `http://<EC2_HOST>:8000/docs`. Region defaults to `eu-north-1` (change `AWS_REGION` in the workflow). The frontend still runs locally. Vault and Keycloak run in dev mode over HTTP, so this is a **demo setup, not for real customer data**.

---

## Security

- **Auth:** Keycloak JWT verified via JWKS on every request. Browser never sees a token.
- **Least privilege per agent:** own service account, own ContextForge virtual server, OPA check before every tool and model call (fails closed if OPA is down).
- **No money movement by AI:** refunds are human-only; no MCP tool can change payment state.
- **Uploads:** file type checked from bytes, 8 MB limit, re-encoded to strip EXIF and hidden data, served by short-lived signed links.
- **Prompt injection:** customer text is data only. Nothing can change automation level, thresholds or the no-auto-deny rule.
- **Audit log:** append-only (DB trigger blocks UPDATE and DELETE), hash-chained. `scripts/verify_audit_chain.py` detects tampering.
- **Secrets:** read from Vault; logs redact keys, tokens and DB URLs. Rate limiting via slowapi.

## Testing

No pytest suite by design. `scripts/verify_*.py` run against the live system (`make smoke`): services health, return flow, frontend login, AI call and tracing, retries and dead-letter, full pipeline, audit chain, security (injection), reviewer flow. OPA rules have unit tests (`make opa-test`).

## Operations

| Task | How |
|---|---|
| **Kill switch** | Dashboard, Governance, tick `kill switch` on `global`, Save. Takes effect on the next case |
| **Backlog from slow pipeline** | `docker compose up -d --scale worker=3` |
| **Dead-letter** (case crashed 3 times, auto-escalated) | `select * from dead_letter order by created_at desc;` in Postgres, check `agent_run_events` with kind `error`. To retry: `update returns set status='pending', review_attempts=0 where id='<id>';` |
| **Policy change** | Dashboard, Policy, edit, Save. Creates a new version and re-embeds. Versions recorded in `agent_runs.policy_version` |
| **Rotate Gemini key** | Update `.env` (or the `APP_ENV_FILE` secret on EC2), then `docker compose up -d --force-recreate bifrost` |

## Troubleshooting

| Problem | Fix |
|---|---|
| Port in use on `make up` (often Postgres 5432) | Stop the other program |
| Slow start or restart loops | Needs ~9 GB RAM. Close apps or use `make up-lite` |
| Worker crashes once after `make up` | Expected until `make migrate` runs |
| First photo case takes minutes | CLIP downloads ~1 GB once, then cached |
| `429` errors | Gemini free-tier rate limit (~8 calls per return). Wait and retry |
| "Model not found" | Update `RG_MODEL_*` in `.env`, then `docker compose up -d worker` |
| Thin agent reasoning | `make ai-setup` was skipped. Check `tool_call` events in Live Trace |

## Contributing

- Edited a prompt: bump its `version:` header, run `make sync-prompts`.
- Changed the API: run `npm run gen:api` in `frontend/`.
- Changed policy rules: edit `infra/opa/*.rego`, run `make opa-test`.

---

**Author:** Utkarsh Reddy Nathala · [LinkedIn](https://www.linkedin.com/in/utkarshreddynathala/) · utkarshnathala@gmail.com
