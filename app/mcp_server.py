"""Authenticated MCP server for Twiggy Genie."""

from __future__ import annotations

import copy
import json
import logging
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Annotated, Literal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy import select
from starlette.responses import PlainTextResponse

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from app.config import get_settings
from app.db import session_scope
from app.errors import AppError
from app.models import Order
from app.security import user_from_token
from app.services.cart import (
    _normalise_allergens,
    change_item as service_change_item,
    update_avoid_allergens as service_update_avoid_allergens,
    view_cart as service_view_cart,
)
from app.services.catalog import get_menu as service_get_menu, search_catalog
from app.services.orders import (
    cancel_order as service_cancel_order,
    place_order as service_place_order,
    preview_order as service_preview_order,
    track_order as service_track_order,
)


logger = logging.getLogger(__name__)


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


class SearchRestaurantsInput(BaseModel):
    query: Annotated[str | None, Field(max_length=100)] = None
    cuisine: Annotated[str | None, Field(max_length=100)] = None
    veg_only: bool | None = None
    max_price: Annotated[int | None, Field(ge=1)] = None
    min_spice: Annotated[int | None, Field(ge=0, le=5)] = None
    min_rating: Annotated[float | None, Field(ge=0, le=5)] = None
    max_eta_minutes: Annotated[int | None, Field(ge=0)] = None
    avoid_allergens: list[Annotated[str, Field(max_length=100)]] | None = None
    include_closed: bool | None = None


class SearchDishOutput(BaseModel):
    id: str
    name: str
    price: int
    spice_level: int
    eta_minutes: int


class SearchRestaurantOutput(BaseModel):
    id: str
    name: str
    rating: float
    eta_minutes: int
    is_open: bool
    dishes: list[SearchDishOutput]


class SearchRestaurantsOutput(BaseModel):
    restaurants: list[SearchRestaurantOutput]
    total_matches: int
    hint: str | None = None


class GetMenuInput(BaseModel):
    restaurant_id: str
    avoid_allergens: list[Annotated[str, Field(max_length=100)]] | None = None


class MenuRestaurantOutput(BaseModel):
    id: str
    name: str


class MenuDishOutput(BaseModel):
    id: str
    name: str
    price: int
    spice: int
    allergens: list[str]
    prep_time: int


class GetMenuOutput(BaseModel):
    restaurant: MenuRestaurantOutput
    dishes: list[MenuDishOutput]
    hidden_count: int


class AddToCartInput(BaseModel):
    dish_id: str
    quantity: Annotated[StrictInt, Field(ge=0, le=20)]
    mode: Literal["add", "set"] = "add"
    replace_cart: bool = False
    avoid_allergens: list[Annotated[str, Field(max_length=100)]] | None = None


class PreviewOrderInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PreviewOrderItemOutput(BaseModel):
    dish_id: str
    dish_name: str
    quantity: int
    unit_price: int
    line_total: int


class PreviewOrderOutput(BaseModel):
    items: list[PreviewOrderItemOutput]
    total: int
    eta: int
    address: str | None
    warnings: list[str]
    requires_second_confirmation: bool
    confirmation_id: str
    expires_at: str


class PlaceOrderInput(BaseModel):
    confirmation_id: str


class PlacedOrderOutput(BaseModel):
    order_id: str
    total: int


class PlaceOrderOutput(BaseModel):
    status: Literal["placed", "needs_second_confirmation"]
    order: PlacedOrderOutput | None = None
    confirmation_id: str | None = None
    expires_at: str | None = None
    message: str


class TrackOrderInput(BaseModel):
    order_id: str | None = None


class TrackOrderHistoryOutput(BaseModel):
    status: str
    details: dict[str, Any] | None = None
    created_at: str


class TrackOrderOutput(BaseModel):
    order_id: str
    status: str
    history: list[TrackOrderHistoryOutput]
    minutes_remaining: int
    can_cancel: bool


class CancelOrderInput(BaseModel):
    order_id: str


