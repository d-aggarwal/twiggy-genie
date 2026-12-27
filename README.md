# Twiggy Genie

Twiggy Genie is a food-ordering assistant with a React web UI, a FastAPI
backend, an authenticated Streamable HTTP MCP server, and a PostgreSQL-backed
restaurant, cart, order, and conversation model.

## Live deployment

- Website and backend: [https://twiggy-genie-kq98.onrender.com](https://twiggy-genie-kq98.onrender.com)
- Health check: [https://twiggy-genie-kq98.onrender.com/api/health](https://twiggy-genie-kq98.onrender.com/api/health)
- MCP endpoint: [https://twiggy-genie-kq98.onrender.com/mcp](https://twiggy-genie-kq98.onrender.com/mcp)
- Source repository: [github.com/d-aggarwal/twiggy-genie](https://github.com/d-aggarwal/twiggy-genie)

The website and backend are served by the same FastAPI deployment. The MCP
endpoint requires a valid Twiggy bearer token.

## Features and stack

- Signup, login, logout, profile editing, diet/allergen/city/budget preferences,
  and one-time display of a newly issued MCP-compatible token.
- Chat UI with SSE streaming, readable tool traces, cart panel, order preview,
  structured confirmation, and live order tracking.
- Authenticated MCP tools for restaurant discovery, menus, cart changes, order
  preview/placement, tracking, and cancellation.
- FastAPI, SQLAlchemy 2, PostgreSQL, `psycopg`, Pydantic, Argon2, and the MCP
  Python SDK.
- React and Vite frontend, served from `web/dist` by FastAPI in production.
- OpenAI-compatible LLM client configuration.

## Architecture overview

The browser calls relative `/api/...` routes and uses the `twiggy_session`
HttpOnly cookie for normal authentication. The chat route streams agent events
as SSE. The agent connects to the authenticated MCP endpoint, discovers the
available tools, and persists conversation messages. See
[ARCHITECTURE.md](./ARCHITECTURE.md) for the component and data-flow diagrams.

## Local setup from a fresh clone

```powershell
git clone https://github.com/d-aggarwal/twiggy-genie.git
Set-Location twiggy-genie

py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
npm --prefix web install
```

Python 3.13.2 is pinned in [.python-version](./.python-version).

## Environment variables

Copy the checked-in template and fill in local/test values:

```powershell
Copy-Item .env.example .env
```

Required values in [.env.example](./.env.example):

```dotenv
DATABASE_URL=postgresql+psycopg://<user>:<password>@<host>:5432/<database>
LLM_API_KEY=<provider-key>
LLM_BASE_URL=https://<provider-api>/v1
LLM_MODEL=<provider-model>
MCP_ENDPOINT=
MCP_ALLOWED_HOSTS=["localhost:*","127.0.0.1:*","[::1]:*"]
MCP_ALLOWED_ORIGINS=["http://localhost:6274"]
```

Do not commit `.env`, API keys, passwords, or bearer tokens. `MCP_ENDPOINT` is
optional locally; when unset, the chat route derives the local `/mcp` endpoint.

## Database creation and dataset seeding

Create tables and seed the checked-in catalog:

```powershell
python scripts/create_tables.py --database development
python scripts/seed.py
```

The seed script validates and upserts the 120 restaurant and 3,000 dish records
from [data/restaurants.json](./data/restaurants.json) and
[data/dishes.json](./data/dishes.json). For a separate test database, set
`DATABASE_URL` to that database for the command and verify the selected database
before running it. Schema updates are manual scripts under [scripts/](./scripts/),
including [migrate_conversation_messages.py](./scripts/migrate_conversation_messages.py).

## Run the backend and frontend

Run FastAPI from the repository root:

```powershell
\.venv\Scripts\Activate.ps1
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

For Vite development, use a second terminal:

```powershell
npm --prefix web run dev
```

The Vite configuration proxies `/api` to `http://127.0.0.1:8000`. For a
production-style local run, build the frontend and start FastAPI; FastAPI serves
the built SPA from `web/dist` and leaves `/api` and `/mcp` to their own routes:

```powershell
npm --prefix web run build
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

## Signup, login, and profile

Open the website, create an account with an email, password, and delivery
address, then set city, diet, allergens, and budget on the profile page. Normal
authentication uses the HttpOnly session cookie. Signup/login also returns a
new raw token; the UI displays that token once on the profile page with a copy
button and does not persist it in browser storage.

## Create an evaluation token

The evaluation endpoint creates a fresh eval user and returns a bearer token.
Use it only against a local/test deployment:

```powershell
curl.exe -X POST http://127.0.0.1:8000/api/eval/token `
  -H "Content-Type: application/json" `
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

The response is `{"token":"..."}`. Do not log or commit the returned token.

## External MCP client

Configure an MCP client with the Streamable HTTP URL
`https://twiggy-genie-kq98.onrender.com/mcp` and an HTTP Authorization header:

```text
Authorization: Bearer <fresh-twiggy-token>
```

Create a fresh token with the endpoint above, using the deployed URL only when
you intentionally target the deployment. MCP authentication accepts bearer
tokens; the web session cookie is not a replacement for the MCP bearer header.
External Codex MCP client connectivity has not been verified in this repository.

## MCP tools

| Tool | Purpose |
| --- | --- |
| `search_restaurants` | Discover restaurants and safe matching dishes using the user profile and search filters. |
| `get_menu` | Return a selected restaurant's safe menu. |
| `add_to_cart` | Add or set a safe dish while enforcing dietary, allergen, availability, hours, and single-restaurant rules. |
| `view_cart` | View the authenticated user's current cart. |
| `preview_order` | Revalidate and freeze the cart, calculate total/ETA, and create a confirmation without placing an order. |
| `place_order` | Place an order only with a valid `confirmation_id` and explicit approval; totals above ₹2,000 can require a second confirmation. |
| `track_order` | Return simulated order status, history, remaining time, and cancellation availability. |
| `cancel_order` | Cancel an eligible owned order before preparation and record the cancellation event. |

## Tests and evaluations

Backend tests:

```powershell
\.venv\Scripts\Activate.ps1
pytest -q
```

Frontend tests and production build:

```powershell
npm --prefix web test
npm --prefix web run build
```

The evaluation runner reads the original 40-intent dataset and independently
grades persisted database state:

```powershell
python evals/run_evals.py --count 3 --base-url http://127.0.0.1:8000 `
  --database-url $env:TEST_DATABASE_URL --output-dir evals/results
```

The runner requires a local/test API and database unless `--allow-remote` is
explicitly supplied. It records per-intent failures, tool calls, latency, token
usage when emitted, and cost only when pricing is configured through
`EVAL_PROMPT_PRICE_PER_1M` and `EVAL_COMPLETION_PRICE_PER_1M`.

### Recorded evaluation status

- The original 40-intent baseline is preserved in
  [evals/results/baseline.json](./evals/results/baseline.json) and
  [evals/results/baseline.md](./evals/results/baseline.md). It contains 40
  failed records because the test database was missing `messages.turn_id` and
  related T23 message columns during independent grading. These are
  infrastructure failures, not successful task results.
- The smaller recorded evaluation is in [evals/results.json](./evals/results.json)
  and [evals/results.md](./evals/results.md): 3 intents, 2 passed, 1 failed,
  for a 66.7% task success rate. It reports 0 constraint violations, an
  average of 1.67 tool calls, and unavailable token/cost metrics.
- A corrected 40-intent result was not completed after the schema migration;
  the attempted rerun encountered Groq HTTP 429 rate limits and was
  interrupted. No `baseline_valid.json` or `baseline_valid.md` is claimed here.

## Known limitations

- Order progression is a backend simulator, not a live delivery-provider
  integration.
- LLM availability, quotas, and rate limits affect evaluation runs.
- Evaluation grading requires a schema-compatible PostgreSQL test database and
  seeded catalog data.
- External Codex MCP client connectivity remains unverified.
- No real screenshots are checked into this repository.
