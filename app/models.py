"""SQLAlchemy models for the Twiggy Genie database schema."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


JSON_TYPE = JSON().with_variant(JSONB, "postgresql")
UTC_TIMESTAMP = DateTime(timezone=True)


class Base(DeclarativeBase):
    """Base class whose metadata is used by the table-creation script."""


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    password_hash: Mapped[str | None] = mapped_column(String(255))
    is_eval: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(UTC_TIMESTAMP, nullable=False, server_default=func.now())

    __table_args__ = (
        # Evaluation users authenticate with an API token, never a password.
        CheckConstraint("NOT is_eval OR password_hash IS NULL", name="ck_users_eval_has_no_password"),
    )

    profile: Mapped[Profile | None] = relationship(back_populates="user", uselist=False)
    api_tokens: Mapped[list[ApiToken]] = relationship(back_populates="user", cascade="all, delete-orphan")
    cart: Mapped[Cart | None] = relationship(back_populates="user", uselist=False)
    confirmations: Mapped[list[Confirmation]] = relationship(back_populates="user")
    orders: Mapped[list[Order]] = relationship(back_populates="user")
    conversations: Mapped[list[Conversation]] = relationship(back_populates="user")


class Profile(Base):
    __tablename__ = "profiles"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False)
    diet: Mapped[str | None] = mapped_column(String(16))
    allergens: Mapped[list[str]] = mapped_column(JSON_TYPE, nullable=False, default=list)
    city: Mapped[str | None] = mapped_column(String(64))
    delivery_address: Mapped[str | None] = mapped_column(Text)
    lat: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    lng: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    budget: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(UTC_TIMESTAMP, nullable=False, server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "diet IS NULL OR diet IN ('veg', 'jain', 'eggetarian', 'nonveg')",
            name="ck_profiles_diet",
        ),
        CheckConstraint("budget IS NULL OR budget > 0", name="ck_profiles_positive_budget"),
    )

    user: Mapped[User] = relationship(back_populates="profile")


class ApiToken(Base):
    __tablename__ = "api_tokens"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(UTC_TIMESTAMP)
    revoked_at: Mapped[datetime | None] = mapped_column(UTC_TIMESTAMP)
    created_at: Mapped[datetime] = mapped_column(UTC_TIMESTAMP, nullable=False, server_default=func.now())

    __table_args__ = (
        CheckConstraint("kind IN ('session', 'mcp', 'eval')", name="ck_api_tokens_kind"),
    )
    user: Mapped[User] = relationship(back_populates="api_tokens")


class Restaurant(Base):
    __tablename__ = "restaurants"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    city: Mapped[str] = mapped_column(String(64), nullable=False)
    cuisine: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    lat: Mapped[Decimal] = mapped_column(Numeric(9, 6), nullable=False)
    lng: Mapped[Decimal] = mapped_column(Numeric(9, 6), nullable=False)
    rating: Mapped[Decimal] = mapped_column(Numeric(2, 1), nullable=False)
    open_hours: Mapped[str] = mapped_column(String(32), nullable=False)
    is_open: Mapped[bool] = mapped_column(Boolean, nullable=False)
    price_band: Mapped[int] = mapped_column(Integer, nullable=False)

    dishes: Mapped[list[Dish]] = relationship(back_populates="restaurant")
    carts: Mapped[list[Cart]] = relationship(back_populates="restaurant")


class Dish(Base):
    __tablename__ = "dishes"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(String(16), ForeignKey("restaurants.id", ondelete="RESTRICT"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    veg_type: Mapped[str] = mapped_column(String(16), nullable=False)
    jain_friendly: Mapped[bool] = mapped_column(Boolean, nullable=False)
    spice_level: Mapped[int] = mapped_column(Integer, nullable=False)
    allergens: Mapped[list[str]] = mapped_column(JSON_TYPE, nullable=False, default=list)
    price: Mapped[int] = mapped_column(Integer, nullable=False)
    prep_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    rating: Mapped[Decimal] = mapped_column(Numeric(2, 1), nullable=False)

    __table_args__ = (
        CheckConstraint("veg_type IN ('veg', 'egg', 'nonveg')", name="ck_dishes_veg_type"),
        # Spice level zero is valid in the inspected dataset.
        CheckConstraint("spice_level BETWEEN 0 AND 5", name="ck_dishes_spice_level"),
        CheckConstraint("price > 0", name="ck_dishes_positive_price"),
        CheckConstraint("prep_minutes > 0", name="ck_dishes_positive_prep_minutes"),
    )

    restaurant: Mapped[Restaurant] = relationship(back_populates="dishes")
    cart_items: Mapped[list[CartItem]] = relationship(back_populates="dish")
    order_items: Mapped[list[OrderItem]] = relationship(back_populates="dish")


class Cart(Base):
    __tablename__ = "carts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False)
    restaurant_id: Mapped[str] = mapped_column(String(16), ForeignKey("restaurants.id", ondelete="RESTRICT"), nullable=False)
    avoid_allergens: Mapped[list[str]] = mapped_column(JSON_TYPE, nullable=False, default=list)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(UTC_TIMESTAMP, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(UTC_TIMESTAMP, nullable=False, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        CheckConstraint("version > 0", name="ck_carts_positive_version"),
    )

    user: Mapped[User] = relationship(back_populates="cart")
    restaurant: Mapped[Restaurant] = relationship(back_populates="carts")
    items: Mapped[list[CartItem]] = relationship(back_populates="cart", cascade="all, delete-orphan")
    confirmations: Mapped[list[Confirmation]] = relationship(back_populates="cart")


class CartItem(Base):
    __tablename__ = "cart_items"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    cart_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("carts.id", ondelete="CASCADE"), nullable=False)
    dish_id: Mapped[str] = mapped_column(String(16), ForeignKey("dishes.id", ondelete="RESTRICT"), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTC_TIMESTAMP, nullable=False, server_default=func.now())

    __table_args__ = (
        UniqueConstraint("cart_id", "dish_id", name="uq_cart_items_cart_dish"),
        CheckConstraint("quantity BETWEEN 1 AND 20", name="ck_cart_items_quantity"),
    )
    cart: Mapped[Cart] = relationship(back_populates="items")
    dish: Mapped[Dish] = relationship(back_populates="cart_items")


class Confirmation(Base):
    __tablename__ = "confirmations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    cart_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("carts.id", ondelete="RESTRICT"), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    cart_version: Mapped[int] = mapped_column(Integer, nullable=False)
    total_inr: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSON_TYPE, nullable=False)
    stage: Mapped[str] = mapped_column(String(32), nullable=False, default="PENDING")
    expiry: Mapped[datetime] = mapped_column(UTC_TIMESTAMP, nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(UTC_TIMESTAMP)
    order_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("orders.id", ondelete="SET NULL"), unique=True
    )
    created_at: Mapped[datetime] = mapped_column(UTC_TIMESTAMP, nullable=False, server_default=func.now())

    __table_args__ = (
        CheckConstraint("cart_version > 0", name="ck_confirmations_positive_cart_version"),
        CheckConstraint("total_inr >= 0", name="ck_confirmations_nonnegative_total_inr"),
    )

    user: Mapped[User] = relationship(back_populates="confirmations")
    cart: Mapped[Cart] = relationship(back_populates="confirmations")
    order: Mapped[Order | None] = relationship(back_populates="confirmation", uselist=False)


ORDER_STATUSES = (
    "'PLACED'",
    "'ACCEPTED'",
    "'PREPARING'",
    "'OUT_FOR_DELIVERY'",
    "'DELIVERED'",
    "'CANCELLED'",
)


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    restaurant_id: Mapped[str] = mapped_column(String(16), ForeignKey("restaurants.id", ondelete="RESTRICT"), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="PLACED")
    total_inr: Mapped[int] = mapped_column(Integer, nullable=False)
    address: Mapped[str] = mapped_column(Text, nullable=False)
    eta_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    placed_at: Mapped[datetime] = mapped_column(UTC_TIMESTAMP, nullable=False, server_default=func.now())
    cancelled_at: Mapped[datetime | None] = mapped_column(UTC_TIMESTAMP)

    __table_args__ = (
        CheckConstraint(
            f"status IN ({', '.join(ORDER_STATUSES)})", name="ck_orders_status"
        ),
        CheckConstraint("total_inr >= 0", name="ck_orders_nonnegative_total_inr"),
        CheckConstraint("eta_minutes >= 0", name="ck_orders_nonnegative_eta_minutes"),
    )
    user: Mapped[User] = relationship(back_populates="orders")
    restaurant: Mapped[Restaurant] = relationship()
    confirmation: Mapped[Confirmation | None] = relationship(
        back_populates="order", uselist=False
    )
    items: Mapped[list[OrderItem]] = relationship(back_populates="order", cascade="all, delete-orphan")
    events: Mapped[list[OrderEvent]] = relationship(back_populates="order", cascade="all, delete-orphan")


class OrderItem(Base):
    __tablename__ = "order_items"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("orders.id", ondelete="CASCADE"), nullable=False)
    dish_id: Mapped[str] = mapped_column(String(16), ForeignKey("dishes.id", ondelete="RESTRICT"), nullable=False)
    dish_name: Mapped[str] = mapped_column(String(255), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        UniqueConstraint("order_id", "dish_id", name="uq_order_items_order_dish"),
        CheckConstraint("quantity BETWEEN 1 AND 20", name="ck_order_items_quantity"),
        CheckConstraint("unit_price > 0", name="ck_order_items_positive_unit_price"),
    )
    order: Mapped[Order] = relationship(back_populates="items")
    dish: Mapped[Dish] = relationship(back_populates="order_items")


class OrderEvent(Base):
    __tablename__ = "order_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("orders.id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSON_TYPE)
    created_at: Mapped[datetime] = mapped_column(UTC_TIMESTAMP, nullable=False, server_default=func.now())

    __table_args__ = (
        UniqueConstraint("order_id", "status", name="uq_order_events_order_status"),
        CheckConstraint(
            f"status IN ({', '.join(ORDER_STATUSES)})",
            name="ck_order_events_status",
        ),
    )
    order: Mapped[Order] = relationship(back_populates="events")


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTC_TIMESTAMP, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(UTC_TIMESTAMP, nullable=False, server_default=func.now(), onupdate=func.now())

    user: Mapped[User] = relationship(back_populates="conversations")
    messages: Mapped[list[Message]] = relationship(back_populates="conversation", cascade="all, delete-orphan")


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    turn_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, default=uuid.uuid4, index=True)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    tool_call_id: Mapped[str | None] = mapped_column(String(255), index=True)
    tool_name: Mapped[str | None] = mapped_column(String(128))
    message_metadata: Mapped[dict[str, Any] | None] = mapped_column("metadata", JSON_TYPE)
    created_at: Mapped[datetime] = mapped_column(UTC_TIMESTAMP, nullable=False, server_default=func.now())

    __table_args__ = (
        UniqueConstraint("conversation_id", "sequence", name="uq_messages_conversation_sequence"),
    )

    conversation: Mapped[Conversation] = relationship(back_populates="messages")
