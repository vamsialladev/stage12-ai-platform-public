"""The HTTP shell: FastAPI routes for contract v1 (contracts/gateway-v1.openapi.json).

All rules live in ``aiplatform.service``. This module only validates input, authenticates the caller, calls the
platform and shapes the response.

This module does not use ``from __future__ import annotations``: FastAPI reads the route annotations at run time,
and some of them (the tenant dependency) are defined inside ``create_app``.
"""

import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from email.utils import format_datetime
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Header, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from aiplatform.errors import GatewayError
from aiplatform.providers.base import Message
from aiplatform.service import ChatRequest, Platform
from aiplatform.tenants import Tenant, require_admin

API_VERSION = "1"
VERSION_HEADER = "X-Gateway-Api-Version"
MAX_CONTENT_CHARS = 20_000
MAX_MESSAGES = 50
MAX_TOKENS_CEILING = 4096


class MessageModel(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str = Field(max_length=MAX_CONTENT_CHARS)


class CacheRequestModel(BaseModel):
    mode: Literal["off", "exact", "semantic"] = "off"


class ChatRequestModel(BaseModel):
    model: str = Field(min_length=1, max_length=100)
    messages: list[MessageModel] = Field(min_length=1, max_length=MAX_MESSAGES)
    max_tokens: int = Field(ge=1, le=MAX_TOKENS_CEILING)
    prompt_version: str = Field(min_length=1, max_length=64)
    cache: CacheRequestModel = Field(default_factory=CacheRequestModel)
    request_id: str | None = Field(default=None, min_length=1, max_length=64)


class UsageInfoModel(BaseModel):
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    cost_micro_usd: int


class CacheInfoModel(BaseModel):
    status: str


class RouteInfoModel(BaseModel):
    attempts: int
    failover: bool


class GuardrailInfoModel(BaseModel):
    """Present only on an alias with a guardrail policy (ADR 0013)."""

    outcome: str
    reason: str
    human_handoff: bool
    # The crisis-resources text to show the guest, whenever a person has been called for a safety case.
    guest_message: str | None


class ChatResponseModel(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    id: str
    requested_model: str
    model: str
    model_version: str
    provider: str
    content: str
    finish_reason: str
    usage: UsageInfoModel
    cache: CacheInfoModel
    route: RouteInfoModel
    warnings: list[str]
    guardrail: GuardrailInfoModel | None = None


class ErrorBodyModel(BaseModel):
    code: str
    message: str
    request_id: str


class ErrorResponseModel(BaseModel):
    error: ErrorBodyModel


class ModelInfoModel(BaseModel):
    id: str
    provider: str
    version: str
    status: str
    deprecation_date: str | None
    retirement_date: str | None
    aliases: list[str]


class ModelListModel(BaseModel):
    data: list[ModelInfoModel]


class UsageModel(BaseModel):
    tenant: str
    team: str
    requests_this_minute: int
    tokens_today: int
    spend_month_micro_usd: int
    budget_month_micro_usd: int
    remaining_month_micro_usd: int


class ModelCostModel(BaseModel):
    model: str
    requests: int
    cost_micro_usd: int


class TeamCostModel(BaseModel):
    team: str
    requests: int
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    cost_micro_usd: int
    by_model: list[ModelCostModel]


class CostReportModel(BaseModel):
    teams: list[TeamCostModel]
    total_micro_usd: int


class HealthModel(BaseModel):
    status: str
    api_version: str


def _error_response(status: int, code: str, message: str, retry_after: int | None = None) -> JSONResponse:
    headers = {VERSION_HEADER: API_VERSION}
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    body = {"error": {"code": code, "message": message, "request_id": uuid.uuid4().hex}}
    return JSONResponse(status_code=status, content=body, headers=headers)


def _errors(*statuses: int) -> dict[int | str, dict[str, Any]]:
    return {status: {"model": ErrorResponseModel} for status in statuses}


def create_app(platform: Platform) -> FastAPI:
    app = FastAPI(title="Hotel Group AI Platform Gateway", version="1.2.0")

    @app.middleware("http")
    async def _version_header(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        response = await call_next(request)
        response.headers[VERSION_HEADER] = API_VERSION
        return response

    @app.exception_handler(GatewayError)
    async def _gateway_error(request: Request, exc: GatewayError) -> JSONResponse:
        return _error_response(exc.status, exc.code, exc.message, exc.retry_after)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Name the fields only. The rejected values are not echoed back: they may hold prompt text.
        fields = sorted({".".join(str(part) for part in error["loc"]) for error in exc.errors()})
        return _error_response(400, "invalid_request", "Invalid or missing field(s): " + ", ".join(fields))

    def current_tenant(authorization: Annotated[str | None, Header()] = None) -> Tenant:
        return platform.tenants.authenticate(authorization)

    CurrentTenant = Annotated[Tenant, Depends(current_tenant)]

    @app.get("/healthz", response_model=HealthModel)
    def healthz() -> HealthModel:
        return HealthModel(status="ok", api_version=API_VERSION)

    @app.post(
        "/v1/chat/completions",
        response_model=ChatResponseModel,
        responses=_errors(400, 401, 403, 404, 410, 429, 502, 503),
    )
    def chat(body: ChatRequestModel, response: Response, tenant: CurrentTenant) -> ChatResponseModel:
        result = platform.chat(
            tenant,
            ChatRequest(
                model=body.model,
                messages=tuple(Message(m.role, m.content) for m in body.messages),
                max_tokens=body.max_tokens,
                prompt_version=body.prompt_version,
                cache_mode=body.cache.mode,
                request_id=body.request_id,
            ),
        )
        if any("deprecated" in warning for warning in result.warnings):
            response.headers["Deprecation"] = "true"
            if result.retirement_date is not None:
                sunset = datetime.fromisoformat(result.retirement_date).replace(tzinfo=UTC)
                response.headers["Sunset"] = format_datetime(sunset, usegmt=True)
        return ChatResponseModel(
            id=result.id,
            requested_model=result.requested_model,
            model=result.model,
            model_version=result.model_version,
            provider=result.provider,
            content=result.content,
            finish_reason=result.finish_reason,
            usage=UsageInfoModel(
                input_tokens=result.input_tokens,
                cached_input_tokens=result.cached_input_tokens,
                output_tokens=result.output_tokens,
                cost_micro_usd=result.cost_micro_usd,
            ),
            cache=CacheInfoModel(status=result.cache_status),
            route=RouteInfoModel(attempts=result.attempts, failover=result.failover),
            warnings=list(result.warnings),
            guardrail=(
                None
                if result.guardrail is None
                else GuardrailInfoModel(
                    outcome=result.guardrail.outcome,
                    reason=result.guardrail.reason,
                    human_handoff=result.guardrail.human_handoff,
                    guest_message=result.guardrail.crisis_resources,
                )
            ),
        )

    @app.get("/v1/models", response_model=ModelListModel, responses=_errors(401))
    def models(tenant: CurrentTenant) -> ModelListModel:
        today = datetime.fromtimestamp(platform.clock.now(), tz=UTC).date()
        return ModelListModel(
            data=[
                ModelInfoModel(
                    id=spec.id,
                    provider=spec.provider,
                    version=spec.version,
                    status=spec.status_on(today),
                    deprecation_date=spec.deprecation_date.isoformat() if spec.deprecation_date else None,
                    retirement_date=spec.retirement_date.isoformat() if spec.retirement_date else None,
                    aliases=list(aliases),
                )
                for spec, aliases in platform.visible_models(tenant)
            ]
        )

    @app.get("/v1/usage", response_model=UsageModel, responses=_errors(401))
    def usage(tenant: CurrentTenant) -> UsageModel:
        # Always the caller's own tenant. There is no parameter to ask for another one.
        snapshot = platform.usage(tenant)
        return UsageModel(
            tenant=tenant.id,
            team=tenant.team,
            requests_this_minute=snapshot.requests_this_minute,
            tokens_today=snapshot.tokens_today,
            spend_month_micro_usd=snapshot.spend_month_micro_usd,
            budget_month_micro_usd=snapshot.budget_month_micro_usd,
            remaining_month_micro_usd=snapshot.remaining_month_micro_usd,
        )

    @app.get("/v1/admin/costs", response_model=CostReportModel, responses=_errors(401, 403))
    def admin_costs(tenant: CurrentTenant) -> CostReportModel:
        require_admin(tenant)
        return CostReportModel(
            teams=[
                TeamCostModel(
                    team=team.team,
                    requests=team.requests,
                    input_tokens=team.input_tokens,
                    cached_input_tokens=team.cached_input_tokens,
                    output_tokens=team.output_tokens,
                    cost_micro_usd=team.cost_micro_usd,
                    by_model=[
                        ModelCostModel(model=m.model, requests=m.requests, cost_micro_usd=m.cost_micro_usd)
                        for m in sorted(team.by_model.values(), key=lambda item: item.model)
                    ],
                )
                for team in platform.ledger.by_team()
            ],
            total_micro_usd=platform.ledger.total_micro_usd(),
        )

    return app
