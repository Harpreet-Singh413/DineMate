# Restaurant AI Agent

A command-line food ordering agent built with LangGraph, Groq and SQLite. The LLM only reads the customer's message. Plain code checks stock, counts retries and writes the replies.

## Features
- Orders with several dishes, showing which are available, short, sold out or not on the menu
- Confirmation before stock is reserved
- All-or-nothing stock reservation in one transaction
- Polite goodbye after 3 failed order attempts
- Up to 2 re-cooks, then escalation to human staff
- Fixed refusal for off-topic questions

## Flow
```mermaid
flowchart TD
    customer --> understand
    understand -->|off-topic or menu| customer
    understand -->|cancel| goodbye
    understand -->|order| check_stock
    check_stock -->|available| confirm
    check_stock -->|problem| explain
    explain -->|try again| customer
    explain -->|3rd fail| goodbye
    confirm -->|yes| reserve
    confirm -->|no| customer
    reserve -->|ok| cook
    reserve -->|stock gone| explain
    cook --> notify --> serve
    serve -->|success| done([END])
    serve -->|failed| retry_check
    retry_check -->|retry| cook
    retry_check -->|limit or no stock| human_staff
    human_staff --> done
    goodbye --> done
```

## Setup
Requires Python 3.10 or newer.

```bash
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install langgraph langchain-groq python-dotenv
```

Create a `.env` file:

```
GROQ_API_KEY=your_key_here
GROQ_MODEL=openai/gpt-oss-20b   # optional
```

## Run

### Option 1: FastAPI Backend + React Frontend (Recommended)

1. Start the FastAPI backend (`backend/`):
```bash
cd backend
uv run uvicorn dinemate.api:app --reload --port 8000
```
2. In a second terminal, start the React frontend (`frontend/`, Vite proxies `/api` to port `8000`):
```bash
cd frontend
npm install
npm run dev
```
Open `http://localhost:5173`.

*(Optional production single-server mode: run `npm run build` inside `frontend/`, then start only `cd backend && uv run uvicorn dinemate.api:app --port 8000` and open `http://localhost:8000`.)*

### Option 2: Original CLI Mode
```bash
cd backend
uv run python restaurant_agent.py
```

The first run creates `restaurant.db` with sample stock: dosa (10), idli (5) and biryani (2). Delete the file to reset stock (or click **Reset Stock** in the UI).

## Example inputs
- `2 dosa and 1 idli`, then `yes`
- `5 biryani` (not enough stock)
- `show me the menu`
- `write code for two sum` (refused)

## Limitations
- `cook` is a placeholder and `serve` succeeds randomly (70%).
- Order state is held in memory and is lost on restart.
- Reserved stock is not released if an order goes to staff.
- There are no prices or billing.

## Do not commit
Add these to `.gitignore`: `.env`, `.venv/`, `restaurant.db`

## Deploy (`backend/` on Render + `frontend/` on Vercel)

1. **Backend on Render (Docker):**
   - Create a Web Service with **Root Directory** = `backend` and **Language** = `Docker` (uses `backend/Dockerfile`, or deploy via root `render.yaml`).
   - **Health Check Path:** `/api/health`
   - **Environment Variables:**
     - `GROQ_API_KEY`: your Groq API key
     - `GROQ_MODEL`: `openai/gpt-oss-20b` (optional)
     - `CORS_ORIGINS`: your Vercel frontend URL (e.g. `https://dinemate.vercel.app`, or `*`)
2. **Frontend on Vercel:**
   - Import the repo with **Root Directory** = `frontend` (Vite preset).
   - **Environment Variable:** `VITE_API_BASE_URL` = your Render backend URL (e.g. `https://dinemate-backend.onrender.com`, no trailing slash).
