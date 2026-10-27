"""Signed local OAuth fixtures; no ChatGPT account or external request is used."""

import asyncio
import base64
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import time
from urllib.parse import parse_qs, urlencode, urlsplit

from cryptography.hazmat.primitives.asymmetric import rsa
import httpx
import jwt
import pytest

from interview_copilot.chatgpt_auth import (
    AuthError, AuthManager, DISCOVERY_URL, ISSUER, PLAN_SCOPE, RESOURCE, SCOPES,
)


class LocalOpenAI:
    def __init__(self):
        self.kid = "local-key"
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.jwk = jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key(), as_dict=True)
        self.jwk.update(kid="local-key", alg="RS256", use="sig")
        self.subject = "subject-1"
        self.email = "same@example.test"
        self.nonce = ""
        self.scope = SCOPES
        self.changes = {}
        self.requests = []
        self.refresh_error = None
        self.token_error = None
        self.revoke_status = 200
        self.config = {
            "issuer": ISSUER,
            "authorization_endpoint": ISSUER + "/api/accounts/authorize",
            "token_endpoint": ISSUER + "/api/accounts/oauth/token",
            "jwks_uri": ISSUER + "/.well-known/jwks.json",
            "revocation_endpoint": ISSUER + "/oauth/revoke",
        }

    def signed(self, client_id, **changes):
        claims = {"iss": ISSUER, "aud": client_id, "sub": self.subject,
                  "email": self.email, "nonce": self.nonce,
                  "iat": int(time.time()), "exp": int(time.time()) + 3600}
        claims.update(self.changes)
        claims.update(changes)
        return jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": self.kid})

    def handle(self, request):
        self.requests.append(request)
        url = str(request.url)
        if url == DISCOVERY_URL:
            return httpx.Response(200, json=self.config)
        if url == self.config["jwks_uri"]:
            return httpx.Response(200, json={"keys": [self.jwk]})
        if url == self.config["token_endpoint"]:
            values = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            refresh = values["grant_type"] == "refresh_token"
            error = self.refresh_error if refresh else self.token_error
            if error:
                return httpx.Response(error[0], json={"error": error[1]}, headers={"x-request-id": "req-local"})
            return httpx.Response(200, json={
                "id_token": self.signed(values["client_id"]), "token_type": "Bearer",
                "access_token": "replacement-access" if refresh else "fixture-access",
                "refresh_token": "replacement-refresh" if refresh else "fixture-refresh",
                "scope": self.scope, "expires_in": 3600,
            })
        if url == self.config["revocation_endpoint"]:
            return httpx.Response(self.revoke_status)
        if url == RESOURCE + "/models":
            assert request.headers["Authorization"] in {"Bearer fixture-access", "Bearer replacement-access"}
            return httpx.Response(200, json={"models": [
                {"slug": "second", "display_name": "Second", "visibility": "list"},
                {"slug": "hidden", "display_name": "Hidden", "visibility": "hide"},
                {"slug": "first", "display_name": "First", "visibility": "list"},
            ]})
        raise AssertionError("Unexpected request destination")

    def token_requests(self):
        return [r for r in self.requests if str(r.url) == self.config["token_endpoint"]]


@pytest.fixture
def local():
    return LocalOpenAI()


@pytest.fixture
async def manager(tmp_path, local):
    async with httpx.AsyncClient(transport=httpx.MockTransport(local.handle)) as client:
        yield AuthManager(tmp_path / "auth", http_client=client)


async def sign_in(manager, local, *, client_id="oaiapp_local_1", profile_id=None, callback_changes=None):
    captured = {}

    async def browser(url):
        params = {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}
        captured.update(params)
        local.nonce = params["nonce"]
        query = {"state": params["state"], "code": "one-time-code", "client_id": client_id}
        query.update(callback_changes or {})
        async with httpx.AsyncClient() as callback_client:
            response = await callback_client.get(params["redirect_uri"] + "?" + urlencode(query))
            captured["callback_status"] = response.status_code

    result = await manager.login(profile_id=profile_id, on_url=browser, open_browser=False, timeout_seconds=2)
    return result, captured


def load_state(manager):
    return json.loads((manager.directory / "accounts.json").read_text())


def expire(manager):
    state = load_state(manager)
    state["profiles"][0]["credentials"]["expires_at"] = 0
    manager._write(state)


