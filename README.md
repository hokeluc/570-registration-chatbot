# Mines Registration Chatbot

An **unofficial** degree-planning assistant for Colorado School of Mines undergraduates. Students give their entry term, major, track and catalog year, then ask questions about requirements, prerequisites, flowcharts and advising. Answers come from public Mines documents, official Computer Science flowcharts and Minesflow data, and each answer cites its source and how recently that source has been fetched.

> Not an official Mines tool. Students should always confirm their plans with their CASA advisor.

## Architecture
```
React frontend  ──POST /api/chat──▶  Flask backend (agent loop)
                                        ├── document search tool ──▶ Milvus-lite vector store
                                        └── planning tools ──▶ structured JSON (flowcharts, prereqs, equivalents)
```
See [docs/api-contract.md](docs/api-contract.md) for the request and response format.

## Quick start
Runs the whole app (frontend + Flask backend) with one command. **Requires:** Node.js 18+ and Python 3.11+.

```bash
# one-time setup, from the repo root
python3 -m venv venv
venv/bin/pip install -r requirements.txt        # Windows: venv\Scripts\pip install -r requirements.txt
cp backend/.env.example backend/.env           # then paste the team's OpenAI key into backend/.env
cd frontend && npm install

# every time, from frontend/
npm run dev                                    # open http://localhost:5173
```
`npm run dev` starts Flask on port 5001 automatically (using `venv/`) and stops it when you press Ctrl+C. Never commit `backend/.env`; it's git-ignored.

No key yet? Put `VITE_USE_MOCK=true` in `frontend/.env.local` to run the UI with fake demo answers.

## Repo layout
| Folder | Owner | Status |
|---|---|---|
| `frontend/` | Person 4: React UI and UX | Done, connected to the backend |
| `backend/` | Person 1: Flask agent loop | Working: live-tested with the frontend, tests and eval included |
| `backend/vector_store/` | Person 2: scraping, embeddings, document search | Vector store built |
| `backend/minesflow/`, `backend/options.py` | Person 3: Minesflow data and structured tools | CS data imported and planning tools created |
| `docs/` | Shared: API contract, plans | |

---

## Frontend
React + TypeScript + Vite, using Mines brand colors and the Open Sans font. Full details are in [frontend/README.md](frontend/README.md).

**Requires:** Node.js 18 or newer (`node -v`).

