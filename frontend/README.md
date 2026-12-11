# Frontend

Next.js (App Router) + TypeScript + Tailwind. Polish UI for the tax advisor API.

```bash
cp .env.example .env.local   # NEXT_PUBLIC_API_URL, default http://localhost:8000
npm install
npm run dev                  # http://localhost:3000 (the API allows this origin via CORS)
npm test                     # vitest: SSE parser, citation linking, formatting
npm run build
```

- `/`: chat with streaming answers, clickable `[n]` citations (exact provision text + ISAP link), live
  calculator calls, guardrail warnings and 👍/👎 feedback sent to Langfuse.
- `/kalkulatory`: the assistant's calculators. The JDG comparison has a chart, and the other forms are
  generated from the API's JSON schemas (`GET /api/calculate`).
