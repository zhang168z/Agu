# Agu frontend

Local React/Vite market dashboard.

1. Install the Python package and start the API from the repository root:

   `python -m pip install -e ".[dev]"`

   `uvicorn agu.main:app --host 127.0.0.1 --port 8000`

2. In this directory, install and start the frontend:

   `npm install`

   `npm run dev`

The Vite development server proxies API requests to `http://127.0.0.1:8000`.
The dashboard never fabricates missing market values; each unavailable panel reports
its own API error. The current build is a development UI and is not yet bundled into
FastAPI static serving.
