# Antara web app

The helpdesk, built with React, [assistant-ui](https://www.assistant-ui.com/) and the shadcn/ui components it is built on.

- `npm run build` writes the app to `../api/static/app`, which the API serves at `/` (the Dockerfile builds it too).
- `npm run dev` serves it on http://localhost:5173 with live reload, proxying the API (default http://localhost:8010, or `ANTARA_API`).

The chat uses assistant-ui's external-store runtime over Antara's API: each question starts a Temporal agent run that the message follows by polling. The theme tokens are in `src/index.css`; the demo people and suggested questions are in `../api/static/suggestions.json`.
