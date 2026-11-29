# Frontend: Mines Registration Helper

React + TypeScript + Vite. Branded with Mines colors and the brand site's web font, Open Sans, for body text and headings.

## Run it
You need **Node.js 18 or newer** (check with `node -v`; install it from https://nodejs.org if needed).

From the repo root:
```bash
cd frontend
npm install        # first time only, or after package.json changes
npm run dev        # prints a link such as http://localhost:5173
```
Open the link it prints. If port 5173 is busy, Vite picks the next free port (5174, ...). Press Ctrl+C to stop.

## Real backend (default)
`npm run dev` also starts the Flask backend (`backend/app.py`) on port 5001 and forwards `/api/*` to it, so the chat answers from the vector store and Minesflow data. Before the first run, do the one-time backend setup in the [main README](../README.md#quick-start): create `venv/`, install `requirements.txt`, and put the OpenAI key in `backend/.env`.

Vite runs Flask with `venv/` at the repo root if it exists, otherwise `python3`. To use a different Python, run `FLASK_PYTHON=/path/to/python npm run dev`.

## Demo mode (no backend)
To try the UI without Flask or an API key, create `frontend/.env.local` containing `VITE_USE_MOCK=true` and restart `npm run dev`. A "Demo data" badge appears, and `src/api/mock.ts` gives fake answers. Words that trigger the different mock responses: `prereq`, `email`, `offered`, `CASA`, `I've taken MATH111`, and `simulate error` (shows the error state).

## Layout
| Path | What it does |
|---|---|
| `src/api/types.ts` | Request/response types (mirror of the API contract) |
| `src/api/client.ts` | `sendChat`, `fetchOptions`, plus the demo-mode toggle |
| `src/api/mock.ts` | Fake responses for demo mode |
| `src/api/fallbackOptions.ts` | Placeholder majors/minors list used until `/api/options` exists |
| `src/context/ProfileContext.tsx` | Student profile, kept in `sessionStorage` (cleared when the tab closes) |
| `src/components/Onboarding.tsx` | 4-step intake: entry term, grad year, major/track, minors, catalog year, completed courses |
| `src/components/Chat.tsx` | Conversation, sends the last 10 turns plus the profile |
| `src/components/MessageBubble.tsx` | Markdown replies, sources with dates, warnings |
| `src/components/ProfileUpdateCard.tsx` | Accept or reject changes the agent proposes for the profile |
| `src/components/EmailDraft.tsx` | Renders ```` ```email ```` blocks with a Copy button |
| `src/styles/theme.css` | Brand tokens (`--mines-*`) and all styles |

## Privacy
- The UI never asks for a name, CWID or grades, and it reminds students not to enter them.
- **Privacy check** (`src/lib/privacy.ts` + `src/components/PrivacyGuard.tsx`): before a message is sent, the app looks for CWIDs (8-digit numbers or "CWID: …"), grades and GPAs ("I got a B+", "my GPA is 3.2", "CSCI101: B", "I failed …"), names ("my name is …", email sign-offs) and email addresses or phone numbers. If it finds any, the message is held and the student can choose **Remove it and send** (replaces the text with `[grade removed]`, for example) or **Edit my message**. For grades and names there is also "send anyway", in case the match is wrong. CWIDs and contact info can never be sent as is. Requirement questions such as "do I need a C- or better?" are not flagged.
- The completed-courses box in onboarding only accepts course codes like `CSCI101`, so grades can't get into the profile.
- The check only runs in the browser, so the backend should still filter what it receives (see `docs/api-contract.md`).
- The profile is kept in `sessionStorage` only. Chat history is kept in memory only and is lost on refresh.
- This is an unofficial tool, so it doesn't use the Mines logo or wordmark.