async def test_signed_loopback_login_stores_only_private_credentials(manager, local):
    profile, params = await sign_in(manager, local)
    assert profile.plan_enabled and profile.connected
    assert profile.subject == "subject-1"
    assert params["client_id"] == "dynamic_agent_client"
    assert params["agent_name_hint"] == "Interview Copilot"
    assert params["scope"] == SCOPES and params["resource"] == RESOURCE
    assert params["redirect_uri"].startswith("http://127.0.0.1:") and params["redirect_uri"].endswith("/auth/callback")
    values = {k: v[0] for k, v in parse_qs(local.token_requests()[0].content.decode()).items()}
    assert values["client_id"] == "oaiapp_local_1"
    assert values["redirect_uri"] == params["redirect_uri"]
    assert values["resource"] == RESOURCE
    assert base64.urlsafe_b64encode(hashlib.sha256(values["code_verifier"].encode()).digest()).rstrip(b"=").decode() == params["code_challenge"]
    assert "client_secret" not in values
    assert "fixture-access" not in repr(profile) + profile.model_dump_json()
    assert "id_token" not in profile.model_dump()
    assert manager.active_profile() == profile
    assert await manager.access_token() == "fixture-access"
    if os.name != "nt":
        assert stat.S_IMODE(manager.directory.stat().st_mode) == 0o700
        assert stat.S_IMODE((manager.directory / "accounts.json").stat().st_mode) == 0o600


async def test_returning_login_reuses_host_and_registration_with_fresh_secrets(manager, local):
    first, initial = await sign_in(manager, local)
    again, params = await sign_in(manager, local, profile_id=first.id)
    assert first.id == again.id
    assert params["client_id"] == first.client_id
    assert params["ext_agent_host_id"] == initial["ext_agent_host_id"]
    assert "agent_name_hint" not in params
    assert "id_token_hint" not in params  # copyable, headless authorization URL
    assert params["state"] != initial["state"] and params["nonce"] != initial["nonce"]
    assert params["code_challenge"] != initial["code_challenge"]
    recreated = AuthManager(manager.directory, http_client=manager._http_client)
    assert recreated.active_profile() == again
    assert load_state(recreated)["host_id"] == initial["ext_agent_host_id"]


@pytest.mark.parametrize("changes", [{"state": "forged"}, {"client_id": ""}, {"error": "access_denied"}])
async def test_invalid_initial_callback_never_exchanges_code(manager, local, changes):
    with pytest.raises(AuthError):
        await sign_in(manager, local, callback_changes=changes)
    assert not local.token_requests()
    assert manager.active_profile() is None


async def test_returning_callback_client_mismatch_preserves_old_connection(manager, local):
    profile, _ = await sign_in(manager, local)
    previous = (manager.directory / "accounts.json").read_bytes()
    with pytest.raises(AuthError, match="등록 정보"):
        await sign_in(manager, local, profile_id=profile.id, client_id="other_client")
    assert (manager.directory / "accounts.json").read_bytes() == previous
    assert len(local.token_requests()) == 1


@pytest.mark.parametrize("changes", [
    {"iss": "https://untrusted.test"}, {"aud": "wrong-client"},
    {"exp": 1}, {"iat": int(time.time()) + 9999}, {"nonce": "forged"}, {"sub": ""},
])
async def test_signed_but_invalid_identity_is_rejected(manager, local, changes):
    local.changes = changes
    with pytest.raises(AuthError, match="검증"):
        await sign_in(manager, local)
    assert manager.active_profile() is None
    assert not manager.profiles()[0].connected


async def test_forged_signature_is_rejected(manager, local):
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    original = local.signed

    def wrong(client_id, **kwargs):
        claims = jwt.decode(original(client_id), options={"verify_signature": False})
        return jwt.encode(claims, other, algorithm="RS256", headers={"kid": "local-key"})

    local.signed = wrong
    with pytest.raises(AuthError, match="검증"):
        await sign_in(manager, local)
    assert manager.active_profile() is None


async def test_identity_only_permission_does_not_authorize_inference(manager, local):
    local.scope = "openid profile email"
    profile, _ = await sign_in(manager, local)
    assert profile.connected and not profile.plan_enabled
    with pytest.raises(AuthError, match="구독 사용 권한"):
        await manager.access_token()
    _, params = await sign_in(manager, local, profile_id=profile.id)
    assert params["prompt"] == "consent"


