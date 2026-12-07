"""Entry point for the bundled local API and Streamlit UI."""
import argparse
import os
import sys
from pathlib import Path


def _configure_environment() -> Path:
    bundle_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
    data_dir = Path(os.environ["APP_DATA_DIR"]).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)

    from sqlalchemy.engine import URL

    os.environ["DESKTOP_MODE"] = "true"
    os.environ["DATA_DIR"] = str(data_dir)
    os.environ["REQUIRE_EXTERNAL_KEYS"] = "false"
    os.environ["DATABASE_URL"] = URL.create("sqlite", database=str(data_dir / "verge.db")).render_as_string(
        hide_password=False
    )
    os.environ["DEFAULT_CREDENTIAL_STORE"] = "database"
    os.environ["API_BASE_URL"] = "http://127.0.0.1:8000"
    os.environ["PUBLIC_URL"] = "http://127.0.0.1:8501"
    os.environ["PUBLIC_API_URL"] = "http://127.0.0.1:8000"
    os.environ["FRONTEND_URL"] = "http://127.0.0.1:8501"
    os.environ["PLUGIN_CATALOG"] = str(bundle_dir / "plugins" / "catalog.yaml")
    os.environ["CENTROMIX_APM_DIR"] = str(bundle_dir / ".apm")
    os.environ["STREAMLIT_BROWSER_GATHER_USAGE_STATS"] = "false"
    os.environ["STREAMLIT_SERVER_HEADLESS"] = "true"
    os.environ["STREAMLIT_GLOBAL_DEVELOPMENT_MODE"] = "false"
    os.environ["ALLOW_STDIO_FROM_UI"] = "false"
    os.environ.pop("APP_SECRET_KEY", None)
    os.environ.pop("JWT_SECRET", None)

    backend_dir = bundle_dir / "backend"
    frontend_dir = bundle_dir / "frontend"
    sys.path.insert(0, str(backend_dir))
    os.chdir(frontend_dir)
    return frontend_dir


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--service", choices=("api", "ui"), required=True)
    parser.add_argument("--port", type=int, default=8000, help="Local API port")
    args = parser.parse_args()
    frontend_dir = _configure_environment()

    if args.service == "api":
        import uvicorn
        from app.main import app

        uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
        return

    from streamlit.web.cli import main as streamlit_main

    sys.argv = [
        "streamlit", "run", str(frontend_dir / "app.py"),
        "--server.address=127.0.0.1", "--server.port=8501",
        "--server.headless=true", "--server.fileWatcherType=none",
        "--browser.gatherUsageStats=false",
    ]
    streamlit_main()


if __name__ == "__main__":
    main()
