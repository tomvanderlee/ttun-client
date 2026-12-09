import asyncio
import hashlib
import secrets
import webbrowser
from asyncio import Future
from asyncio import get_running_loop
from base64 import urlsafe_b64encode
from enum import Enum
from typing import Optional
from typing import Tuple
from urllib.parse import urlencode

from aiohttp import ClientError
from aiohttp import ClientSession
from aiohttp import ClientTimeout
from aiohttp import web

from ttun import token_storage


class RefreshResult(Enum):
    refreshed = "refreshed"
    login_required = "login_required"
    unavailable = "unavailable"


class AuthenticationError(Exception):
    """A login or token problem; the message is meant to be shown to the user."""


class Authenticator:
    def __init__(self, http_origin: str):
        self.http_origin = http_origin

        token = token_storage.load_token(http_origin)
        self.token_type, self.token, self.refresh_token = (
            token if token else (None, None, None)
        )

    def authorization_header(self) -> Optional[Tuple[str, str]]:
        if not self.token:
            return None
        return "Authorization", f"{self.token_type} {self.token}"

    async def recover(self) -> None:
        """Get a usable token after the server rejected the current one."""
        result = RefreshResult.login_required
        if self.refresh_token:
            result = await self.refresh()

        if result is RefreshResult.unavailable:
            raise AuthenticationError(
                "The server could not verify your access right now. "
                "Try again later."
            )

        if result is RefreshResult.login_required:
            await self.authenticate()

    def store(self, token_type: str, access_token: str, refresh_token: Optional[str]):
        self.token_type = token_type
        self.token = access_token
        self.refresh_token = refresh_token
        token_storage.save_token(
            self.http_origin, token_type, access_token, refresh_token
        )

    def forget(self) -> None:
        self.token_type = self.token = self.refresh_token = None
        token_storage.delete_token(self.http_origin)

    async def fetch_oauth_config(self) -> dict:
        try:
            async with ClientSession(timeout=ClientTimeout(total=15)) as session:
                async with session.get(
                    f"{self.http_origin}/auth/oauth/config/"
                ) as response:
                    if response.status == 404:
                        raise AuthenticationError(
                            "The server rejected the connection and does not "
                            "offer login."
                        )
                    if response.status != 200:
                        raise AuthenticationError(
                            f"Login failed: server returned HTTP {response.status}."
                        )
                    config = await response.json()
            config["client_id"]  # Raises KeyError when missing
        except (ClientError, asyncio.TimeoutError):
            raise AuthenticationError("Could not reach the server to log in.")
        except (ValueError, KeyError, TypeError):
            raise AuthenticationError("Login failed: unexpected response from server.")
        return config

    async def authenticate(self) -> None:
        config = await self.fetch_oauth_config()

        code_verifier = secrets.token_urlsafe(64)
        code_challenge = (
            urlsafe_b64encode(hashlib.sha256(code_verifier.encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        state = secrets.token_urlsafe(32)

        runner, port, code_future = await self.start_callback_server(state)

        try:
            # redirect_uri must match a redirect_uri registered on the server
            # for this client_id; the server registers http://127.0.0.1:*/callback
            # in its OAuth models data migration
            redirect_uri = f"http://127.0.0.1:{port}/callback"
            authorize_url = f"{self.http_origin}/auth/oauth/authorize/?" + urlencode(
                {
                    "client_id": config["client_id"],
                    "redirect_uri": redirect_uri,
                    "response_type": "code",
                    "state": state,
                    "code_challenge": code_challenge,
                    "code_challenge_method": "S256",
                }
            )

            print(f"Opening browser for authentication:\n{authorize_url}")
            try:
                opened = webbrowser.open(authorize_url)
            except Exception:
                opened = False
            if not opened:
                print("Could not open a browser, open the URL above to log in.")

            try:
                code = await asyncio.wait_for(code_future, timeout=300)
            except asyncio.TimeoutError:
                raise AuthenticationError("Authentication timed out. Please try again.")
            except RuntimeError as e:
                raise AuthenticationError(f"Authentication failed: {e}")
        finally:
            await runner.cleanup()

        await self.exchange_code(code, redirect_uri, config["client_id"], code_verifier)

    async def start_callback_server(
        self, expected_state: str
    ) -> Tuple[web.AppRunner, int, "Future[str]"]:
        code_future: Future[str] = get_running_loop().create_future()

        async def callback(request: web.Request) -> web.Response:
            if not code_future.done():
                self.resolve_callback(request, expected_state, code_future)
            return web.Response(
                text=(
                    "<p>Authentication complete. You may close this window.</p>"
                ),
                content_type="text/html",
            )

        app = web.Application()
        app.add_routes([web.get("/callback", callback)])

        runner = web.AppRunner(app)
        await runner.setup()
        try:
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port = runner.addresses[0][1]
        except OSError as e:
            await runner.cleanup()
            raise AuthenticationError(
                f"Could not start the local login callback server: {e}"
            )

        return runner, port, code_future

    @staticmethod
    def resolve_callback(
        request: web.Request, expected_state: str, code_future: "Future[str]"
    ) -> None:
        if request.query.get("state") != expected_state:
            code_future.set_exception(RuntimeError("OAuth state mismatch"))
        elif "error" in request.query:
            code_future.set_exception(
                RuntimeError(f"Authorization denied: {request.query['error']}")
            )
        elif "code" in request.query:
            code_future.set_result(request.query["code"])
        else:
            code_future.set_exception(RuntimeError("Callback missing code and error"))

    async def exchange_code(
        self, code: str, redirect_uri: str, client_id: str, code_verifier: str
    ) -> None:
        try:
            async with ClientSession(timeout=ClientTimeout(total=15)) as session:
                async with session.post(
                    f"{self.http_origin}/auth/oauth/token/",
                    data={
                        "grant_type": "authorization_code",
                        "code": code,
                        "redirect_uri": redirect_uri,
                        "client_id": client_id,
                        "code_verifier": code_verifier,
                    },
                ) as response:
                    if response.status != 200:
                        raise AuthenticationError(
                            "Login failed: token exchange returned "
                            f"HTTP {response.status}."
                        )
                    token = await response.json()
            token_type = token["token_type"]
            access_token = token["access_token"]
        except (ClientError, asyncio.TimeoutError):
            raise AuthenticationError("Could not reach the server to log in.")
        except (ValueError, KeyError, TypeError):
            raise AuthenticationError("Login failed: unexpected response from server.")

        self.store(token_type, access_token, token.get("refresh_token"))

    async def refresh(self) -> RefreshResult:
        """Silently exchange the stored refresh token for new tokens.

        Refresh tokens are rotated: the new access and refresh token are both
        stored on success.
        """
        try:
            async with ClientSession(timeout=ClientTimeout(total=15)) as session:
                async with session.get(
                    f"{self.http_origin}/auth/oauth/config/"
                ) as response:
                    if response.status != 200:
                        return RefreshResult.unavailable if (
                            response.status == 503
                        ) else RefreshResult.login_required
                    config = await response.json()

                async with session.post(
                    f"{self.http_origin}/auth/oauth/token/",
                    data={
                        "grant_type": "refresh_token",
                        "refresh_token": self.refresh_token,
                        "client_id": config["client_id"],
                    },
                ) as response:
                    if response.status == 503:
                        return RefreshResult.unavailable
                    if response.status != 200:
                        # 400 invalid_grant and anything unexpected
                        return RefreshResult.login_required
                    token = await response.json()
        except (ClientError, asyncio.TimeoutError):
            return RefreshResult.unavailable
        except (ValueError, KeyError):
            return RefreshResult.login_required

        try:
            token_type = token["token_type"]
            access_token = token["access_token"]
        except (KeyError, TypeError):
            return RefreshResult.login_required

        self.store(token_type, access_token, token.get("refresh_token"))
        return RefreshResult.refreshed