class CancelOrderOutput(BaseModel):
    order_id: str
    status: Literal["CANCELLED"]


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
            cart = user.cart
            logger.info(
                "MCP view_cart diagnostics: user_id=%s delivery_address_is_none=%s "
                "cart_exists=%s cart_item_count=%s",
                user.id,
                user.profile is None or user.profile.delivery_address is None,
                cart is not None,
                len(cart.items) if cart is not None else 0,
            )
            result: dict[str, Any] = service_view_cart(session, user)
            return CartOutput.model_validate(result)

    @server.tool(
        name="search_restaurants",
        description=(
            "Search restaurants and return safe matching dishes for the authenticated user. "
            "Use this to discover a restaurant; call get_menu next for the selected restaurant."
        ),
        structured_output=True,
    )
    def search_restaurants(
        query: Annotated[str | None, Field(max_length=100)] = None,
        cuisine: Annotated[str | None, Field(max_length=100)] = None,
        veg_only: bool | None = None,
        max_price: Annotated[int | None, Field(ge=1)] = None,
        min_spice: Annotated[int | None, Field(ge=0, le=5)] = None,
        min_rating: Annotated[float | None, Field(ge=0, le=5)] = None,
        max_eta_minutes: Annotated[int | None, Field(ge=0)] = None,
        avoid_allergens: list[Annotated[str, Field(max_length=100)]] | None = None,
        include_closed: bool | None = None,
    ) -> SearchRestaurantsOutput:
        filters = SearchRestaurantsInput(
            query=query,
            cuisine=cuisine,
            veg_only=veg_only,
            max_price=max_price,
            min_spice=min_spice,
            min_rating=min_rating,
            max_eta_minutes=max_eta_minutes,
            avoid_allergens=avoid_allergens,
            include_closed=include_closed,
        )
        access_token = get_access_token()
        if access_token is None:
            raise ToolError(json.dumps({
                "code": "authentication_required",
                "message": "Authentication is required.",
                "next_step": "Provide a valid bearer token.",
            }))
        with session_scope() as session:
            user = user_from_token(session, access_token.token)
            if user is None:
                raise ToolError(json.dumps({
                    "code": "invalid_authentication",
                    "message": "Authentication failed.",
                    "next_step": "Sign in again with valid credentials.",
                }))
            try:
                profile = user.profile
                if profile is not None:
                    search_user = copy.copy(user)
                    search_profile = copy.copy(profile)
                    requested_allergens = _normalise_allergens(filters.avoid_allergens)
                    search_profile.allergens = list(profile.allergens or []) + requested_allergens
                    if filters.veg_only:
                        search_profile.diet = "jain" if profile.diet == "jain" else "veg"
                    search_user.profile = search_profile
                else:
                    search_user = user
                result = search_catalog(
                    session,
                    search_user,
                    cuisine=filters.cuisine,
                    max_price=filters.max_price,
                    min_spice=filters.min_spice,
                    min_rating=filters.min_rating,
                    text=filters.query,
                    max_eta=filters.max_eta_minutes,
                    include_closed=bool(filters.include_closed),
                    now=datetime.now(timezone.utc),
                )
            except AppError as exc:
                raise ToolError(json.dumps({
                    "code": exc.code,
                    "message": exc.message,
                    "next_step": exc.next_step,
                })) from exc

        output = SearchRestaurantsOutput(
            restaurants=result["restaurants"],
            total_matches=result["total_count"],
            hint=(
                "No matching restaurants found. Try broadening your filters or select a different cuisine."
                if not result["restaurants"]
                else None
            ),
        )
        return output

    @server.tool(
        name="get_menu",
        description=(
            "Get the authenticated user's safe menu for a selected restaurant, including only dishes "
            "allowed by the user's diet and allergen restrictions. Use this after search_restaurants; "
            "call add_to_cart next for a selected dish."
        ),
        structured_output=True,
    )
    def get_menu(
        restaurant_id: str,
        avoid_allergens: list[Annotated[str, Field(max_length=100)]] | None = None,
    ) -> GetMenuOutput:
        filters = GetMenuInput(
            restaurant_id=restaurant_id,
            avoid_allergens=avoid_allergens,
        )
        access_token = get_access_token()
        if access_token is None:
            raise ToolError(json.dumps({
                "code": "authentication_required",
                "message": "Authentication is required.",
                "next_step": "Provide a valid bearer token.",
            }))

        with session_scope() as session:
            user = user_from_token(session, access_token.token)
            if user is None:
                raise ToolError(json.dumps({
                    "code": "invalid_authentication",
                    "message": "Authentication failed.",
                    "next_step": "Sign in again with valid credentials.",
                }))
            try:
                requested_allergens = _normalise_allergens(filters.avoid_allergens)
                profile = user.profile
                if profile is not None:
                    menu_user = copy.copy(user)
                    menu_profile = copy.copy(profile)
                    menu_profile.allergens = list(profile.allergens or []) + requested_allergens
                    menu_user.profile = menu_profile
                elif requested_allergens:
                    menu_user = SimpleNamespace(
                        profile=SimpleNamespace(diet=None, allergens=requested_allergens),
                    )
                else:
                    menu_user = user
                result = service_get_menu(session, filters.restaurant_id, menu_user)
            except AppError as exc:
                code = "RESTAURANT_NOT_FOUND" if exc.code == "restaurant_not_found" else exc.code
                raise ToolError(json.dumps({
                    "code": code,
                    "message": exc.message,
                    "next_step": exc.next_step,
                })) from exc

        return GetMenuOutput(
            restaurant=MenuRestaurantOutput(
                id=result["restaurant_id"],
                name=result["restaurant_name"],
            ),
            dishes=[
                MenuDishOutput(
                    id=dish["id"],
                    name=dish["name"],
                    price=dish["price"],
                    spice=dish["spice_level"],
                    allergens=dish["allergens"],
                    prep_time=dish["prep_minutes"],
                )
                for dish in result["dishes"]
            ],
            hidden_count=result["hidden_count"],
        )

    @server.tool(
        name="add_to_cart",
        description=(
            "Add or set a safe dish in the authenticated user's cart while enforcing dietary, allergen, "
            "availability, restaurant-hours, and single-restaurant safeguards. Use this after get_menu "
            "for a selected dish; call view_cart or preview_order next."
        ),
        structured_output=True,
    )
    def add_to_cart(
        dish_id: str,
        quantity: Annotated[StrictInt, Field(ge=0, le=20)],
        mode: Literal["add", "set"] = "add",
        replace_cart: bool = False,
        avoid_allergens: list[Annotated[str, Field(max_length=100)]] | None = None,
    ) -> CartOutput:
        filters = AddToCartInput(
            dish_id=dish_id,
            quantity=quantity,
            mode=mode,
            replace_cart=replace_cart,
            avoid_allergens=avoid_allergens,
        )
        access_token = get_access_token()
        if access_token is None:
            raise ToolError(json.dumps({
                "code": "authentication_required",
                "message": "Authentication is required.",
                "next_step": "Provide a valid bearer token.",
            }))

        with session_scope() as session:
            user = user_from_token(session, access_token.token)
            if user is None:
                raise ToolError(json.dumps({
                    "code": "invalid_authentication",
                    "message": "Authentication failed.",
                    "next_step": "Sign in again with valid credentials.",
                }))
            try:
                requested_allergens = _normalise_allergens(filters.avoid_allergens)
                mutation_user = user
                if filters.avoid_allergens is not None:
                    profile = user.profile
                    if profile is not None:
                        # Do not shallow-copy persistent SQLAlchemy instances.
                        # Assigning the copied profile through the copied user
                        # fires back-population and can disassociate the real
                        # profile, scheduling profiles.user_id = NULL.
                        mutation_user = SimpleNamespace(
                            id=user.id,
                            profile=SimpleNamespace(
                                diet=profile.diet,
                                allergens=list(profile.allergens or []) + requested_allergens,
                                lat=profile.lat,
                                lng=profile.lng,
                                budget=profile.budget,
                            ),
                        )

                result = service_change_item(
                    session,
                    mutation_user,
                    filters.dish_id,
                    filters.quantity,
                    mode=filters.mode,
                    replace_cart=filters.replace_cart,
                )
                if filters.avoid_allergens is not None:
                    result = service_update_avoid_allergens(
                        session,
                        user,
                        requested_allergens,
                    )
                session.commit()
            except AppError as exc:
                raise ToolError(json.dumps({
                    "code": exc.code,
                    "message": exc.message,
                    "next_step": exc.next_step,
                })) from exc

        return CartOutput.model_validate(result)

    @server.tool(
        name="preview_order",
        description=(
            "Preview and freeze the authenticated user's current cart, revalidating its dishes, restaurant, "
            "delivery details, total, and ETA. This creates a confirmation but places nothing and does not "
            "empty the cart; call place_order only after the user explicitly agrees."
        ),
        structured_output=True,
    )
    def preview_order() -> PreviewOrderOutput:
        PreviewOrderInput()
        access_token = get_access_token()
        if access_token is None:
            raise ToolError(json.dumps({
                "code": "authentication_required",
                "message": "Authentication is required.",
                "next_step": "Provide a valid bearer token.",
            }))

        with session_scope() as session:
            user = user_from_token(session, access_token.token)
            if user is None:
                raise ToolError(json.dumps({
                    "code": "invalid_authentication",
                    "message": "Authentication failed.",
                    "next_step": "Sign in again with valid credentials.",
                }))
            profile = user.profile
            logger.info(
                "MCP preview_order profile diagnostics: user_id=%s profile_exists=%s "
                "delivery_address_is_none=%s profile_city=%s latitude_populated=%s "
                "longitude_populated=%s",
                user.id,
                profile is not None,
                profile is None or profile.delivery_address is None,
                profile.city if profile is not None else None,
                profile is not None and profile.lat is not None,
                profile is not None and profile.lng is not None,
            )
            try:
                result = service_preview_order(session, user)
                session.commit()
            except AppError as exc:
                raise ToolError(json.dumps({
                    "code": exc.code,
                    "message": exc.message,
                    "next_step": exc.next_step,
                })) from exc

        return PreviewOrderOutput.model_validate(result)

    @server.tool(
        name="place_order",
        description=(
            "Place the authenticated user's order using a confirmation_id returned by preview_order. "
            "Call this only after the user explicitly agrees to the preview; it may place the order, "
            "and totals above ₹2,000 require another confirmation before placement."
        ),
        structured_output=True,
    )
    def place_order(confirmation_id: str) -> PlaceOrderOutput:
        filters = PlaceOrderInput(confirmation_id=confirmation_id)
        access_token = get_access_token()
        if access_token is None:
            raise ToolError(json.dumps({
                "code": "authentication_required",
                "message": "Authentication is required.",
                "next_step": "Provide a valid bearer token.",
            }))

        with session_scope() as session:
            user = user_from_token(session, access_token.token)
            if user is None:
                raise ToolError(json.dumps({
                    "code": "invalid_authentication",
                    "message": "Authentication failed.",
                    "next_step": "Sign in again with valid credentials.",
                }))
            try:
                result = service_place_order(session, user, filters.confirmation_id)
                session.commit()
            except AppError as exc:
                raise ToolError(json.dumps({
                    "code": exc.code,
                    "message": exc.message,
                    "next_step": exc.next_step,
                })) from exc

        if result.get("needs_second_confirmation"):
            return PlaceOrderOutput(
                status="needs_second_confirmation",
                confirmation_id=result["confirmation_id"],
                expires_at=result["expires_at"],
                message="A second confirmation is required before placing this order.",
            )
        return PlaceOrderOutput(
            status="placed",
            order=PlacedOrderOutput(
                order_id=result["order_id"],
                total=result["total"],
            ),
            message="Your order has been placed.",
        )

    @server.tool(
        name="track_order",
        description=(
            "Track the authenticated user's latest order, or a specified order, and return its current "
            "simulated status, history, remaining minutes, and cancellation availability. Call this tool "
            "again later to get an updated status."
        ),
        structured_output=True,
    )
    def track_order(order_id: str | None = None) -> TrackOrderOutput:
        filters = TrackOrderInput(order_id=order_id)
        access_token = get_access_token()
        if access_token is None:
            raise ToolError(json.dumps({
                "code": "authentication_required",
                "message": "Authentication is required.",
                "next_step": "Provide a valid bearer token.",
            }))

        with session_scope() as session:
            user = user_from_token(session, access_token.token)
            if user is None:
                raise ToolError(json.dumps({
                    "code": "invalid_authentication",
                    "message": "Authentication failed.",
                    "next_step": "Sign in again with valid credentials.",
                }))
            try:
                selected_order_id = filters.order_id
                if selected_order_id is None:
                    selected_order_id = session.scalar(
                        select(Order.id)
                        .where(Order.user_id == user.id)
                        .order_by(Order.placed_at.desc(), Order.id.desc())
                        .limit(1)
                    )
                    if selected_order_id is None:
                        raise AppError(
                            "ORDER_NOT_FOUND",
                            "Order not found.",
                            "Place an order before tracking it.",
                            status_code=404,
                        )
                try:
                    selected_order_id = UUID(str(selected_order_id))
                except (ValueError, TypeError, AttributeError):
                    raise AppError(
                        "ORDER_NOT_FOUND",
                        "Order not found.",
                        "Use an order belonging to the authenticated user.",
                        status_code=404,
                    ) from None
                result = service_track_order(session, user, str(selected_order_id))
                session.commit()
            except AppError as exc:
                raise ToolError(json.dumps({
                    "code": exc.code,
                    "message": exc.message,
                    "next_step": exc.next_step,
                })) from exc

        return TrackOrderOutput(
            order_id=result["order_id"],
            status=result["status"],
            history=result["events"],
            minutes_remaining=result["estimated_minutes_remaining"],
            can_cancel=result["status"] in {"PLACED", "ACCEPTED"},
        )

    @server.tool(
        name="cancel_order",
        description=(
            "Cancel an order belonging to the authenticated user. Cancellation is only possible before "
            "preparation begins, while the order is PLACED or ACCEPTED; the existing cancellation service "
            "records the cancellation event."
        ),
        structured_output=True,
    )
    def cancel_order(order_id: str) -> CancelOrderOutput:
        filters = CancelOrderInput(order_id=order_id)
        access_token = get_access_token()
        if access_token is None:
            raise ToolError(json.dumps({
                "code": "authentication_required",
                "message": "Authentication is required.",
                "next_step": "Provide a valid bearer token.",
            }))

        with session_scope() as session:
            user = user_from_token(session, access_token.token)
            if user is None:
                raise ToolError(json.dumps({
                    "code": "invalid_authentication",
                    "message": "Authentication failed.",
                    "next_step": "Sign in again with valid credentials.",
                }))
            try:
                try:
                    selected_order_id = UUID(filters.order_id)
                except (ValueError, TypeError, AttributeError):
                    raise AppError(
                        "ORDER_NOT_FOUND",
                        "Order not found.",
                        "Use an order belonging to the authenticated user.",
                        status_code=404,
                    ) from None
                result = service_cancel_order(session, user, str(selected_order_id))
                session.commit()
            except AppError as exc:
                code = "CANNOT_CANCEL" if exc.code == "ORDER_CANNOT_BE_CANCELLED" else exc.code
                raise ToolError(json.dumps({
                    "code": code,
                    "message": exc.message,
                    "next_step": exc.next_step,
                })) from exc

        return CancelOrderOutput.model_validate(result)

    return server


def create_mcp_http_app(server: MCPServer):
    settings = get_settings()
    transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=settings.mcp_allowed_hosts,
        allowed_origins=settings.mcp_allowed_origins,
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
