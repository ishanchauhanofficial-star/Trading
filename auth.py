"""
Upstox OAuth2 Authentication Module.

Flow:
  1. Generate the authorization URL and direct the user to it.
  2. Upstox redirects to REDIRECT_URI with ?code=<auth_code>.
  3. Exchange the auth code for an access token.
  4. Persist the token to .env for subsequent runs.

Usage:
    python auth.py          # Starts local Flask server for the OAuth callback
"""

import os
import sys
import json
import webbrowser
from urllib.parse import urlencode, urlparse, parse_qs

import requests
from flask import Flask, request as flask_request
from loguru import logger

from config import config

# ─── Token file (persists the access token between runs) ──────────────────────
TOKEN_FILE = ".upstox_token.json"


def get_authorization_url() -> str:
    """Build the Upstox authorization URL."""
    params = {
        "client_id": config.upstox.api_key,
        "redirect_uri": config.upstox.redirect_uri,
        "response_type": "code",
    }
    return f"{config.upstox.auth_url}?{urlencode(params)}"


def exchange_code_for_token(auth_code: str) -> dict:
    """Exchange an authorization code for an access token."""
    payload = {
        "code": auth_code,
        "client_id": config.upstox.api_key,
        "client_secret": config.upstox.api_secret,
        "redirect_uri": config.upstox.redirect_uri,
        "grant_type": "authorization_code",
    }
    headers = {
        "accept": "application/json",
        "Content-Type": "application/x-www-form-urlencoded",
    }
    response = requests.post(config.upstox.token_url, data=payload, headers=headers, timeout=30)
    response.raise_for_status()
    return response.json()


def save_token(token_data: dict) -> None:
    """Persist token data to a JSON file and update the in-memory config."""
    with open(TOKEN_FILE, "w") as f:
        json.dump(token_data, f, indent=2)

    # Update .env file
    _update_env_key("UPSTOX_ACCESS_TOKEN", token_data.get("access_token", ""))
    config.upstox.access_token = token_data.get("access_token", "")
    logger.info("Access token saved successfully.")


def load_token() -> str | None:
    """Load a previously saved access token."""
    if os.path.exists(TOKEN_FILE):
        with open(TOKEN_FILE) as f:
            data = json.load(f)
        token = data.get("access_token")
        if token:
            config.upstox.access_token = token
            return token
    # Fallback to env variable
    token = os.getenv("UPSTOX_ACCESS_TOKEN", "")
    if token:
        config.upstox.access_token = token
        return token
    return None


def validate_token(token: str) -> bool:
    """Check whether the token is still valid by calling the profile endpoint."""
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    try:
        resp = requests.get(
            f"{config.upstox.base_url}/user/profile", headers=headers, timeout=10
        )
        return resp.status_code == 200
    except requests.RequestException:
        return False


def _update_env_key(key: str, value: str) -> None:
    """Update (or append) a key=value pair in the .env file."""
    env_path = ".env"
    lines = []
    found = False
    if os.path.exists(env_path):
        with open(env_path) as f:
            lines = f.readlines()
    for i, line in enumerate(lines):
        if line.startswith(f"{key}="):
            lines[i] = f"{key}={value}\n"
            found = True
            break
    if not found:
        lines.append(f"{key}={value}\n")
    with open(env_path, "w") as f:
        f.writelines(lines)


# ─── Local Flask server for OAuth callback ────────────────────────────────────

def start_auth_server() -> str:
    """
    Start a temporary Flask server to capture the OAuth callback.
    Returns the access token on success.
    """
    app = Flask(__name__)
    received_token = {}

    @app.route("/callback")
    def callback():
        code = flask_request.args.get("code")
        if not code:
            return "Error: no authorization code received.", 400
        try:
            token_data = exchange_code_for_token(code)
            save_token(token_data)
            received_token["token"] = token_data.get("access_token")
            return (
                "<h2>Authentication successful!</h2>"
                "<p>You can close this window and return to the terminal.</p>"
            )
        except Exception as exc:
            logger.error(f"Token exchange failed: {exc}")
            return f"Error: {exc}", 500

    # Parse host/port from redirect_uri
    parsed = urlparse(config.upstox.redirect_uri)
    host = parsed.hostname or "localhost"
    port = parsed.port or 5000

    auth_url = get_authorization_url()
    logger.info(f"Opening browser for Upstox login: {auth_url}")
    webbrowser.open(auth_url)

    # Run Flask until we get a token (stop after first request)
    import threading

    def _shutdown():
        import time; time.sleep(2)
        os.kill(os.getpid(), 9)  # Force quit after token received

    from werkzeug.serving import make_server

    server = make_server(host, port, app)
    server_thread = threading.Thread(target=server.serve_forever)
    server_thread.daemon = True
    server_thread.start()

    logger.info(f"Waiting for OAuth callback on {config.upstox.redirect_uri} ...")
    while "token" not in received_token:
        import time; time.sleep(0.5)

    server.shutdown()
    return received_token["token"]


def authenticate() -> str:
    """
    High-level authentication entry point.
    1. Try loading an existing valid token.
    2. If none / invalid, run the OAuth flow.
    Returns the access token.
    """
    token = load_token()
    if token and validate_token(token):
        logger.info("Using existing valid access token.")
        return token

    logger.info("No valid token found. Starting OAuth flow...")
    if not config.upstox.api_key or not config.upstox.api_secret:
        raise ValueError(
            "UPSTOX_API_KEY and UPSTOX_API_SECRET must be set in .env before authenticating."
        )
    return start_auth_server()


if __name__ == "__main__":
    token = authenticate()
    print(f"\nAccess Token: {token[:20]}...")
