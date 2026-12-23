"""Kako's settings, read from the environment (or a gitignored `.env` file).

Every name, URL, budget and cap the backend uses lives here, so nothing is written into logic.
Secrets are `SecretStr`: they never appear in a repr, a log line or an API response.
"""

from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlencode, urlsplit

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_core import PydanticUseDefault
from pydantic_settings import BaseSettings, SettingsConfigDict

from kako.agents.chat import ClaudeEffort, ReasoningEffort, Tier

LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
ANTHROPIC_API_URL = "https://api.anthropic.com"


class Settings(BaseSettings):
    """Backend settings. Field names map to `KAKO_*` variables unless an alias says otherwise."""

    model_config = SettingsConfigDict(
        env_prefix="KAKO_",
        # The repo root's .env first, then backend/.env; later files win.
        env_file=("../.env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: SecretStr | None = Field(
        default=None,
        description="Postgres, as postgresql+asyncpg://user:password@host:port/db",
    )
    meko_mcp_url: str = Field(
        default="http://127.0.0.1:7777/mcp",
        # The same variable Claude Code's Meko toolkit reads, so there is one place to set it.
        validation_alias=AliasChoices("MEKO_MCP_URL", "KAKO_MEKO_MCP_URL"),
    )
    meko_api_key: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("MEKO_API_KEY", "KAKO_MEKO_API_KEY"),
    )
    meko_datapack_id: str | None = Field(
        default=None, description="The datapack every Meko call names; unset uses the default one"
    )
    # The datapack a family's separate Kakos have in common, for lessons only (docs/data-model.md,
    # "Lessons"). Unset: lessons stay in the household.
    meko_shared_datapack_id: str | None = None
    # Off: the API runs without Meko, as on a laptop with no Meko to reach (Windows has no local
    # Meko). A session is then kept in Kako only, a turn has no Meko search, an approval no Meko
    # upkeep, and Meko's own screens say Meko is off. Nothing else changes; the CLI has --no-meko.
    meko_off: bool = False
    # Meko Cloud's Free tier caps some tools for the account's lifetime (docs/architecture.md, Cost
    # plan). This environment may make at most this many calls to each capped tool on Meko Cloud,
    # counted in `meko_call`; 0 refuses them all. Local Meko has no allowances and no ceiling.
    meko_cloud_ceiling: int = Field(default=0, ge=0, le=10_000)
    # The most tool calls one adapter session sends, wherever Meko is: no loop runs unbounded.
    meko_session_max_calls: int = Field(default=50, ge=1, le=1_000)
    # The account's Langfuse project in Meko Cloud's Observe page (docs/meko-setup.md); not secret.
    meko_langfuse_project_id: str | None = None
    health_timeout_seconds: float = Field(default=3.0, gt=0, le=30)

    # Where the agents' models run (docs/architecture.md, "Models"): `anthropic`, Claude on
    # Anthropic's own API (the default), or `foundry`, OpenAI models on Azure AI Foundry. Model and
    # deployment names live here and nowhere else (REVIEW.md rule 10).
    model_provider: Literal["anthropic", "foundry"] = "anthropic"
    model_strong: str | None = Field(
        default="claude-opus-5-5",
        description="Model (Claude) or deployment (Foundry) for the orchestrator and dreaming",
    )
    model_fast: str | None = Field(
        default="claude-haiku-5-5",
        description="Model (Claude) or deployment (Foundry) for the specialists",
    )
    # Claude's API key, from the Claude Console. Only this KAKO_ name is read, never
    # ANTHROPIC_API_KEY: Claude Code signs itself in with that one, so a shared environment would
    # mix the two. The key is passed to the SDK explicitly, so the SDK reads no credential itself.
    anthropic_api_key: SecretStr | None = None
    # Passed to the SDK explicitly, so an ANTHROPIC_BASE_URL meant for another tool (Claude Code
    # sets one) never redirects Kako's calls, or its key.
    anthropic_base_url: str = ANTHROPIC_API_URL
    # How hard Claude thinks (output_config.effort): thinking is always on, and effort is its
    # only control, for quality, time and cost. Tuned by the test sets (docs/tuning-log.md).
    claude_effort_strong: ClaudeEffort = "low"
    claude_effort_fast: ClaudeEffort = "low"

    # Azure AI Foundry, when KAKO_MODEL_PROVIDER=foundry.
    foundry_endpoint: str | None = Field(
        default=None,
        description="The Foundry resource's endpoint, https://<resource>.openai.azure.com",
    )
    # Kako's own app registration. KAKO_-prefixed, so it can't be confused with another
    # project's AZURE_* variables in a shared environment. Without them, sign-in falls back to
    # the Azure CLI's `az login`, so no secret is needed where the CLI is signed in.
    azure_tenant_id: str | None = None
    azure_client_id: str | None = None
    azure_client_secret: SecretStr | None = None
    # Room for a reasoning model's hidden reasoning plus a one-word answer: GPT-5 models count
    # reasoning tokens against this cap, and 64 can leave nothing for the answer.
    check_models_max_tokens: int = Field(default=256, ge=16, le=1024)

    # How the model manager reaches a model (docs/architecture.md, "Demo mode"): `live` calls the
    # provider, `record` calls it and saves each reply to `recorded_responses`, `replay` answers
    # from that file with no network, no key and no Azure settings.
    model_mode: Literal["live", "record", "replay"] = "live"
    recorded_responses: Path | None = Field(
        default=None, description="The recording file `record` writes and `replay` reads"
    )
    # Replay refuses a recorded reply whose request has changed since it was recorded.
    replay_strict: bool = True
    # Spend controls (REVIEW.md rule 10). A planning turn's model calls together may use at most
    # this many tokens (input and output, hidden reasoning included).
    turn_token_budget: int = Field(default=250_000, ge=1_000, le=2_000_000)
    # US dollars of real model calls per UTC day, summed from `llm_call`. Replays cost nothing.
    daily_spend_cap_usd: Decimal = Field(default=Decimal(3), ge=0, le=50)
    # The brief every agent starts a turn from (docs/architecture.md, step 3), in estimated tokens.
    brief_token_budget: int = Field(default=5_000, ge=500, le=20_000)
    # The session's earlier turns the orchestrator reads word for word, in estimated tokens; older
    # turns are shortened by code to a line each (docs/architecture.md, "The conversation").
    history_token_budget: int = Field(default=12_000, ge=2_000, le=60_000)
    # The household's documents the agents read with read_document (`statements/*.csv` and
    # `kb/*.md`), from files, so it works with Meko off. Unset: the demo household's
    # (data/demo-household), the same files `kako demo upload` puts in Meko's knowledge base.
    documents_dir: Path | None = None
    # Results the brief's one context_search asks Meko for.
    brief_search_limit: int = Field(default=5, ge=0, le=10)
    # The most a model may write in one call, reasoning included: a specialist (fast deployment)
    # and the orchestrator (strong). The model manager reserves it against the turn's budget.
    specialist_max_output_tokens: int = Field(default=4_000, ge=256, le=32_000)
    orchestrator_max_output_tokens: int = Field(default=6_000, ge=256, le=32_000)
    # Retries after a failed attempt that may pass next time (rate limit, timeout, server error).
    model_max_retries: int = Field(default=2, ge=0, le=3)
    model_timeout_seconds: float = Field(default=60.0, gt=0, le=300)
    # Foundry's reasoning effort (Claude's is claude_effort_*).
    reasoning_effort_strong: ReasoningEffort | None = "low"
    reasoning_effort_fast: ReasoningEffort | None = "low"
    # Per-token prices in US$ per million tokens, per tier, for `llm_call.cost_usd`. Defaults are
    # Anthropic's list prices for Claude Opus 5.5 and Claude Haiku 5.5 (Nov 2026): input, cache
    # reads, cache writes (1.25 times input, the 5-minute cache) and output. For Foundry, set
    # OpenAI's (docs/azure-setup.md; Foundry has no cache writes). Never 0: a free price turns the
    # cap off.
    price_strong_input: Decimal = Field(default=Decimal("4.00"), gt=0)
    price_strong_cached: Decimal = Field(default=Decimal("0.20"), gt=0)
    price_strong_cache_write: Decimal = Field(default=Decimal("5.00"), gt=0)
    price_strong_output: Decimal = Field(default=Decimal("20.00"), gt=0)
    price_fast_input: Decimal = Field(default=Decimal("0.10"), gt=0)
    price_fast_cached: Decimal = Field(default=Decimal("0.01"), gt=0)
    price_fast_cache_write: Decimal = Field(default=Decimal("0.125"), gt=0)
    price_fast_output: Decimal = Field(default=Decimal("0.50"), gt=0)

    @field_validator("meko_mcp_url")
    @classmethod
    def _meko_url_safe(cls, value: str) -> str:
        """Plain http only to this machine: anywhere else the API key would travel in clear text."""
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("must be an http:// or https:// URL")
        if parts.scheme == "http" and parts.hostname not in LOCAL_HOSTS:
            raise ValueError("must use https:// unless it points at this machine (local Meko)")
        return value

    @field_validator(
        "anthropic_api_key",
        "meko_datapack_id",
        "meko_shared_datapack_id",
        "meko_langfuse_project_id",
        "recorded_responses",
        "documents_dir",
        "reasoning_effort_strong",
        "reasoning_effort_fast",
        mode="before",
    )
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("model_strong", "model_fast", mode="before")
    @classmethod
    def _blank_is_default(cls, value: object) -> object:
        """A blank name means the default model (Claude); a Foundry deployment must be named."""
        if isinstance(value, str) and not value.strip():
            raise PydanticUseDefault
        return value

    @field_validator("anthropic_base_url", mode="before")
    @classmethod
    def _anthropic_https(cls, value: object) -> object:
        """HTTPS only, scheme and host only: the API key must never travel in clear text."""
        if not isinstance(value, str) or not value.strip():
            return ANTHROPIC_API_URL
        parts = urlsplit(value.strip())
        if parts.scheme != "https" or not parts.hostname:
            raise ValueError("must be an https:// URL, such as https://api.anthropic.com")
        return f"https://{parts.netloc}"

    @field_validator("foundry_endpoint", mode="before")
    @classmethod
    def _resource_endpoint(cls, value: object) -> object:
        """Keep the scheme and host only, so the resource endpoint and the project endpoint
        (`.../api/projects/<name>`) shown in the Foundry portal both work. HTTPS only: the
        bearer token must never travel in clear text."""
        if not isinstance(value, str) or not value.strip():
            return None
        parts = urlsplit(value.strip())
        if parts.scheme != "https" or not parts.hostname:
            raise ValueError("must be an https:// URL, such as https://<resource>.openai.azure.com")
        return f"https://{parts.netloc}"

    def prices(self, tier: Tier) -> tuple[Decimal, Decimal, Decimal]:
        """US$ per million tokens for a tier: input, cached input, output."""
        if tier == "strong":
            return self.price_strong_input, self.price_strong_cached, self.price_strong_output
        return self.price_fast_input, self.price_fast_cached, self.price_fast_output

    def cache_write_price(self, tier: Tier) -> Decimal:
        """US$ per million input tokens written to the prompt cache (Claude only)."""
        return self.price_strong_cache_write if tier == "strong" else self.price_fast_cache_write

    def reasoning_effort(self, tier: Tier) -> ReasoningEffort | None:
        return self.reasoning_effort_strong if tier == "strong" else self.reasoning_effort_fast

    def claude_effort(self, tier: Tier) -> ClaudeEffort:
        return self.claude_effort_strong if tier == "strong" else self.claude_effort_fast

    @property
    def deployments(self) -> dict[str, str]:
        """Each tier's deployment name, for the tiers that are set."""
        tiers = {"strong": self.model_strong, "fast": self.model_fast}
        return {tier: name for tier, name in tiers.items() if name}

    @field_validator("database_url", mode="before")
    @classmethod
    def _asyncpg_driver(cls, value: object) -> object:
        """Accept the plain `postgresql://` form most providers hand out, and use asyncpg."""
        if isinstance(value, SecretStr):
            value = value.get_secret_value()
        if isinstance(value, str):
            if not value.strip():
                return None
            for prefix in ("postgresql://", "postgres://"):
                if value.startswith(prefix):
                    return "postgresql+asyncpg://" + value.removeprefix(prefix)
        return value

    @property
    def meko_target(self) -> Literal["local", "cloud"]:
        """`local` when the Meko URL points at this machine; anything else counts as Meko Cloud."""
        host = urlsplit(self.meko_mcp_url).hostname or ""
        return "local" if host in LOCAL_HOSTS else "cloud"

    def meko_trace_url(self, conversation_id: str) -> str | None:
        """Meko Cloud's trace page for a conversation, or None (local Meko, or no project id)."""
        if self.meko_target != "cloud" or self.meko_langfuse_project_id is None:
            return None
        query = urlencode({"project": self.meko_langfuse_project_id, "session": conversation_id})
        return f"https://cloud.mekodata.ai/observe-hub?{query}"


@lru_cache
def get_settings() -> Settings:
    """The process-wide settings, read once."""
    return Settings()
