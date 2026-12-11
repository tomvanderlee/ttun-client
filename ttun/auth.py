import asyncio
import hashlib
import json
import os
import secrets
import time
import webbrowser
from asyncio import Future
from asyncio import get_running_loop
from base64 import urlsafe_b64decode
from base64 import urlsafe_b64encode
from enum import Enum
from typing import Any
from typing import Optional
from typing import Tuple
from urllib.parse import urlencode
from urllib.parse import urlparse

from aiohttp import BasicAuth
from aiohttp import ClientError
from aiohttp import ClientResponse
from aiohttp import ClientResponseError
from aiohttp import ClientSession
from aiohttp import ClientTimeout
from aiohttp import web

from ttun import token_storage

# Refresh slightly early so the token does not expire during the handshake
EXPIRY_SKEW = 60
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
BASE_SCOPES = ["openid", "offline_access"]
TOKEN_KEYS = {"access_token", "id_token"}


class RefreshResult(Enum):
    refreshed = "refreshed"
    login_required = "login_required"
    unavailable = "unavailable"


class AuthenticationError(Exception):
    """A login or token problem; the message is meant to be shown to the user."""


class ProviderUnavailable(AuthenticationError):
    """The identity provider could not be reached or failed; retrying may help."""


class AuthenticationDisabled(Exception):
    """The server has no authentication configured."""


class FetchError(ClientResponseError):
    """A non-2xx answer; `body` is its JSON object, if it had one."""

    def __init__(self, response: ClientResponse, body: Any):
        super().__init__(
            response.request_info,
            response.history,
            status=response.status,
            message=response.reason or "",
            headers=response.headers,
        )
        self.body: dict = body if isinstance(body, dict) else {}


def token_expiry(token: str) -> Optional[float]:
    """The exp claim of a JWT, or None for an opaque token."""
    parts = token.split(".")
    if len(parts) != 3:
        return None

    try:
        payload = parts[1] + "=" * (-len(parts[1]) % 4)
        return float(json.loads(urlsafe_b64decode(payload))["exp"])
    except (ValueError, KeyError, TypeError):
        return None


def is_expiring(token: str) -> bool:
    expiry = token_expiry(token)
    return expiry is not None and expiry - time.time() < EXPIRY_SKEW


