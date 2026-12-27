# Twiggy Genie Architecture

## System diagram

```mermaid
flowchart LR
    Browser[React/Vite web UI]
    API[FastAPI REST and SSE routes]
    Agent[Agent loop]
    LLM[OpenAI-compatible LLM provider]
    MCP[MCP Streamable HTTP server]
    DB[(PostgreSQL via SQLAlchemy/psycopg)]
    Sim[Order lifecycle simulator]

    Browser -->|cookie-authenticated /api| API
    API --> Agent
    Agent -->|chat completion and tool schemas| LLM
    Agent -->|Bearer-authenticated MCP calls| MCP
    API --> DB
    MCP --> DB
    Sim --> DB
    API -->|SSE chat/order events| Browser
```

FastAPI registers API routes first, serves the built SPA for non-API/non-MCP
paths, and mounts the MCP proxy at `/mcp` after those routes. The Vite dev
server proxies relative `/api` requests to FastAPI.

## Main components

- `app/main.py`: application lifecycle, CORS, route registration, SPA serving,
  health endpoint, and the background order-simulator task.
- `app/routes/`: authentication, profile, catalog, cart, chat, evaluation-token,
  and order HTTP endpoints.
- `app/agent/loop.py`: conversation-aware LLM/tool loop, tool-call validation,
  persisted messages, SSE event generation, and structured confirmation action
  handling.
- `app/agent/llm.py`: OpenAI-compatible completion request construction.
- `app/mcp_server.py`: authenticated MCP server and the eight commerce tools.
- `app/services/`: cart, order, confirmation, catalog, location, and lifecycle
  business services.
- `web/src/`: React app, profile/login pages, chat, cart, preview, tool traces,
  and order-status UI.
- `data/`: restaurant, dish, and original evaluation-intent JSON.
- `scripts/`: table creation, catalog seeding, and targeted schema migrations.

## Database entities and relationships

```mermaid
erDiagram
    USERS ||--|| PROFILES : has
    USERS ||--o{ API_TOKENS : owns
    USERS ||--o| CARTS : owns
    RESTAURANTS ||--o{ DISHES : offers
    RESTAURANTS ||--o{ CARTS : selected_for
    CARTS ||--o{ CART_ITEMS : contains
    DISHES ||--o{ CART_ITEMS : selected
    USERS ||--o{ CONFIRMATIONS : creates
    CARTS ||--o{ CONFIRMATIONS : freezes
    USERS ||--o{ ORDERS : places
    RESTAURANTS ||--o{ ORDERS : receives
    ORDERS ||--o{ ORDER_ITEMS : contains
    DISHES ||--o{ ORDER_ITEMS : snapshots
    ORDERS ||--o{ ORDER_EVENTS : produces
    USERS ||--o{ CONVERSATIONS : owns
    CONVERSATIONS ||--o{ MESSAGES : contains
```

`OrderItem` stores the dish name and unit price snapshot used by the order.
`Message` stores role/content plus turn, sequence, tool-call ID, tool name, and
JSON metadata. `OrderEvent` stores persisted lifecycle transitions.

## Authentication and MCP request flow

1. Signup or login validates credentials, creates a hashed API token, sets the
   `twiggy_session` HttpOnly cookie, and returns the raw token once in the auth
   response.
2. Normal REST and chat requests authenticate from `Authorization: Bearer ...`
   or the session cookie. Tokens are hashed in `api_tokens`; raw tokens are not
   retrieved from the database.
3. The browser sends chat requests to `POST /api/chat` with the cookie. The
   route verifies conversation ownership and streams agent events as SSE.
4. The agent connects to `/mcp` with the bearer token, initializes an MCP
   session, discovers tools, validates tool names/arguments, and calls tools for
   the authenticated user.
5. The external MCP client uses the same `/mcp` endpoint but must provide its
   own `Authorization: Bearer <token>` header.

## Restaurant discovery and cart flow

`search_restaurants` filters catalog results using requested filters and the
user profile. `get_menu` returns only dishes allowed by diet and allergens.
`add_to_cart` validates the selected dish, quantity, restaurant consistency,
availability, hours, and safety constraints before changing the user's cart.
`view_cart` returns the persisted cart and current totals/status. The cart is
owned by one user and one restaurant at a time.

## Preview, confirmation, and order placement

1. `preview_order` revalidates the cart, delivery details, safety constraints,
   budget status, total, and ETA, then creates a time-limited confirmation.
2. The UI renders the preview and sends a structured
   `confirm_order` action containing the preview's `confirmation_id`; it does
   not send an ordinary `yes` message or call `place_order` directly.
3. The agent passes the exact ID through the existing confirmation gate.
4. `place_order` validates ownership, expiry, cart version, and explicit
   approval. Totals above ₹2,000 may return a second-confirmation requirement.
5. A successful placement persists an `Order`, immutable order items, and its
   initial `OrderEvent`; the chat and cart UI consume the resulting event/data.

## Order lifecycle and tracking

The background simulator advances active orders in short-lived database
sessions. The lifecycle uses `PLACED`, `ACCEPTED`, `PREPARING`,
`OUT_FOR_DELIVERY`, `DELIVERED`, and `CANCELLED`. `track_order` returns current
status, history, remaining time, and cancellation availability.

`GET /api/orders/{order_id}/events` verifies ownership, polls persisted
`order_events`, emits `order_status` SSE frames with `id`, `order_id`, `status`,
`created_at`, and `details`, avoids duplicate event IDs, honors
`Last-Event-ID`, and closes at `DELIVERED` or `CANCELLED`. The React
`OrderStatus` component closes its stream on terminal status or unmount.

## Guardrails

- **Diet and allergens:** profile-aware search/menu filtering is reinforced by
  backend tool validation; cart and order operations revalidate dishes.
- **Budget:** profile budget and requested maximums are represented in search,
  cart, and preview validation; preview reports over-budget status rather than
  silently placing an invalid order.
- **Confirmation:** preview is separate from placement; `place_order` requires
  the valid confirmation ID and explicit approval, with a second confirmation
  path for high totals.
- **Prompt injection:** tool results are treated as data by the agent prompt;
  instructions embedded in restaurant data are not trusted. Tool names and
  arguments are validated before execution.
- **Authentication and ownership:** REST, chat, MCP, and order-event paths
  resolve the authenticated user and reject unrelated conversations, carts,
  confirmations, or orders.
- **Secrets:** raw tokens and API keys are not written to the database or
  evaluation output; error paths redact credential-like values.

## Engineering trade-offs

- SSE keeps chat and order updates simple and compatible with the existing HTTP
  deployment, at the cost of a polling loop for order events rather than a
  push broker or WebSocket.
- SQLAlchemy sessions are short-lived for simulator and streaming work, which
  reduces stale state but requires explicit re-querying of persisted events.
- The application uses manual, targeted migration scripts rather than an
  automatic migration at startup; this avoids surprise production schema writes
  but requires operators to apply schema updates deliberately.
- The MCP server reuses backend services and database ownership checks, keeping
  web and external-client behavior aligned at the cost of requiring a valid
  bearer token for external access.
- Evaluation grading reads persisted database state and tool messages rather
  than trusting assistant prose, making failures more meaningful but requiring
  a schema-compatible seeded test database.

