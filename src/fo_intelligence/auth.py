"""Official browser login with a one-use, loopback-only callback.

Credentials and session tokens remain in memory. Do not log callback URLs.
"""

import secrets
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

REDIRECT_URL = "http://127.0.0.1:8765/kite/callback"


def parse_callback(path: str, expected_state: str) -> str:
    parsed = urlsplit(path)
    if parsed.path != "/kite/callback" or len(path) > 4096:
        raise ValueError("Unexpected callback path.")
    values = parse_qs(parsed.query, keep_blank_values=True)
    for field in ("state", "status", "request_token"):
        if len(values.get(field, [])) != 1:
            raise ValueError("Incomplete or ambiguous login callback.")
    if not secrets.compare_digest(values["state"][0].encode("utf-8"), expected_state.encode("utf-8")):
        raise ValueError("Login state did not match.")
    if values["status"][0] != "success" or not values["request_token"][0]:
        raise ValueError("Login was not successful.")
    return values["request_token"][0]


class _LocalServer(HTTPServer):
    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(3)
        return connection, address


def browser_login(client, api_secret: str, timeout_seconds: int = 300) -> str:
    state = secrets.token_urlsafe(32)
    received: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # Base handler would log the secret-bearing callback URL.

        def do_GET(self):
            try:
                if self.headers.get("Host") != "127.0.0.1:8765":
                    raise ValueError("Unexpected host.")
                token = parse_callback(self.path, state)
            except ValueError:
                code, body = 400, b"Login callback not accepted. Return to your terminal."
            else:
                received.append(token)
                code, body = 200, b"Login callback received. Return to your terminal for the connection result. You may close this tab."
            self.send_response(code)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with _LocalServer(("127.0.0.1", 8765), Handler) as server:
        server.timeout = 0.5
        url = client.login_url() + "&" + urlencode({"redirect_params": urlencode({"state": state})})
        print(f"Registered redirect URL must be: {REDIRECT_URL}")
        print("Opening Zerodha login. Complete login there; credentials are not entered into this app.")
        if not webbrowser.open(url):
            raise RuntimeError("Could not open the default browser. Configure a default browser and retry.")
        deadline = time.monotonic() + timeout_seconds
        while not received and time.monotonic() < deadline:
            server.handle_request()
    if not received:
        raise TimeoutError("Login timed out. Check the registered redirect URL and retry.")
    result = client.generate_session(received[0], api_secret=api_secret)
    token = result.get("access_token")
    if not token:
        raise RuntimeError("Kite did not return a session token.")
    client.set_access_token(token)
    return token