class Authenticator:
    def __init__(self, http_origin: str):
        self.http_origin = http_origin

        self.enabled = True
        self.issuer: Optional[str] = None
        self.client_id: Optional[str] = None
        self.scopes = list(BASE_SCOPES)
        self.token_key = "access_token"
        self.authorization_endpoint: Optional[str] = None
        self.token_endpoint: Optional[str] = None
        self.token_auth_methods: list = []

        # A machine client has its own provider client and needs no user
        self.machine_id = os.environ.get("TTUN_CLIENT_ID") or None
        self.machine_secret = os.environ.get("TTUN_CLIENT_SECRET") or None

        # A machine client keeps its token in memory only
        token = None if self.machine else token_storage.load_token(http_origin)
        self.token, self.refresh_token = token if token else (None, None)

    @property
    def machine(self) -> bool:
        return bool(self.machine_id or self.machine_secret)

    def authorization_header(self) -> Optional[Tuple[str, str]]:
        if not self.enabled or not self.token:
            return None
        return "Authorization", f"Bearer {self.token}"

    async def prepare(self) -> None:
        if self.machine and not (self.machine_id and self.machine_secret):
            raise AuthenticationError(
                "Set both TTUN_CLIENT_ID and TTUN_CLIENT_SECRET, or neither."
            )

        try:
            await self.load_config()
            await self.load_discovery()
        except AuthenticationDisabled:
            self.enabled = False
        else:
            if self.machine or (
                self.token and self.refresh_token and is_expiring(self.token)
            ):
                await self.recover()

    @staticmethod
    async def fetch(
        method: str,
        url: str,
        data: Optional[dict] = None,
        auth: Optional[BasicAuth] = None,
    ) -> dict:
        """Send a request (with optional form data) and return the JSON object.

        Raises FetchError for a non-2xx answer.
        """
        async with ClientSession(timeout=ClientTimeout(total=15)) as session:
            async with session.request(method, url, data=data, auth=auth) as response:
                try:
                    body = await response.json(content_type=None)
                except ValueError:
                    body = None

                if not response.ok:
                    raise FetchError(response, body)

        if not isinstance(body, dict):
            raise ValueError("expected a JSON object")
        return body

    async def fetch_ttun_configuration(self) -> dict:
        """Raises AuthenticationDisabled when the server has no auth configured."""
        try:
            return await self.fetch(
                "GET", f"{self.http_origin}/.well-known/ttun-configuration"
            )
        except ClientResponseError as e:
            # Auth is off, or this is a server older than ttun 3. In the second
            # case the version check closes the tunnel with an explanation
            if e.status == 404:
                raise AuthenticationDisabled() from e
            raise AuthenticationError(
                f"Could not get the login configuration: HTTP {e.status}."
            ) from e
        except (ClientError, asyncio.TimeoutError) as e:
            raise AuthenticationError("Could not reach the server to log in.") from e
        except ValueError as e:
            raise AuthenticationError("The server sent an invalid login config.") from e

    async def load_config(self) -> None:
        config = await self.fetch_ttun_configuration()

        if config.get("enabled") is False:
            raise AuthenticationDisabled()

        self.issuer = config.get("issuer")
        self.client_id = config.get("client_id")
        if not self.issuer or not self.client_id:
            raise AuthenticationError("The server sent an incomplete login config.")

        self.scopes = [*BASE_SCOPES, *config.get("scopes", [])]
        self.token_key = config.get("token_type", "access_token")
        if self.token_key not in TOKEN_KEYS:
            raise AuthenticationError(
                f"The server asked for an unsupported token type: {self.token_key}."
            )

        parsed = urlparse(self.issuer)
        if parsed.scheme != "https" and parsed.hostname not in LOOPBACK_HOSTS:
            raise AuthenticationError(f"Refusing a non-HTTPS issuer: {self.issuer}")

    async def fetch_openid_configuration(self) -> dict:
        try:
            configuration = await self.fetch("GET", f"{self.issuer.rstrip('/')}/.well-known/openid-configuration")
        except (ClientError, asyncio.TimeoutError, ValueError) as e:
            raise AuthenticationError(
                f"Could not get the OIDC configuration of {self.issuer}: {e}"
            ) from e

        if "authorization_endpoint" not in configuration or (
            "token_endpoint" not in configuration
        ):
            raise AuthenticationError(
                f"The OIDC configuration of {self.issuer} is incomplete."
            )

        return configuration

    async def load_discovery(self) -> None:
        configuration = await self.fetch_openid_configuration()

        self.authorization_endpoint = configuration["authorization_endpoint"]
        self.token_endpoint = configuration["token_endpoint"]
        self.token_auth_methods = configuration.get(
            "token_endpoint_auth_methods_supported", []
        )

    async def recover(self) -> None:
        """Get a usable token after the server rejected the current one."""
        result = await self.renew()

        if result is RefreshResult.unavailable:
            raise ProviderUnavailable(
                "Could not renew your login: the identity provider is not "
                "available right now. Try again later."
            )

        if result is RefreshResult.login_required:
            await self.authenticate()

    async def renew(self) -> RefreshResult:
        if self.machine:
            # There is no refresh token: ask for a new token, and let the
            # provider's refusal reach the user instead of opening a browser
            token = await self.fetch_token(client_credentials=True)
            self.store(token[self.token_key], None)
            return RefreshResult.refreshed

        with token_storage.lock():
            stored = token_storage.load_token(self.http_origin)
            if (
                stored
                and stored.access_token != self.token
                and not is_expiring(stored.access_token)
            ):
                # Another ttun process already refreshed
                self.token, self.refresh_token = stored
                return RefreshResult.refreshed

            if not self.refresh_token:
                return RefreshResult.login_required

            return await self.refresh()

    def store(self, access_token: str, refresh_token: Optional[str]):
        self.token = access_token
        self.refresh_token = refresh_token
        if not self.machine:
            token_storage.save_token(self.http_origin, access_token, refresh_token)

    async def authenticate(self) -> None:
        code_verifier = secrets.token_urlsafe(64)
        code_challenge = (
            urlsafe_b64encode(hashlib.sha256(code_verifier.encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        state = secrets.token_urlsafe(32)

        runner, port, code_future = await self.start_callback_server(state)

        try:
            # The provider must allow this loopback redirect_uri for the client
            redirect_uri = f"http://127.0.0.1:{port}/callback"
            authorize_url = f"{self.authorization_endpoint}?" + urlencode(
                {
                    "client_id": self.client_id,
                    "redirect_uri": redirect_uri,
                    "response_type": "code",
                    "scope": " ".join(self.scopes),
                    "state": state,
                    "code_challenge": code_challenge,
                    "code_challenge_method": "S256",
                }
            )

            print(f"Logging in at {self.issuer}")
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

        await self.exchange_code(code, redirect_uri, code_verifier)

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

    async def fetch_token(
        self,
        *,
        code: Optional[str] = None,
        redirect_uri: Optional[str] = None,
        code_verifier: Optional[str] = None,
        refresh_token: Optional[str] = None,
        client_credentials: bool = False,
    ) -> dict:
        """Ask the token endpoint for tokens, with an authorization code, a
        refresh token or the machine client's credentials.

        Raises ProviderUnavailable when the provider cannot be reached or fails,
        and AuthenticationError when it refuses the grant or answers nonsense.
        """
        auth = None
        if client_credentials:
            # No scopes: openid and offline_access mean nothing for this grant
            data = {"grant_type": "client_credentials"}
            methods = self.token_auth_methods
            if methods and "client_secret_basic" not in methods:
                data |= {
                    "client_id": self.machine_id,
                    "client_secret": self.machine_secret,
                }
            else:
                auth = BasicAuth(self.machine_id, self.machine_secret)
        elif refresh_token:
            data = {
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": self.client_id,
            }
        else:
            data = {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "code_verifier": code_verifier,
                "client_id": self.client_id,
            }

        try:
            token = await self.fetch("POST", self.token_endpoint, data=data, auth=auth)
            token[self.token_key]  # Raises KeyError when the token is missing
        except FetchError as e:
            reason = e.body.get("error_description") or e.body.get("error")
            reason = reason or f"HTTP {e.status}"
            if e.status >= 500 or e.status == 429:
                raise ProviderUnavailable(
                    f"The identity provider is not available: {reason}."
                ) from e
            raise AuthenticationError(
                f"The identity provider refused the request: {reason}."
            ) from e
        except (ClientError, asyncio.TimeoutError) as e:
            raise ProviderUnavailable("Could not reach the identity provider.") from e
        except (ValueError, KeyError) as e:
            raise AuthenticationError(
                "The identity provider sent an unexpected response."
            ) from e

        return token

    async def exchange_code(
        self, code: str, redirect_uri: str, code_verifier: str
    ) -> None:
        token = await self.fetch_token(
            code=code, redirect_uri=redirect_uri, code_verifier=code_verifier
        )

        self.store(token[self.token_key], token.get("refresh_token"))
        if not self.refresh_token:
            print(
                "The provider did not issue a refresh token, so you will have "
                "to log in again when this login expires."
            )

    async def refresh(self) -> RefreshResult:
        """Silently exchange the stored refresh token for new tokens.

        Refresh tokens are rotated: the new access and refresh token are both
        stored on success.
        """
        try:
            token = await self.fetch_token(refresh_token=self.refresh_token)
        except ProviderUnavailable:
            return RefreshResult.unavailable
        except AuthenticationError:
            # invalid_grant and anything unexpected
            return RefreshResult.login_required

        # Providers that do not rotate refresh tokens omit it
        self.store(
            token[self.token_key], token.get("refresh_token") or self.refresh_token
        )
        return RefreshResult.refreshed
