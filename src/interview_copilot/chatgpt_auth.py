"""Official Sign in with ChatGPT for a personal, local application.

OAuth credentials belong to this app only. They never enter interview projects,
reports, public profile objects, or diagnostic messages.
"""

from __future__ import annotations

import asyncio
import base64
from contextlib import asynccontextmanager
import hashlib
import inspect
import json
import math
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile
import time
from typing import Any, Callable
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import UUID, uuid4
import webbrowser

import httpx
import jwt
from filelock import AsyncFileLock, FileLock, Timeout as LockTimeout
from platformdirs import user_config_dir
from pydantic import BaseModel


ISSUER = "https://auth.openai.com"
DISCOVERY_URL = ISSUER + "/.well-known/openid-configuration"
RESOURCE = "https://api.openai.com/v1"
PLAN_SCOPE = "chatgpt.tokens.use.direct"
SCOPES = "openid profile email offline_access resource.invoke " + PLAN_SCOPE
USAGE_URL = "https://chatgpt.com/settings/usage"
_TERMINAL_REFRESH_ERRORS = {
    "invalid_grant", "invalid_refresh_token", "token_expired",
    "refresh_token_expired", "refresh_token_invalidated", "refresh_token_reused",
}


class AuthError(RuntimeError):
    """A safe diagnostic; remote bodies and credentials are never interpolated."""

    def __init__(self, message: str, *, code: str | None = None,
                 status: int | None = None, request_id: str | None = None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.request_id = request_id


ChatGPTAuthError = AuthError


class SafeProfile(BaseModel):
    id: str
    email: str = ""
    client_id: str
    subject: str = ""
    plan_enabled: bool = False
    connected: bool = False


def _public(record: dict) -> SafeProfile:
    credentials = record.get("credentials", {})
    connected = bool(credentials.get("access_token") or credentials.get("id_token"))
    return SafeProfile(
        id=record["id"], email=record.get("email", ""), client_id=record["client_id"],
        subject=record.get("subject", ""), connected=connected,
        plan_enabled=PLAN_SCOPE in credentials.get("scopes", []) and bool(credentials.get("access_token")),
    )


def _safe_code(value: Any) -> str | None:
    return value if isinstance(value, str) and re.fullmatch(r"[a-z0-9_]{1,100}", value) else None


def _secure_endpoint(value: Any) -> str:
    if not isinstance(value, str):
        raise AuthError("OpenAI 인증 설정의 주소를 확인할 수 없습니다.")
    parts = urlsplit(value)
    if (parts.scheme != "https" or parts.hostname != "auth.openai.com"
            or parts.port not in {None, 443} or parts.username or parts.password or parts.fragment):
        raise AuthError("신뢰할 수 없는 OpenAI 인증 주소를 거부했습니다.")
    return value


class AuthManager:
    def __init__(self, directory: Path | None = None, http_client=None):
        self.directory = Path(directory or (Path(user_config_dir("interview-copilot")) / "chatgpt")).expanduser().absolute()
        if self.directory.is_symlink():
            raise AuthError("인증 폴더의 심볼릭 링크는 사용할 수 없습니다.")
        self.directory.mkdir(parents=True, mode=0o700, exist_ok=True)
        if not self.directory.is_dir():
            raise AuthError("인증 폴더를 만들 수 없습니다.")
        if os.name != "nt":
            if self.directory.stat().st_uid != os.getuid():
                raise AuthError("다른 사용자의 인증 폴더는 사용할 수 없습니다.")
            self.directory.chmod(0o700)
        self._path = self.directory / "accounts.json"
        self._lock_path = self.directory / "accounts.lock"
        self._protect_lock()
        self._http_client = http_client
        self._discovery: dict | None = None
        self._jwks: dict | None = None
        self._jwks_at = 0.0
        self._login_lock = asyncio.Lock()
        # Only host creation is synchronous; no network work happens under this lock.
        try:
            with FileLock(str(self._lock_path), timeout=5):
                state = self._load()
                if not self._path.exists():
                    self._write(state)
        except LockTimeout:
            raise AuthError("다른 프로세스가 인증 정보를 사용 중입니다. 잠시 후 다시 시도하세요.") from None

    def _protect_lock(self) -> None:
        if self._lock_path.is_symlink():
            raise AuthError("인증 잠금 파일의 심볼릭 링크는 사용할 수 없습니다.")
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(self._lock_path, flags, 0o600)
        try:
            if os.name != "nt":
                os.fchmod(descriptor, 0o600)
        finally:
            os.close(descriptor)

    def _load(self) -> dict:
        if self._path.is_symlink():
            raise AuthError("인증 파일의 심볼릭 링크는 사용할 수 없습니다.")
        if not self._path.exists():
            return {"version": 1, "host_id": "urn:uuid:" + str(uuid4()), "active_id": None, "profiles": []}
        try:
            descriptor = os.open(self._path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(descriptor, "r", encoding="utf-8") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or (os.name != "nt" and info.st_uid != os.getuid()):
                    raise AuthError("안전한 인증 파일이 아닙니다.")
                if os.name != "nt" and info.st_mode & 0o077:
                    raise AuthError("인증 파일 권한이 넓습니다. 소유자만 읽도록 0600으로 바꿔 주세요.")
                raw = stream.read(2_000_001)
            if len(raw) > 2_000_000:
                raise ValueError
            state = json.loads(raw)
            if (not isinstance(state, dict) or type(state.get("version")) is not int or state.get("version") != 1
                    or not isinstance(state.get("profiles"), list)
                    or not isinstance(state.get("host_id"), str)
                    or not state["host_id"].startswith("urn:uuid:")):
                raise ValueError
            if UUID(state["host_id"][len("urn:uuid:"):]).version != 4:
                raise ValueError
            seen_ids, seen_clients = set(), set()
            for record in state["profiles"]:
                if not isinstance(record, dict) or not isinstance(record.get("credentials", {}), dict):
                    raise ValueError
                SafeProfile.model_validate(_public(record))
                credentials = record.get("credentials", {})
                if (not isinstance(record["id"], str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", record["id"])
                        or record["id"] in seen_ids or record["client_id"] in seen_clients
                        or record["client_id"] == "dynamic_agent_client"
                        or not isinstance(credentials.get("scopes", []), list)
                        or any(not isinstance(scope, str) for scope in credentials.get("scopes", []))
                        or any(credentials.get(name) is not None and not isinstance(credentials[name], str)
                               for name in ("access_token", "refresh_token", "id_token"))
                        or not isinstance(credentials.get("expires_at", 0), (int, float))
                        or not math.isfinite(credentials.get("expires_at", 0))):
                    raise ValueError
                seen_ids.add(record["id"])
                seen_clients.add(record["client_id"])
            return state
        except AuthError:
            raise
        except (OSError, ValueError, TypeError, KeyError):
            raise AuthError("인증 파일을 읽을 수 없습니다. 원본을 보존하고 다른 인증 폴더를 지정하세요.") from None

    def _write(self, state: dict) -> None:
        if self._path.is_symlink() or self.directory.is_symlink():
            raise AuthError("심볼릭 링크에는 인증 정보를 저장하지 않습니다.")
        temporary = None
        try:
            descriptor, temporary = tempfile.mkstemp(prefix=".auth-", dir=self.directory)
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                if os.name != "nt":
                    os.fchmod(stream.fileno(), 0o600)
                json.dump(state, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self._path)
        except OSError:
            raise AuthError("인증 정보를 안전하게 저장하지 못했습니다.") from None
        finally:
            if temporary and os.path.exists(temporary):
                os.unlink(temporary)

    @asynccontextmanager
    async def _locked(self):
        self._protect_lock()
        try:
            async with AsyncFileLock(str(self._lock_path), timeout=10):
                yield
        except LockTimeout:
            raise AuthError("다른 프로세스가 인증 정보를 갱신 중입니다. 잠시 후 다시 시도하세요.") from None

    @asynccontextmanager
    async def _http(self):
        if self._http_client is not None:
            yield self._http_client
        else:
            async with httpx.AsyncClient(timeout=25, follow_redirects=False) as client:
                yield client

    async def _request(self, method: str, url: str, **kwargs) -> httpx.Response:
        try:
            async with self._http() as client:
                return await client.request(method, url, **kwargs)
        except (httpx.HTTPError, OSError):
            raise AuthError("ChatGPT 인증 서비스에 연결하지 못했습니다. 기존 연결 정보는 보존됩니다.") from None

    @staticmethod
    def _response_error(response: httpx.Response, message: str) -> AuthError:
        code = None
        try:
            body = response.json()
            error = body.get("error") if isinstance(body, dict) else None
            code = _safe_code(error.get("code") if isinstance(error, dict) else error)
        except (ValueError, AttributeError):
            pass
        request_id = response.headers.get("x-request-id") or response.headers.get("openai-request-id")
        # IDs are useful diagnostics only when they have a conservative shape.
        if request_id and not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", request_id):
            request_id = None
        suffix = f" (HTTP {response.status_code}" + (f", {code}" if code else "") + ")"
        return AuthError(message + suffix, code=code, status=response.status_code, request_id=request_id)

    async def _configuration(self) -> dict:
        if self._discovery is None:
            response = await self._request("GET", DISCOVERY_URL)
            if not response.is_success:
                raise self._response_error(response, "OpenAI 인증 설정을 불러오지 못했습니다.")
            try:
                config = response.json()
                if config.get("issuer") != ISSUER:
                    raise ValueError
                for name in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
                    _secure_endpoint(config[name])
                if config.get("revocation_endpoint"):
                    _secure_endpoint(config["revocation_endpoint"])
                self._discovery = config
            except (ValueError, KeyError, TypeError, AttributeError):
                raise AuthError("OpenAI 인증 설정 형식을 확인할 수 없습니다.") from None
        return self._discovery

    async def _verify_identity(self, token: str, client_id: str, nonce: str | None) -> dict:
        config = await self._configuration()
        try:
            header = jwt.get_unverified_header(token)
            algorithm, kid = header.get("alg"), header.get("kid")
            if algorithm not in {"RS256", "ES256"} or not isinstance(kid, str) or not kid:
                raise ValueError
            for attempt in range(2):
                if self._jwks is None or time.monotonic() - self._jwks_at > 300 or attempt:
                    response = await self._request("GET", config["jwks_uri"])
                    if not response.is_success:
                        raise self._response_error(response, "OpenAI 서명 키를 확인하지 못했습니다.")
                    self._jwks, self._jwks_at = response.json(), time.monotonic()
                candidates = [key for key in self._jwks.get("keys", [])
                              if key.get("kid") == kid and key.get("use", "sig") == "sig"]
                if candidates:
                    break
            if len(candidates) != 1:
                raise ValueError
            key = jwt.PyJWK.from_dict(candidates[0], algorithm=algorithm).key
            claims = jwt.decode(token, key, algorithms=[algorithm], audience=client_id, issuer=ISSUER,
                                leeway=5, options={"require": ["sub", "exp", "iat", "iss", "aud"]})
            if not isinstance(claims["sub"], str) or not claims["sub"]:
                raise ValueError
            if nonce is not None and (not isinstance(claims.get("nonce"), str)
                                      or not secrets.compare_digest(claims["nonce"], nonce)):
                raise ValueError
            if isinstance(claims.get("aud"), list) and len(claims["aud"]) > 1 and claims.get("azp") != client_id:
                raise ValueError
            return claims
        except AuthError:
            raise
        except (jwt.PyJWTError, ValueError, KeyError, TypeError, AttributeError):
            raise AuthError("ChatGPT 계정의 서명·대상·만료·nonce를 검증하지 못했습니다. 다시 로그인하세요.") from None

    def profiles(self) -> list[SafeProfile]:
        return [_public(record) for record in self._load()["profiles"]]

    def active_profile(self) -> SafeProfile | None:
        state = self._load()
        return next((_public(r) for r in state["profiles"] if r["id"] == state.get("active_id")), None)

    def select_profile(self, profile_id: str) -> SafeProfile:
        self._protect_lock()
        try:
            with FileLock(str(self._lock_path), timeout=5):
                state = self._load()
                record = next((r for r in state["profiles"] if r["id"] == profile_id), None)
                if record is None:
                    raise AuthError("저장된 ChatGPT 계정을 찾을 수 없습니다.")
                state["active_id"] = profile_id
                self._write(state)
                return _public(record)
        except LockTimeout:
            raise AuthError("인증 정보가 사용 중입니다. 잠시 후 다시 계정을 선택하세요.") from None

    async def _notify(self, callback: Callable | None, message: str) -> None:
        if callback:
            result = callback(message)
            if inspect.isawaitable(result):
                await result

    async def login(self, *, profile_id: str | None = None, on_url: Callable | None = None,
                    timeout_seconds: float = 180, open_browser: bool = True) -> SafeProfile:
        if timeout_seconds <= 0:
            raise AuthError("로그인 제한 시간은 0보다 커야 합니다.")
        async with self._login_lock:
            config = await self._configuration()
            saved = self._load()
            previous = next((r for r in saved["profiles"] if r["id"] == profile_id), None)
            if profile_id is not None and previous is None:
                raise AuthError("다시 연결할 ChatGPT 계정을 찾을 수 없습니다.")
            state, nonce, verifier = (secrets.token_urlsafe(size) for size in (32, 32, 64))
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
            callback = asyncio.get_running_loop().create_future()
            expected_host = ""

            async def receive(reader, writer):
                status_code, body = 400, "로그인 응답을 확인할 수 없습니다."
                try:
                    header_bytes = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=5)
                    if len(header_bytes) > 32768:
                        raise ValueError
                    lines = header_bytes.decode("ascii").split("\r\n")
                    method, target, _ = lines[0].split(" ", 2)
                    headers = dict(line.split(":", 1) for line in lines[1:] if ":" in line)
                    host = next((v.strip() for k, v in headers.items() if k.lower() == "host"), "")
                    uri = urlsplit(target)
                    if method != "GET" or uri.path != "/auth/callback" or uri.scheme or host != expected_host:
                        raise ValueError
                    query = parse_qs(uri.query, keep_blank_values=True)
                    if any(len(values) != 1 for values in query.values()):
                        raise ValueError
                    values = {key: val[0] for key, val in query.items()}
                    if not secrets.compare_digest(values.get("state", ""), state):
                        raise AuthError("로그인 응답의 state가 일치하지 않습니다. 다시 로그인하세요.")
                    if callback.done():
                        raise ValueError
                    if values.get("error"):
                        raise AuthError("ChatGPT 로그인 또는 구독 사용 승인이 취소되었습니다.", code=_safe_code(values["error"]))
                    returned = values.get("client_id") or (previous["client_id"] if previous else None)
                    if not returned or returned == "dynamic_agent_client" or not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", returned):
                        raise AuthError("발급된 ChatGPT client_id가 없어 등록을 완료하지 못했습니다.")
                    if previous and returned != previous["client_id"]:
                        raise AuthError("선택한 계정과 로그인 등록 정보가 다릅니다. 기존 계정은 보존했습니다.")
                    if not values.get("code"):
                        raise AuthError("ChatGPT 로그인 코드가 없습니다. 다시 로그인하세요.")
                    callback.set_result((values["code"], returned))
                    status_code, body = 200, "브라우저 인증 응답을 받았습니다. 터미널에서 계정 검증 결과를 확인하세요."
                except AuthError as error:
                    if not callback.done():
                        callback.set_exception(error)
                except (ValueError, UnicodeError, asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
                    pass
                finally:
                    encoded = body.encode("utf-8")
                    writer.write((f"HTTP/1.1 {status_code} {'OK' if status_code == 200 else 'Bad Request'}\r\n"
                                  "Content-Type: text/plain; charset=utf-8\r\nCache-Control: no-store\r\n"
                                  "Referrer-Policy: no-referrer\r\nContent-Security-Policy: default-src 'none'\r\n"
                                  f"Content-Length: {len(encoded)}\r\nConnection: close\r\n\r\n").encode() + encoded)
                    try:
                        await writer.drain()
                    except (ConnectionError, OSError):
                        pass
                    writer.close()
                    await writer.wait_closed()

            try:
                server = await asyncio.start_server(receive, "127.0.0.1", 0, limit=32768)
            except OSError:
                raise AuthError("로그인 콜백용 127.0.0.1 포트를 열 수 없습니다. 로컬 네트워크 권한을 확인하세요.") from None
            try:
                port = server.sockets[0].getsockname()[1]
                expected_host = f"127.0.0.1:{port}"
                redirect_uri = f"http://{expected_host}/auth/callback"
                params = {
                    "client_id": previous["client_id"] if previous else "dynamic_agent_client",
                    "ext_agent_host_id": saved["host_id"], "response_type": "code", "redirect_uri": redirect_uri,
                    "scope": SCOPES, "resource": RESOURCE, "state": state, "nonce": nonce,
                    "code_challenge_method": "S256", "code_challenge": challenge,
                }
                if previous:
                    credentials = previous.get("credentials", {})
                    if previous.get("email"):
                        params["login_hint"] = previous["email"]
                    if PLAN_SCOPE not in credentials.get("scopes", []) and previous.get("subject"):
                        params["prompt"] = "consent"
                    if open_browser and credentials.get("id_token"):
                        params["id_token_hint"] = credentials["id_token"]
                else:
                    params["agent_name_hint"] = "Interview Copilot"
                url = config["authorization_endpoint"] + "?" + urlencode(params)
                safe_url = config["authorization_endpoint"] + "?" + urlencode({k: v for k, v in params.items() if k != "id_token_hint"})
                if "id_token_hint" in params:
                    await self._notify(on_url, "기존 ChatGPT 계정을 브라우저에서 다시 연결합니다. 인증 URL은 표시하지 않습니다.")
                else:
                    await self._notify(on_url, safe_url)
                if open_browser:
                    try:
                        opened = await asyncio.to_thread(webbrowser.open, url)
                    except Exception:
                        # Browser-launch exceptions may contain the URL/id-token
                        # hint; never relay their text through a UI error handler.
                        opened = False
                    if not opened:
                        await self._notify(on_url, safe_url)
                code, client_id = await asyncio.wait_for(callback, timeout=timeout_seconds)
            except asyncio.TimeoutError:
                raise AuthError("ChatGPT 로그인 대기 시간이 지났습니다. 다시 로그인하세요.") from None
            finally:
                server.close()
                await server.wait_closed()
                if not callback.done():
                    callback.cancel()

            # Retain the issued registration even if the one-time code later expires.
            async with self._locked():
                current = self._load()
                registration = next((r for r in current["profiles"] if r["client_id"] == client_id), None)
                if registration is None:
                    registration = {"id": uuid4().hex, "client_id": client_id, "subject": "", "email": "", "credentials": {}}
                    current["profiles"].append(registration)
                    self._write(current)
                registration_id = registration["id"]
            response = await self._request("POST", config["token_endpoint"], data={
                "grant_type": "authorization_code", "client_id": client_id, "code": code,
                "code_verifier": verifier, "redirect_uri": redirect_uri, "resource": RESOURCE,
            })
            if not response.is_success:
                raise self._response_error(response, "ChatGPT 로그인 코드를 교환하지 못했습니다. 발급 등록은 보존했으니 해당 계정으로 다시 연결하세요.")
            try:
                tokens = response.json()
                identity_token = tokens["id_token"]
                if not isinstance(identity_token, str) or not isinstance(tokens.get("scope"), str):
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                raise AuthError("ChatGPT 로그인 응답에 계정 또는 권한 정보가 없습니다.") from None
            identity = await self._verify_identity(identity_token, client_id, nonce)
            if previous and previous.get("subject") and identity["sub"] != previous["subject"]:
                raise AuthError("선택한 계정과 인증된 계정이 다릅니다. 기존 연결을 바꾸지 않았습니다.")
            async with self._locked():
                current = self._load()
                registration = next(r for r in current["profiles"] if r["id"] == registration_id)
                if registration.get("subject") and identity["sub"] != registration["subject"]:
                    raise AuthError("이미 저장된 계정과 인증 결과가 다릅니다. 기존 연결은 보존됩니다.")
                credentials = self._credentials(tokens)
                registration.update(subject=identity["sub"], email=identity.get("email", "") if isinstance(identity.get("email", ""), str) else "", credentials=credentials)
                current["active_id"] = registration_id
                self._write(current)
                return _public(registration)

    @staticmethod
    def _credentials(tokens: dict, previous: dict | None = None) -> dict:
        previous = previous or {}
        try:
            expiry = float(tokens.get("expires_in", 3600))
            if not math.isfinite(expiry) or expiry <= 0 or expiry > 365 * 86400:
                raise ValueError
            scope = tokens.get("scope")
            scopes = list(dict.fromkeys(scope.split())) if isinstance(scope, str) else previous.get("scopes", [])
            values = {key: tokens.get(key, previous.get(key)) for key in ("access_token", "refresh_token", "id_token")}
            if any(value is not None and not isinstance(value, str) for value in values.values()):
                raise ValueError
            if tokens.get("token_type", "Bearer").casefold() != "bearer":
                raise ValueError
            if PLAN_SCOPE in scopes and not values["access_token"]:
                raise ValueError
            return {**values, "scopes": scopes, "expires_at": time.time() + expiry, "saved_at": time.time()}
        except (ValueError, TypeError, AttributeError):
            raise AuthError("ChatGPT 인증 토큰의 형식이나 만료 정보를 확인할 수 없습니다.") from None

    async def access_token(self) -> str:
        async with self._locked():
            state = self._load()
            record = next((r for r in state["profiles"] if r["id"] == state.get("active_id")), None)
            if record is None:
                raise AuthError("ChatGPT 로그인이 필요합니다. Continue with ChatGPT로 연결하세요.")
            credentials = record.get("credentials", {})
            if PLAN_SCOPE not in credentials.get("scopes", []):
                raise AuthError("ChatGPT 구독 사용 권한이 없습니다. 다시 연결해 구독 사용을 승인하세요.", code="plan_usage_not_enabled")
            token = credentials.get("access_token")
            if token and credentials.get("expires_at", 0) > time.time() + 60:
                return token
            refresh = credentials.get("refresh_token")
            if not refresh:
                raise AuthError("ChatGPT 연결이 만료되었습니다. 저장된 계정으로 다시 로그인하세요.")
            config = await self._configuration()
            response = await self._request("POST", config["token_endpoint"], data={
                "grant_type": "refresh_token", "client_id": record["client_id"],
                "refresh_token": refresh, "resource": RESOURCE,
            })
            if not response.is_success:
                error = self._response_error(response, "ChatGPT 연결을 갱신하지 못했습니다.")
                if error.code in _TERMINAL_REFRESH_ERRORS:
                    record["credentials"] = {"scopes": credentials.get("scopes", [])}
                    self._write(state)
                    raise AuthError("ChatGPT 연결이 해제되었거나 만료되었습니다. 저장된 계정으로 다시 로그인하세요.", code=error.code, status=error.status, request_id=error.request_id)
                raise error
            try:
                tokens = response.json()
                if not isinstance(tokens, dict) or not isinstance(tokens.get("access_token"), str) or not tokens["access_token"]:
                    raise ValueError
            except ValueError:
                raise AuthError("ChatGPT 갱신 응답을 확인하지 못했습니다. 기존 연결 정보는 보존됩니다.") from None
            if tokens.get("id_token"):
                identity = await self._verify_identity(tokens["id_token"], record["client_id"], nonce=None)
                if identity["sub"] != record["subject"]:
                    raise AuthError("ChatGPT 갱신 계정이 기존 계정과 다릅니다. 새 토큰을 사용하지 않았습니다.")
            replacement = self._credentials(tokens, previous=credentials)
            record["credentials"] = replacement
            self._write(state)
            if PLAN_SCOPE not in replacement["scopes"]:
                raise AuthError("ChatGPT 구독 사용 권한이 해제되었습니다. 다시 연결하세요.", code="plan_usage_not_enabled")
            return replacement["access_token"]

    async def logout(self, profile_id: str | None = None) -> bool:
        async with self._locked():
            state = self._load()
            profile_id = profile_id or state.get("active_id")
            record = next((r for r in state["profiles"] if r["id"] == profile_id), None)
            if record is None:
                return True
            refresh = record.get("credentials", {}).get("refresh_token")
            confirmed = not bool(refresh)
            if refresh:
                try:
                    config = await self._configuration()
                    endpoint = config.get("revocation_endpoint")
                    if endpoint:
                        for attempt in range(2):
                            try:
                                response = await self._request("POST", endpoint, data={
                                    "token": refresh, "token_type_hint": "refresh_token", "client_id": record["client_id"],
                                })
                                confirmed = response.status_code == 200
                                if confirmed or response.status_code < 500:
                                    break
                            except AuthError:
                                confirmed = False
                            if not attempt:
                                await asyncio.sleep(0.2)
                except AuthError:
                    confirmed = False
            record["credentials"] = {"scopes": record.get("credentials", {}).get("scopes", [])}
            self._write(state)
            return confirmed

    async def list_models(self) -> list[dict]:
        token = await self.access_token()
        response = await self._request("GET", RESOURCE + "/models", headers={"Authorization": "Bearer " + token})
        if not response.is_success:
            raise self._response_error(response, "선택한 ChatGPT 계정의 모델 목록을 불러오지 못했습니다.")
        try:
            values = response.json()["models"]
            if not isinstance(values, list):
                raise ValueError
            return [{"slug": row["slug"], "display_name": row.get("display_name") or row["slug"]}
                    for row in values if isinstance(row, dict) and row.get("visibility") == "list"
                    and isinstance(row.get("slug"), str) and row["slug"].strip()]
        except (ValueError, KeyError, TypeError):
            raise AuthError("ChatGPT 모델 목록 응답 형식을 확인할 수 없습니다.") from None