async def test_same_email_registrations_remain_separate_and_switchable(manager, local):
    first, _ = await sign_in(manager, local)
    local.subject = "subject-2"
    second, _ = await sign_in(manager, local, client_id="oaiapp_local_2")
    assert first.email == second.email and first.id != second.id
    assert len(manager.profiles()) == 2
    assert manager.active_profile() == second
    assert manager.select_profile(first.id) == first
    assert manager.active_profile() == first


async def test_returning_identity_mismatch_cannot_replace_tokens(manager, local):
    first, _ = await sign_in(manager, local)
    previous = (manager.directory / "accounts.json").read_bytes()
    local.subject = "subject-other"
    with pytest.raises(AuthError, match="계정이 다릅니다"):
        await sign_in(manager, local, profile_id=first.id)
    assert (manager.directory / "accounts.json").read_bytes() == previous


async def test_expired_code_retains_issued_registration_for_retry(manager, local):
    local.token_error = (400, "invalid_grant")
    with pytest.raises(AuthError, match="invalid_grant"):
        await sign_in(manager, local)
    profile = manager.profiles()[0]
    assert profile.client_id == "oaiapp_local_1" and not profile.connected
    local.token_error = None
    confirmed, params = await sign_in(manager, local, profile_id=profile.id)
    assert confirmed.id == profile.id and params["client_id"] == "oaiapp_local_1"


async def test_refresh_is_serialized_and_rotates_credentials_together(manager, local):
    first, _ = await sign_in(manager, local)
    expire(manager)
    another = AuthManager(manager.directory, http_client=manager._http_client)
    assert await asyncio.gather(manager.access_token(), another.access_token()) == ["replacement-access"] * 2
    requests = [r for r in local.token_requests() if b"grant_type=refresh_token" in r.content]
    assert len(requests) == 1
    values = parse_qs(requests[0].content.decode())
    assert values["client_id"] == [first.client_id]
    assert values["refresh_token"] == ["fixture-refresh"]
    assert "scope" not in values
    saved = load_state(manager)["profiles"][0]["credentials"]
    assert saved["access_token"] == "replacement-access" and saved["refresh_token"] == "replacement-refresh"
    assert saved["expires_at"] > time.time()


@pytest.mark.parametrize("status,code,cleared", [(400, "invalid_grant", True), (503, "temporarily_unavailable", False), (400, "invalid_client", False)])
async def test_refresh_error_preserves_or_clears_only_as_documented(manager, local, status, code, cleared):
    profile, _ = await sign_in(manager, local)
    expire(manager)
    previous = (manager.directory / "accounts.json").read_bytes()
    local.refresh_error = status, code
    with pytest.raises(AuthError) as caught:
        await manager.access_token()
    assert caught.value.code == code and caught.value.status == status
    assert caught.value.request_id == "req-local"
    record = load_state(manager)["profiles"][0]
    assert record["client_id"] == profile.client_id and record["subject"] == profile.subject
    if cleared:
        assert not record["credentials"].get("access_token")
        assert not record["credentials"].get("refresh_token")
    else:
        assert (manager.directory / "accounts.json").read_bytes() == previous


@pytest.mark.parametrize("remote_status,confirmed", [(200, True), (503, False)])
async def test_logout_revokes_and_clears_tokens_but_keeps_registration(manager, local, remote_status, confirmed):
    profile, params = await sign_in(manager, local)
    local.revoke_status = remote_status
    assert await manager.logout() is confirmed
    public = manager.active_profile()
    assert public.id == profile.id and not public.connected
    assert not public.plan_enabled
    record = load_state(manager)
    assert record["host_id"] == params["ext_agent_host_id"]
    assert "fixture-refresh" not in json.dumps(record) and "fixture-access" not in json.dumps(record)
    calls = [r for r in local.requests if str(r.url) == local.config["revocation_endpoint"]]
    assert calls and parse_qs(calls[0].content.decode())["client_id"] == [profile.client_id]


async def test_model_list_uses_current_token_and_server_display_order(manager, local):
    await sign_in(manager, local)
    assert await manager.list_models() == [{"slug": "second", "display_name": "Second"}, {"slug": "first", "display_name": "First"}]


