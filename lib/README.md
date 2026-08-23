# AI Mind-Map Agent (web)

Live, Vercel-deployable version of the AI Mind-Map Agent (XAI02, Problem Statement 2).
Same 3-agent design (Intake, Architect, Research & Critique) as the CLI version in the
`mindmap-agent` project, rebuilt as a stateless FastAPI backend + a single-page vanilla
JS frontend (Markmap rendering, click-to-edit/delete), so it runs as Vercel Functions
with no server to manage.

## Deploy

1. Import this repo into Vercel (New Project -> Import Git Repository). Vercel
   auto-detects the Python app from `vercel.json` and `requirements.txt`.
2. In Project Settings -> Environment Variables, add `OPENROUTER_API_KEY` with your
   OpenRouter key. Never commit the key to this repo.
3. Deploy. Vercel gives you a live `*.vercel.app` URL.

## Why stateless

Vercel's Python functions don't keep a filesystem between invocations, so unlike the
CLI version (which persists every mind map version locally via `storage/store.py`),
this app holds the current outline and conversation in the browser and sends the
relevant piece with each API call. Full server-side persistence (Vercel KV / Postgres)
is a natural next step, not Week 1 scope. See the project's `architecture-plan.md`
for the full design rationale.

## Local dev

```bash
pip install -r requirements.txt
export OPENROUTER_API_KEY=sk-or-...
uvicorn app:app --reload
```
