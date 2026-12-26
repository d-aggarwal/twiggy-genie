# Twiggy Genie

Twiggy Genie is an AI-powered food ordering assistant. Users can place orders
through the Genie web app or through compatible external AI clients using the
Model Context Protocol (MCP).

## Live deployment

- Backend: [https://twiggy-genie-kq98.onrender.com](https://twiggy-genie-kq98.onrender.com)
- Health check: [https://twiggy-genie-kq98.onrender.com/api/health](https://twiggy-genie-kq98.onrender.com/api/health)
- MCP endpoint: [https://twiggy-genie-kq98.onrender.com/mcp](https://twiggy-genie-kq98.onrender.com/mcp)

The MCP endpoint requires a valid Twiggy bearer token. The health endpoint
reports process health and does not require an external service call.

## Architecture

- **FastAPI backend:** REST routes and the application lifecycle are defined in
  `app/main.py`.
- **PostgreSQL database:** The application uses PostgreSQL through SQLAlchemy
  and `psycopg`; the deployed database is hosted on Neon.
- **MCP server:** The authenticated MCP server is exposed at `/mcp` using
  Streamable HTTP.
- **Genie frontend and agent:** The Genie frontend and agent are clients of
  this backend and MCP endpoint. Their source is not included in this
  repository; this repository contains the backend, dataset, scripts, and
  tests.

### MCP tools

The server exposes these eight authenticated tools:

| Tool | Purpose |
| --- | --- |
| `search_restaurants` | Find restaurants and safe matching dishes for the authenticated user's dietary, allergen, city, and budget profile. |
| `get_menu` | Return the safe menu for a selected restaurant. |
| `add_to_cart` | Add or set a safe dish in the user's cart while enforcing dietary, allergen, availability, restaurant-hours, and single-restaurant safeguards. |
| `view_cart` | View the authenticated user's current cart. |
| `preview_order` | Revalidate and freeze the cart, calculate the total and ETA, and create a confirmation without placing the order. |
| `place_order` | Place the order after explicit agreement to the preview. It requires the valid `confirmation_id` returned by `preview_order`. |
| `track_order` | Return the latest or specified order's simulated status, history, remaining time, and cancellation availability. |
| `cancel_order` | Cancel an eligible order before preparation begins and record the cancellation event. |

`place_order` must not be called with an arbitrary identifier: it requires the
valid confirmation ID produced by `preview_order` for the current cart.

## Setup

### Python environment

The repository pins Python 3.13.2 in `.python-version`. Create and activate a
virtual environment with Python 3.13.2:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python --version
```

The version check should report Python 3.13.2. On systems where the Python
launcher is unavailable, use the installed Python 3.13.2 executable directly.

### Install dependencies

```powershell
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

### Environment variables

Create a local `.env` file with placeholders replaced by your own values. Do
not commit `.env` or real credentials.

```dotenv
DATABASE_URL=postgresql+psycopg://<username>:<password>@<host>:5432/<database>?sslmode=require
LLM_API_KEY=<your-llm-api-key>
LLM_BASE_URL=https://<llm-provider>/<api-path>
LLM_MODEL=<model-name>
MCP_ALLOWED_HOSTS=["localhost:*","127.0.0.1:*","[::1]:*"]
MCP_ALLOWED_ORIGINS=["http://localhost:6274"]
```

`DATABASE_URL`, `LLM_API_KEY`, `LLM_BASE_URL`, and `LLM_MODEL` are required by
the application. `MCP_ALLOWED_HOSTS` and `MCP_ALLOWED_ORIGINS` should be set to
the production host and frontend origins when deploying.

### Database setup and dataset seeding

Create or verify the database tables first, then validate and seed the catalog:

```powershell
python scripts/create_tables.py
python scripts/seed.py
```

The seed script loads `data/restaurants.json` and `data/dishes.json`, validates
the records, and upserts the restaurant and dish data. These commands are
manual; they are not run automatically by the application start command.

## Testing

The remote MCP evaluation test can be run from PowerShell with:

```powershell
$env:MCP_TEST_BASE_URL = "https://twiggy-genie-kq98.onrender.com"
pytest tests/test_mcp.py -k eval_user_can_complete_an_mcp_order_flow_against_localhost -q -s
```

Recorded result:

```text
1 passed, 4 deselected
```

This test completed an automated order flow against the deployed MCP server:
eval-token creation, MCP initialization, tool discovery, restaurant search,
cart update, order preview, order placement, and order tracking.

## Known limitations

- This repository does not contain the Genie frontend or agent source, so an
  external client configuration cannot be reproduced from this repository.
- An external Codex MCP client connection has not been verified here.
- Order status progression is simulated by the backend order simulator rather
  than connected to a real delivery provider.
