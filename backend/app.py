import os
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask

# .env can live in the repo root or in backend/
load_dotenv(Path(__file__).resolve().parent / ".env")
load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from chat import bp as chat_bp  # noqa: E402  (after load_dotenv so env vars are set)
from options import bp as options_bp  # noqa: E402


def create_app():
    app = Flask(__name__)
    app.register_blueprint(options_bp)
    app.register_blueprint(chat_bp)
    return app


if __name__ == "__main__":
    create_app().run(port=int(os.environ.get("PORT", 5001)), debug=True)
