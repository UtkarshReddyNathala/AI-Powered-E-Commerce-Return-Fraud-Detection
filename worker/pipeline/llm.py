"""Calling the language model with LangChain.

We use ChatOpenAI pointed at Bifrost. Bifrost is our LLM gateway: it passes each
call on to the Gemini API, and tries a lighter backup model if a call fails.

Every call follows the same LangChain steps:

    prompt_template = ChatPromptTemplate.from_messages([("system", ...), ("user", ...)])
    chain = prompt_template | llm
    response = chain.invoke({...})
    print(response.content)
"""

from __future__ import annotations

import base64
import time
from dataclasses import dataclass

from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_openai import ChatOpenAI

from pipeline.models_config import assert_grant, fallbacks, model
from pipeline.settings import get_settings

# Gemini "thinking" models count their hidden reasoning toward the output limit.
# A small limit can leave no room for the answer, so every call gets at least this much.
MIN_OUTPUT_TOKENS = 4096

# The prompt for every agent.
# system_template = the agent's instructions (from prompts/<agent>.md)
# user_template = the facts about the return
# The text is passed in as variables, so curly brackets inside it are safe.
system_template = "{system}"
user_template = "{user}"

prompt_template = ChatPromptTemplate.from_messages(
    [("system", system_template), ("user", user_template)]
)

# The prompt for checking a photo: a question plus the photo itself.
vision_prompt_template = ChatPromptTemplate.from_messages(
    [
        ("system", system_template),
        (
            "user",
            [
                {"type": "text", "text": "{question}"},
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,{image_data}"}},
            ],
        ),
    ]
)

# StrOutputParser turns the model's answer into plain text.
parser = StrOutputParser()


@dataclass
class LLMResult:
    """One answer from the model, with the tokens used, cost and time taken."""

    text: str
    model: str
    tokens_in: int
    tokens_out: int
    cost_usd: float
    latency_ms: int
    raw: dict


def get_llm(
    role: str,
    max_tokens: int = 1200,
    temperature: float = 0.1,
    json_mode: bool = True
) -> ChatOpenAI:
    """Create the LLM for a role (fast, reason, deep or vision).

    json_mode=True asks the model to answer only with JSON.
    """
    settings = get_settings()

    # Extra settings sent to Bifrost: the backup models to try if this one fails.
    extra_body = {}
    if fallbacks(role):
        extra_body["fallbacks"] = fallbacks(role)

    llm = ChatOpenAI(
        model=model(role),
        temperature=temperature,
        base_url=f"{settings.bifrost_url}/v1",
        api_key="bifrost",
        max_tokens=max(max_tokens, MIN_OUTPUT_TOKENS),
        extra_body=extra_body,
    )
    if json_mode:
        llm = llm.bind(response_format={"type": "json_object"})
    return llm


def read_answer_text(response) -> str:
    """Read the answer text from response.content.
    Some models put it in "reasoning_content" instead, so we check there too.
    """
    text = response.content or response.additional_kwargs.get("reasoning_content") or ""
    if isinstance(text, list):
        text = "".join(part.get("text", "") for part in text if isinstance(part, dict))
    return text.strip()


def chat(
    role: str,
    system: str,
    user: str,
    *,
    agent: str | None = None,
    max_tokens: int = 1200,
    temperature: float = 0.1,
    json_mode: bool = True,
) -> LLMResult:
    """Send one prompt to the model for this role and return the answer.

    First we check that this agent is allowed to use this model role (OPA).
    We do not add the parser here, because we also need the token counts
    that come with the full response.
    """
    assert_grant(agent, role)

    llm = get_llm(role, max_tokens, temperature, json_mode)
    chain = prompt_template | llm

    start = time.perf_counter()
    response = chain.invoke({"system": system, "user": user})
    latency_ms = int((time.perf_counter() - start) * 1000)

    # How many tokens were used, and which model really answered
    # (it can be a backup model if the main one failed).
    usage = response.usage_metadata or {}
    tokens_in = usage.get("input_tokens", 0)
    tokens_out = usage.get("output_tokens", 0)
    used_model = response.response_metadata.get("model_name") or model(role)

    return LLMResult(
        text=read_answer_text(response),
        model=used_model,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        cost_usd=get_cost(used_model, tokens_in, tokens_out),
        latency_ms=latency_ms,
        raw=response.model_dump(),
    )


def chat_vision(
    *,
    role: str,
    system: str,
    text: str,
    image_bytes: bytes,
    agent: str | None = None,
    max_tokens: int = 300,
) -> str:
    """Ask the vision model a question about a photo, and return its answer as text.

    The photo is sent inside the request (as base64 text), because Google's
    servers cannot reach our local MinIO storage.
    """
    assert_grant(agent, role)

    llm = get_llm(role, max_tokens, temperature=0, json_mode=False)
    vision_chain = vision_prompt_template | llm | parser

    image_data = base64.b64encode(image_bytes).decode()
    answer = vision_chain.invoke(
        {"system": system, "question": text, "image_data": image_data}
    )
    return answer.strip()


# Price per 1 million tokens (input, output) in US dollars.
# We use the free tier of the Gemini API, so every model costs $0.
# If you move to the paid tier, add the prices here and the dashboard will use them.
PRICES: dict[str, tuple[float, float]] = {}


def get_cost(model_id: str, tokens_in: int, tokens_out: int) -> float:
    """The cost of one call in dollars (always $0 on the free tier)."""
    for name, (price_in, price_out) in PRICES.items():
        if name in model_id:
            return round(tokens_in / 1e6 * price_in + tokens_out / 1e6 * price_out, 6)
    return 0.0