def test_symlink_and_corrupt_store_are_never_overwritten(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "linked"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(AuthError, match="심볼릭"):
        AuthManager(link)
    manager = AuthManager(tmp_path / "auth")
    path = manager.directory / "accounts.json"
    path.write_text("broken")
    with pytest.raises(AuthError, match="원본"):
        AuthManager(manager.directory)
    assert path.read_text() == "broken"
    path.unlink()
    target = tmp_path / "outside"
    target.write_text("private")
    path.symlink_to(target)
    with pytest.raises(AuthError, match="심볼릭"):
        manager.profiles()
    assert target.read_text() == "private"


async def test_remote_error_body_and_token_never_appear_in_error(manager, local):
    local.token_error = 400, "fixture-access with private body"
    with pytest.raises(AuthError) as caught:
        await sign_in(manager, local)
    assert "fixture-access" not in str(caught.value)
    assert caught.value.code is None


async def test_listener_timeout_preserves_other_accounts(manager, local):
    profile, _ = await sign_in(manager, local)
    previous = (manager.directory / "accounts.json").read_bytes()
    with pytest.raises(AuthError, match="대기 시간"):
        await manager.login(profile_id=profile.id, open_browser=False, timeout_seconds=0.01)
    assert (manager.directory / "accounts.json").read_bytes() == previous


@pytest.mark.parametrize("expiry", [float("nan"), float("inf"), -1, "not-a-number"])
def test_invalid_token_expiry_is_rejected(expiry):
    with pytest.raises(AuthError, match="만료"):
        AuthManager._credentials({"expires_in": expiry, "access_token": "fixture-access", "scope": PLAN_SCOPE})


async def test_browser_reauthorization_hint_is_never_sent_to_status_callback(manager, local, monkeypatch):
    profile, _ = await sign_in(manager, local)
    retained = load_state(manager)["profiles"][0]["credentials"]["id_token"]
    actual_urls = asyncio.Queue()
    loop = asyncio.get_running_loop()

    def open_browser(url):
        loop.call_soon_threadsafe(actual_urls.put_nowait, url)
        return True

    monkeypatch.setattr("interview_copilot.chatgpt_auth.webbrowser.open", open_browser)
    notices = []

    async def approve():
        url = await actual_urls.get()
        params = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        assert params["id_token_hint"] == retained
        local.nonce = params["nonce"]
        query = {"state": params["state"], "code": "one-time-code"}
        async with httpx.AsyncClient() as client:
            await client.get(params["redirect_uri"] + "?" + urlencode(query))

    approve_task = asyncio.create_task(approve())
    try:
        again = await manager.login(profile_id=profile.id, on_url=notices.append, timeout_seconds=2)
        assert again.id == profile.id
        await approve_task
    finally:
        if not approve_task.done():
            approve_task.cancel()
    assert notices and all(retained not in message and "id_token_hint" not in message for message in notices)


async def test_logout_relogin_keeps_registration_without_forcing_repeat_consent(manager, local):
    profile, _ = await sign_in(manager, local)
    await manager.logout()
    again, params = await sign_in(manager, local, profile_id=profile.id)
    assert again.id == profile.id
    assert "prompt" not in params and "id_token_hint" not in params


async def test_jwks_unknown_kid_refreshes_published_keys(manager, local):
    profile, _ = await sign_in(manager, local)
    local.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    local.kid = "rotated-key"
    local.jwk = jwt.algorithms.RSAAlgorithm.to_jwk(local.key.public_key(), as_dict=True)
    local.jwk.update(kid=local.kid, use="sig", alg="RS256")
    again, _ = await sign_in(manager, local, profile_id=profile.id)
    assert again.id == profile.id
    assert len([r for r in local.requests if str(r.url) == local.config["jwks_uri"]]) == 2


def test_newer_store_and_insecure_file_permissions_preserve_original(tmp_path):
    manager = AuthManager(tmp_path / "auth")
    path = manager.directory / "accounts.json"
    state = load_state(manager)
    state["version"] = 2
    path.write_text(json.dumps(state))
    original = path.read_bytes()
    with pytest.raises(AuthError):
        AuthManager(manager.directory)
    assert path.read_bytes() == original
    if os.name != "nt":
        state["version"] = 1
        manager._write(state)
        path.chmod(0o644)
        with pytest.raises(AuthError, match="0600"):
            manager.profiles()


async def test_discovery_cannot_redirect_credentials_to_other_host(manager, local):
    local.config["token_endpoint"] = "https://other.example.test/token"
    with pytest.raises(AuthError, match="신뢰"):
        await manager.login(open_browser=False, timeout_seconds=0.01)
    assert len(local.requests) == 1


async def test_bind_failure_has_safe_actionable_error(manager, monkeypatch):
    async def denied(*args, **kwargs):
        raise PermissionError("unsafe-system-detail")

    monkeypatch.setattr("interview_copilot.chatgpt_auth.asyncio.start_server", denied)
    with pytest.raises(AuthError, match="127.0.0.1") as caught:
        await manager.login(open_browser=False)
    assert "unsafe-system-detail" not in str(caught.value)


async def test_browser_launch_exception_falls_back_to_url_without_token_hint(manager, local, monkeypatch):
    profile, _ = await sign_in(manager, local)
    retained = load_state(manager)["profiles"][0]["credentials"]["id_token"]

    def broken_browser(url):
        raise RuntimeError(url)

    monkeypatch.setattr("interview_copilot.chatgpt_auth.webbrowser.open", broken_browser)
    notices = []

    async def manual(url):
        notices.append(url)
        if not url.startswith("https://"):
            return
        params = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        local.nonce = params["nonce"]
        async with httpx.AsyncClient() as client:
            await client.get(params["redirect_uri"] + "?" + urlencode({"state": params["state"], "code": "one-time-code"}))

    again = await manager.login(profile_id=profile.id, on_url=manual, timeout_seconds=2)
    assert again.id == profile.id
    assert all(retained not in notice and "id_token_hint" not in notice for notice in notices)


@pytest.mark.parametrize("credentials", [{"scopes": None}, {"scopes": [1]}, {"expires_at": "tomorrow"}, {"expires_at": float("nan")}, {"access_token": ["bad"]}])
def test_malformed_saved_credentials_are_rejected_without_rewriting(tmp_path, credentials):
    manager = AuthManager(tmp_path / "auth")
    state = load_state(manager)
    state["profiles"] = [{"id": "local", "client_id": "oaiapp_local", "subject": "local", "email": "", "credentials": credentials}]
    manager._write(state)
    before = (manager.directory / "accounts.json").read_bytes()
    with pytest.raises(AuthError):
        manager.profiles()
    assert (manager.directory / "accounts.json").read_bytes() == before


async def test_distinct_processes_do_not_race_rotating_refresh(manager, local, tmp_path):
    await sign_in(manager, local)
    expire(manager)
    counter = tmp_path / "refresh-count.txt"
    # Separate OS processes share only the protected store and the OS file lock.
    # Every network call inside each worker is still a local MockTransport call.
    worker = r'''
import asyncio,json,sys,time
from pathlib import Path
import httpx
from interview_copilot.chatgpt_auth import AuthManager,DISCOVERY_URL,ISSUER,SCOPES
def handle(request):
    if str(request.url) == DISCOVERY_URL:
        return httpx.Response(200,json={"issuer":ISSUER,"authorization_endpoint":ISSUER+"/authorize","token_endpoint":ISSUER+"/token","jwks_uri":ISSUER+"/jwks"})
    if str(request.url) == ISSUER+"/token":
        with Path(sys.argv[2]).open("a") as stream: stream.write("refresh\n")
        time.sleep(0.2)
        return httpx.Response(200,json={"access_token":"process-access","refresh_token":"process-refresh","expires_in":3600,"scope":SCOPES})
    raise AssertionError("Unexpected external request")
async def main():
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        manager=AuthManager(Path(sys.argv[1]),http_client=client)
        assert await manager.access_token() == "process-access"
asyncio.run(main())
'''
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    processes = [await asyncio.create_subprocess_exec(
        sys.executable, "-c", worker, str(manager.directory), str(counter), env=env,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    ) for _ in range(2)]
    try:
        for process in processes:
            _, stderr = await asyncio.wait_for(process.communicate(), 10)
            assert process.returncode == 0, stderr.decode()
    finally:
        for process in processes:
            if process.returncode is None:
                process.kill()
                await process.wait()
    assert counter.read_text().splitlines() == ["refresh"]
