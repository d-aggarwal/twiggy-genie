"""Authenticated MCP server for Twiggy Genie."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict
from starlette.responses import PlainTextResponse

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from app.config import get_settings
from app.db import session_scope
from app.security import user_from_token
from app.services.cart import view_cart as service_view_cart


class CartLineOutput(BaseModel):
    dish_id: str
    dish_name: str
    quantity: int
    unit_price: int
    line_total: int


class CartOutput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    cart_id: str | None
    restaurant_id: str | None
    restaurant_name: str | None
    version: int | None
    lines: list[CartLineOutput]
    items: list[CartLineOutput]
    subtotal: int
    estimated_delivery_time: int | None
    eta_minutes: int | None
    user_budget: int | None
    budget_status: str
    avoid_allergens: list[str]


class TwiggyTokenVerifier(TokenVerifier):
    """Validate MCP bearer tokens with Twiggy's existing token store."""

    async def verify_token(self, token: str) -> AccessToken | None:
        with session_scope() as session:
            user = user_from_token(session, token)
            if user is None:
                return None
            return AccessToken(
                token=token,
                client_id="twiggy-genie",
                scopes=[],
                subject=str(user.id),
            )


def create_mcp_server() -> MCPServer:
    settings = get_settings()
    server = MCPServer(
        name="twiggy-genie",
        version="1.0.0",
        token_verifier=TwiggyTokenVerifier(),
        auth=AuthSettings(
            issuer_url="http://localhost",
            required_scopes=[],
            resource_server_url=None,
        ),
    )

    @server.tool(
        name="view_cart",
        description="View the authenticated user's current cart.",
        structured_output=True,
    )
    def view_cart() -> CartOutput:
        access_token = get_access_token()
        if access_token is None:
            raise RuntimeError("Authentication is required.")
        with session_scope() as session:
            user = user_from_token(session, access_token.token)
            if user is None:
                raise RuntimeError("Authentication failed.")
            result: dict[str, Any] = service_view_cart(session, user)
            return CartOutput.model_validate(result)

    return server


def create_mcp_http_app(server: MCPServer):
    settings = get_settings()
    transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=settings.mcp_allowed_hosts,
    )
    return server.streamable_http_app(
        streamable_http_path="/",
        stateless_http=True,
        json_response=True,
        transport_security=transport_security,
    )


class MCPHttpProxy:
    """Stable mount target whose SDK app is replaced per app lifespan."""

    def __init__(self) -> None:
        self._app: Any | None = None

    def set_app(self, app: Any) -> None:
        self._app = app

    def clear_app(self) -> None:
        self._app = None

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if self._app is None:
            await PlainTextResponse("MCP server is not started.", status_code=503)(scope, receive, send)
            return
        await self._app(scope, receive, send)


mcp_http_proxy = MCPHttpProxy()
