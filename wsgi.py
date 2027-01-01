"""Production WSGI entrypoint for Gunicorn (Linux/Render/Docker) and Waitress (Windows)."""

from __future__ import annotations

import os
from app import create_app

app = create_app()

if __name__ == "__main__":
    from waitress import serve

    host = os.getenv("FLASK_HOST", "0.0.0.0")
    port = int(os.getenv("PORT", os.getenv("FLASK_PORT", "5000")))
    print(f"\n  Dehradun DEOC — ResQFlow (Waitress WSGI) running at http://{host}:{port}\n")
    serve(app, host=host, port=port, threads=8)