Run it with the [Quick start](#quick-start) above.

- It uses the real backend by default. `VITE_USE_MOCK=true` in `frontend/.env.local` switches to fake demo answers and shows a "Demo data" badge.
- Flow: a 4-step onboarding (entry term, grad year, major/track, minors, catalog year, completed courses) leads into the chat. Chat replies show sources with dates, warnings, Accept/Reject cards for profile updates, and email drafts with a Copy button.

## Backend
Flask app with a fixed tool-calling agent loop: up to `AGENT_MAX_STEPS` (default 5) model calls that may use tools, then one forced final answer. Model: `gpt-6-luna` via OpenAI chat completions with `reasoning_effort="none"` (required for function tools on that endpoint).

```bash
python3 -m venv venv && source venv/bin/activate     # Python 3.11+
pip install -r requirements.txt
cp backend/.env.example backend/.env                 # then add the team key to backend/.env
cd backend
PORT=5001 python app.py                              # serves /api/chat and /api/options
```
You only need this to run Flask on its own. Normally `npm run dev` in `frontend/` starts it for you (see [Quick start](#quick-start)).

| File | What it does |
|---|---|
| `chat.py` | `POST /api/chat`: validates the request, runs the agent, returns the contract's JSON. Never logs message text. |
| `agent.py` | System prompt (with the student profile), the agent loop, and `run_baseline` (same model, no tools or retrieval) for evaluation. |
| `tools.py` | `search_documents` (Milvus `store.db`), the course and planning tools (see [Minesflow tools](#minesflow-tools)), `propose_profile_update`, `add_warning`. Citations come from tool results, deduplicated by URL. |
| `schemas.py` | Pydantic models for the request, response, `ProfileUpdate` and `AgentStep`. |
| `guardrails.py` | Input: blocks prompt-injection attempts without calling the model; redacts CWIDs, emails, phone numbers and grades. Output: redacts IDs, non-Mines emails and keys; warns if a reply claims it sent or registered something. |
| `usage_log.py` | Logs tokens, latency and cost for every model and embedding call to `backend/logs/usage.jsonl`. Run `python usage_log.py` for a summary. |

**Tests:** `cd backend && python -m pytest -q`. These use a fake model and need no key.

**Evaluation:** `python eval/run_eval.py` runs `eval/cases.jsonl` against the agent and the baseline and writes `eval/results.csv` (git-ignored). The metric is keyword recall, with spaces ignored. Try `--limit 3` first. To add a test case, add one line to `cases.jsonl`.

| Run (Nov 30, 23 cases, average of 3 runs) | Mean keyword recall | Hallucination rate |
|---|---|---|
| Agent (tools + retrieval + guardrails) | 0.89 | 0.01 |
| Baseline (same model, no tools) | 0.12 | 0.21 |

Hallucination: each test case was manually checked for hallucinations. This is the average number of hallucinations over number of replies.
  about $0.0003 per question (gpt-6-luna at $0.10 / $0.50 per 1M input/output tokens).

> **Note:** running the backend makes Milvus rewrite files in `backend/vector_store/store.db/`. Don't commit those changes. Stage files by name instead of using `git add .`.

## Vector store / document search
_Person 2: add setup and run steps here (scraper, `creating_embeddings.ipynb`, `store.db`)._

## Minesflow tools
Structured tools for prerequisites, flowcharts, degree progress and semester planning. The model chooses a tool; the course rules and credit totals are computed in code. No extra setup is needed beyond the [Quick start](#quick-start).

Tools available:
- `get_course` - Returns course name and data
- `check_prerequisites` - Checks prerequisites for course(s) against completed courses
- `get_flowchart` - Fetches flowchart data for specified semester(s) and flowchart years
- `get_remaining_courses` - Calculates remaining credits and requirements
- `plan_semesters` - Assists with planning multiple remaining semesters, considering pre-reqs and completed courses

| File (in `backend/minesflow/`) | What it does |
|---|---|
| `planner.py` | Track selection, prerequisite checks, equivalent courses, course code typo correction |
| `progress.py` | Builds a flowchart's requirements and fills them with completed courses |
| `semesters.py` | Plans future semesters as a table with credit totals |
| `export_minesflow.py` | Downloads Minesflow flowcharts and course data |
| `export_equivalences.py` | Downloads "Equivalent with" notes from the catalog |

### Data sources
| Data | Used for | Retrieved |
|---|---|---|
| Official CS flowcharts (`official_cs.json`, PDFs in `docs/flowcharts/`) | Computer Science plans for catalog years 2023-24 to 2026-27 | Nov 29, 2026 (date uploaded) |
| Minesflow (`minesflow_export/`) | Course data and prerequisites; plans for other majors and years | Nov 25, 2026 (date added to the repo) |
| Mines catalog (`catalog_equivalences.json`) | Equivalent and honors courses | Nov 29, 2026 |

### Running the tests
No API key is needed. From the repo root, after the [Quick start](#quick-start) setup:
```bash
cd backend
../venv/bin/python -m pytest -q tests/test_planner.py tests/test_progress.py tests/test_semesters.py tests/test_equivalences.py tests/test_options.py
# Windows: use ..\venv\Scripts\python.exe in place of ../venv/bin/python
```

| Test file (in `backend/tests/`) | What it checks |
|---|---|
| `test_planner.py` | Track selection, prerequisite checks, course code typo correction |
| `test_progress.py` | Official flowcharts, degree progress, credit totals, elective rules |
| `test_semesters.py` | Multi-semester planning, prerequisite order, credit limits |
| `test_equivalences.py` | Honors and catalog-equivalent substitutions |
| `test_options.py` | `/api/options` majors, tracks and catalog years |

To run one file, list only that file. To run the whole backend suite, use `-m pytest -q` with no file names.

### Limits
- Minesflow is a single snapshot, so plans based on it may not match the student's catalog year for non-CS majors.
- Plans, eligibility, minimum grades and requirements such as class standing should be confirmed with a CASA advisor.
- Course offerings each semester cannot be guaranteed.
- Tests check the tools, not the model's answers.

---

## Privacy
- The app never asks for a name, CWID or grades.
- The student profile lasts only for the browser session.
- No conversation history is stored.
- API keys go in `.env`, which is git-ignored. Never commit them.
