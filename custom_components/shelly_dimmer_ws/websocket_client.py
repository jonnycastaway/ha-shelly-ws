"""WebSocket client for Shelly Gen2+ RPC API (Gen3 Dimmer, Gen4 EM Mini, ...)."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import secrets
from typing import Any, Callable

import aiohttp

from .const import (
    DEFAULT_USERNAME,
    RPC_TIMEOUT,
    WS_HEARTBEAT_INTERVAL,
    WS_RECONNECT_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

_HA2 = hashlib.sha256(b"dummy_method:dummy_uri").hexdigest()


class ShellyAuthError(Exception):
    """Raised when Shelly authentication fails."""


class ShellyRpcError(Exception):
    """Raised when a Shelly RPC call returns an error."""

    def __init__(self, code: int | None, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"RPC error {code}: {message}")


def _hex_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class _ShellyAuth:
    """Digest SHA-256 authentication state for a Shelly WebSocket session."""

    def __init__(self, username: str, password: str, realm: str) -> None:
        self.username = username
        self.password = password
        self.realm = realm
        self.ha1 = _hex_hash(f"{username}:{realm}:{password}")
        self.nonce: Any = ""
        self.algorithm = "SHA-256"
        self.nc = 1

    def update_challenge(self, challenge: dict[str, Any]) -> None:
        """Update nonce/counter from a 401 challenge."""
        self.nonce = challenge["nonce"]
        algorithm = str(challenge.get("algorithm", "SHA-256"))
        if algorithm.upper() != "SHA-256":
            raise ShellyAuthError(f"Unsupported auth algorithm: {algorithm}")
        self.algorithm = algorithm
        self.nc = int(challenge.get("nc", 1))

    def auth_frame(self) -> dict[str, Any]:
        """Build the auth object for the next request and advance nc."""
        cnonce = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
        nc = self.nc
        response = _hex_hash(
            f"{self.ha1}:{self.nonce}:{nc}:{cnonce}:auth:{_HA2}"
        )
        self.nc += 1
        return {
            "realm": self.realm,
            "username": self.username,
            "nonce": self.nonce,
            "nc": nc,
            "cnonce": cnonce,
            "response": response,
            "algorithm": self.algorithm,
        }


class ShellyWebSocketClient:
    """Manages a persistent WebSocket connection to a Shelly Gen2+ device."""

    def __init__(
        self,
        host: str,
        port: int,
        username: str | None,
        password: str | None,
        on_update: Callable[[dict], None],
        on_connected: Callable[[], None] | None = None,
        on_disconnected: Callable[[], None] | None = None,
    ) -> None:
        self._host = host
        self._port = port
        self._username = username or None
        self._password = password or None
        self._on_update = on_update
        self._on_connected = on_connected
        self._on_disconnected = on_disconnected

        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._session: aiohttp.ClientSession | None = None
        self._running = False
        self._connected = False
        self._msg_id = 0
        self._pending: dict[int, asyncio.Future] = {}
        self._task: asyncio.Task | None = None
        self._connected_event = asyncio.Event()
        self._auth: _ShellyAuth | None = None
        self._auth_lock = asyncio.Lock()

    @property
    def uri(self) -> str:
        return f"ws://{self._host}:{self._port}/rpc"

    @property
    def connected(self) -> bool:
        return self._connected

    async def wait_connected(self, timeout: float = 5.0) -> None:
        """Wait until the WebSocket connection is established."""
        await asyncio.wait_for(self._connected_event.wait(), timeout)

    async def start(self) -> None:
        """Start the WebSocket connection loop."""
        if self._task is not None and not self._task.done():
            return
        self._running = True
        self._task = asyncio.create_task(self._connection_loop())

    async def stop(self) -> None:
        """Stop the WebSocket connection."""
        self._running = False
        task = self._task
        self._task = None
        if task and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        if self._ws and not self._ws.closed:
            await self._ws.close()
        if self._session and not self._session.closed:
            await self._session.close()
        self._connected = False
        self._connected_event.clear()
        self._fail_pending(ConnectionError("WebSocket stopped"))

    async def _connection_loop(self) -> None:
        """Reconnect loop – keeps connection alive."""
        while self._running:
            try:
                await self._connect()
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as err:
                _LOGGER.warning(
                    "WebSocket connection error: %s – retrying in %ss",
                    err,
                    WS_RECONNECT_INTERVAL,
                )
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001
                _LOGGER.error("Unexpected WebSocket error: %s", err)

            if self._connected:
                self._connected = False
                self._connected_event.clear()
                if self._on_disconnected:
                    self._on_disconnected()

            if self._running:
                await asyncio.sleep(WS_RECONNECT_INTERVAL)

    async def _connect(self) -> None:
        """Open WebSocket and listen for messages."""
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()

        _LOGGER.debug("Connecting to %s", self.uri)
        async with self._session.ws_connect(
            self.uri, heartbeat=WS_HEARTBEAT_INTERVAL
        ) as ws:
            self._ws = ws
            self._connected = True
            self._connected_event.set()
            _LOGGER.info("Connected to Shelly at %s", self.uri)

            if self._on_connected:
                self._on_connected()

            reader = asyncio.create_task(self._reader_loop(ws))
            initial = asyncio.create_task(self._fetch_initial_status())
            try:
                await reader
            finally:
                reader.cancel()
                initial.cancel()
                self._ws = None
                self._fail_pending(ConnectionError("WebSocket disconnected"))

    async def _reader_loop(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        """Read messages until the connection closes."""
        async for msg in ws:
            if msg.type == aiohttp.WSMsgType.TEXT:
                await self._handle_message(msg.data)
            elif msg.type == aiohttp.WSMsgType.ERROR:
                _LOGGER.error("WebSocket error: %s", ws.exception())
                break
            elif msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED):
                _LOGGER.debug("WebSocket closed")
                break

    async def _fetch_initial_status(self) -> None:
        """Fetch the full status right after connecting."""
        try:
            result = await self.call("Shelly.GetStatus")
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Initial Shelly.GetStatus failed: %s", err)
            return
        self._on_update({"method": "NotifyStatus", "params": result})

    def _next_id(self) -> int:
        self._msg_id += 1
        return self._msg_id

    def _fail_pending(self, exc: Exception) -> None:
        """Fail all open RPC futures (e.g. after disconnect)."""
        for future in list(self._pending.values()):
            if not future.done():
                future.set_exception(exc)
        self._pending.clear()

    async def _call_once(self, method: str, params: dict | None) -> dict:
        """Send one RPC request and wait for its raw response frame."""
        if not self._connected or self._ws is None:
            raise ConnectionError("WebSocket not connected")

        msg_id = self._next_id()
        payload: dict[str, Any] = {
            "id": msg_id,
            "src": "ha-client",
            "method": method,
        }
        if params:
            payload["params"] = params
        if self._auth is not None and self._auth.nonce:
            payload["auth"] = self._auth.auth_frame()

        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()
        self._pending[msg_id] = future
        try:
            await self._ws.send_str(json.dumps(payload))
            return await asyncio.wait_for(future, timeout=RPC_TIMEOUT)
        except asyncio.TimeoutError:
            raise TimeoutError(f"RPC call {method} timed out") from None
        finally:
            self._pending.pop(msg_id, None)

    async def call(self, method: str, params: dict | None = None) -> dict:
        """Send RPC and await result, handling Shelly digest auth."""
        async with self._auth_lock:
            auth_retried = False
            stale_retried = False

            while True:
                response = await self._call_once(method, params)
                if "result" in response:
                    return response["result"]

                error = response.get("error") or {}
                code = error.get("code")
                message = str(error.get("message", "RPC error"))

                if code != 401:
                    raise ShellyRpcError(code, message)

                if not self._password:
                    raise ShellyAuthError("Device requires authentication")

                try:
                    challenge = (
                        json.loads(message)
                        if isinstance(message, str)
                        else dict(message)
                    )
                except (json.JSONDecodeError, TypeError, ValueError) as err:
                    raise ShellyAuthError(message) from err

                stale = challenge.get("stale") is True
                if stale:
                    if stale_retried:
                        raise ShellyAuthError("Nonce repeatedly rejected")
                    stale_retried = True
                else:
                    if auth_retried:
                        raise ShellyAuthError("Authentication failed")
                    auth_retried = True

                if self._auth is None:
                    username = self._username or DEFAULT_USERNAME
                    realm = str(challenge.get("realm", self._host))
                    self._auth = _ShellyAuth(username, self._password, realm)
                self._auth.update_challenge(challenge)

    async def _handle_message(self, raw: str) -> None:
        """Dispatch incoming WebSocket message."""
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            _LOGGER.warning("Invalid JSON received: %s", raw)
            return

        _LOGGER.debug("WS message: %s", data)

        msg_id = data.get("id")
        method = data.get("method")

        # Pending futures auflösen (Antworten auf call())
        if msg_id is not None and msg_id in self._pending:
            future = self._pending.pop(msg_id)
            if not future.done():
                future.set_result(data)
            return

        # Push-Benachrichtigungen
        if method in ("NotifyStatus", "NotifyFullStatus", "NotifyEvent"):
            self._on_update(data)
        elif "result" in data:
            # Antwort auf fire-and-forget RPC
            self._on_update({"method": "NotifyStatus", "params": data["result"]})
