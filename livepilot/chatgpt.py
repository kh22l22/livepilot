"""ChatGPT 구독으로 쓰기 위한 로그인.

OpenAI가 오픈 소스와 개인 PC용 프로그램에 열어 둔 "Sign in with ChatGPT" 절차를 그대로 따른다.
https://developers.openai.com/siwc/token-sharing-open-source
로그인과 허락은 사용자가 브라우저에서 직접 하고, 이쪽은 127.0.0.1로 돌아오는 답만 받는다. 받은 표는 이 Windows 계정만 풀 수
있게 잠가 둔다(vault.py). 처음 로그인하면 이 PC의 LivePilot에 고유한 번호(client_id)가 나오고 다음부터는 그것을 쓴다.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import msvcrt
import secrets
import threading
import time
import uuid
import webbrowser
from collections.abc import Callable
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qsl, urlencode, urlsplit

import httpx2
import jwt

from . import config, vault
from .words import t

ISSUER = "https://auth.openai.com"
API = "https://api.openai.com/v1"
NEW = "dynamic_agent_client"  # 처음 등록할 때만 쓰는 이름
DIRECT = "chatgpt.tokens.use.direct"  # 구독을 써도 된다는 허락
SCOPE = f"openid profile email offline_access resource.invoke {DIRECT}"
SPENT = {"invalid_grant", "invalid_refresh_token", "token_expired", "refresh_token_expired", "refresh_token_invalidated",
         "refresh_token_reused"}  # 다시 로그인해야 하는 오류
EARLY = 120  # 표가 끝나기 이만큼(초) 전에 새로 받는다
AGAIN = "ChatGPT 구독에 로그인되어 있지 않습니다. '연결 설정'에서 로그인하세요."
PAGE = """<!doctype html><meta charset="utf-8"><title>LivePilot</title>
<body style="font-family:'Malgun Gothic',sans-serif;background:#111;color:#eee;display:grid;place-items:center;height:90vh">
<p style="font-size:20px">{text}</p>"""


class SignInError(Exception):
    """사용자에게 그대로 보여 줄 오류."""


# ---------------------------------------------------------------- 적어 둔 계정


def _book() -> dict:
    return vault.get("chatgpt") or {"host": f"urn:uuid:{uuid.uuid4()}", "active": "", "accounts": {}}


def accounts() -> dict[str, str]:
    """로그인해 본 계정들. 고유한 번호 → 이메일."""
    return {client: record["email"] for client, record in _book()["accounts"].items()}


def last_account() -> str:
    """마지막에 쓴 계정의 번호. 로그아웃했어도 남아 있어, 다시 로그인할 때 쓴다."""
    return _book()["active"]


def active() -> dict | None:
    book = _book()
    record = book["accounts"].get(book["active"])
    return record if record and record.get("refresh_token") and DIRECT in record["scopes"] else None


def signed_in() -> str:
    """쓰고 있는 계정의 이메일. 로그인되어 있지 않으면 빈 글."""
    record = active()
    return record["email"] or t("ChatGPT 계정") if record else ""


def _save(client: str, record: dict) -> None:
    book = _book()
    book["accounts"][client], book["active"] = record, client
    vault.put("chatgpt", book)


# ---------------------------------------------------------------- 로그인


class _Door:
    """브라우저가 돌아올 문. 이 PC 안에서만 열리고, 답을 한 번 받으면 닫는다."""

    def __init__(self) -> None:
        self.answer: dict[str, str] = {}
        door = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass  # 주소에 일회용 코드가 들어 있으므로 남기지 않는다

            def do_GET(self) -> None:
                url = urlsplit(self.path)
                if url.path != "/auth/callback":
                    self.send_error(404)
                    return
                door.answer = dict(parse_qsl(url.query))
                good = "code" in door.answer
                page = PAGE.format(text=t("로그인했습니다. 이 창은 닫으셔도 됩니다.") if good else t("로그인하지 않았습니다. 이 창은 닫으셔도 됩니다."))
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(page.encode())

        self._server = HTTPServer(("127.0.0.1", 0), Handler)
        self._server.timeout = 0.5
        self.url = f"http://127.0.0.1:{self._server.server_port}/auth/callback"

    def __enter__(self) -> "_Door":
        return self

    def __exit__(self, *_exc) -> None:
        self._server.server_close()

    def wait(self, seconds: float, given_up: threading.Event) -> dict[str, str]:
        deadline = time.monotonic() + seconds
        while not self.answer:
            if given_up.is_set() or time.monotonic() > deadline:
                raise SignInError(t("로그인을 마치지 않아 그만두었습니다."))
            self._server.handle_request()
        return self.answer


def sign_in(client: str = "", browse: Callable[[str], object] = webbrowser.open, seconds: float = 300,
            given_up: threading.Event | None = None) -> str:
    """브라우저에서 로그인을 받고 이메일을 돌려준다. `client`를 주면 전에 로그인한 그 계정으로 다시 로그인한다."""
    book = _book()
    old = book["accounts"].get(client)
    if vault.get("chatgpt") is None:
        vault.put("chatgpt", book)  # 이 PC의 번호는 처음 로그인하기 전에 정해 두고 바꾸지 않는다
    state, nonce, verifier = (secrets.token_urlsafe(48) for _ in range(3))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    with _Door() as door:
        asked = {"client_id": client if old else NEW, "ext_agent_host_id": book["host"], "response_type": "code",
                 "redirect_uri": door.url, "scope": SCOPE, "resource": API, "state": state, "nonce": nonce,
                 "code_challenge_method": "S256", "code_challenge": challenge}
        if not old:
            asked["agent_name_hint"] = "LivePilot"
        elif old.get("id_token"):
            asked["id_token_hint"] = old["id_token"]
        browse(f"{ISSUER}/api/accounts/authorize?{urlencode(asked)}")
        answer = door.wait(seconds, given_up or threading.Event())
    if answer.get("state") != state or answer.get("iss", ISSUER) != ISSUER:
        raise SignInError(t("로그인 답이 이번 요청의 것이 아니어서 받지 않았습니다. 다시 로그인하세요."))
    if "code" not in answer:
        raise SignInError(t("ChatGPT에서 허락하지 않으셔서 로그인하지 않았습니다.") if answer.get("error") == "access_denied" else
                          t("로그인하지 못했습니다: {}", answer.get("error", t("알 수 없는 오류"))))
    issued = answer.get("client_id") or (client if old else "")
    if not issued or issued == NEW or old and issued != client:
        raise SignInError(t("이 PC의 등록 번호를 받지 못했습니다. 다시 로그인하세요."))
    tokens = _exchange(grant_type="authorization_code", client_id=issued, code=answer["code"], code_verifier=verifier,
                       redirect_uri=door.url)
    who = _identity(tokens["id_token"], issued, nonce)
    if old and who["sub"] != old["subject"]:
        raise SignInError(t("고르신 것과 다른 계정으로 로그인하셨습니다."))
    record = {"email": who.get("email", ""), "subject": who["sub"], "client_id": issued, "id_token": tokens["id_token"]}
    _save(issued, record | _kept(tokens, tokens.get("scope") or answer.get("scope", "")))
    if DIRECT not in active_scopes():
        raise SignInError(t("로그인은 했지만 구독을 쓰는 것은 허락하지 않으셨습니다. 다시 로그인해 허락하거나 API 키로 연결하세요."))
    return signed_in()


def active_scopes() -> list[str]:
    book = _book()
    return book["accounts"].get(book["active"], {}).get("scopes", [])


def _kept(tokens: dict, scope: str) -> dict:
    return {"access_token": tokens["access_token"], "refresh_token": tokens.get("refresh_token", ""),
            "expires_at": time.time() + float(tokens.get("expires_in", 3600)), "scopes": scope.split()}


def _identity(token: str, client: str, nonce: str) -> dict:
    """신분증의 서명과 발급한 곳, 받는 이, 기한, 이번 요청의 표시를 모두 확인한다."""
    try:
        keys = jwt.PyJWKClient(_places()["jwks_uri"], timeout=15)
        who = jwt.decode(token, keys.get_signing_key_from_jwt(token).key, algorithms=["RS256"], audience=client,
                         issuer=ISSUER, leeway=60, options={"require": ["exp", "iat", "sub", "aud", "iss"]})
    except jwt.PyJWTError as error:
        raise SignInError(t("로그인 답을 확인하지 못했습니다: {}", type(error).__name__)) from None
    if who.get("nonce") != nonce:
        raise SignInError(t("로그인 답이 이번 요청의 것이 아니어서 받지 않았습니다. 다시 로그인하세요."))
    return who


def _places() -> dict:
    return httpx2.get(f"{ISSUER}/.well-known/openid-configuration", timeout=15).raise_for_status().json()


def _exchange(**form: str) -> dict:
    answer = httpx2.post(f"{ISSUER}/api/accounts/oauth/token", data=form | {"resource": API}, timeout=30)
    if answer.status_code < 400:
        return answer.json()
    try:
        error = answer.json().get("error")
        code = error.get("code") if isinstance(error, dict) else error
    except (ValueError, AttributeError):
        code = None
    if code in SPENT:
        raise SignInError(t(AGAIN))
    raise SignInError(t("ChatGPT 로그인 서버가 답하지 않습니다({}). 잠시 뒤에 다시 시도하세요.", code or answer.status_code))


# ---------------------------------------------------------------- 쓰기


@contextmanager
def _alone():
    """표를 새로 받으면 앞의 표는 못 쓰게 되므로, LivePilot이 둘 떠 있어도 한 번에 하나만 받는다."""
    with open(config.HOME / "keys.lock", "a+b") as file:
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_LOCK, 1)
        try:
            yield
        finally:
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)


def fresh_token() -> str:
    """지금 쓸 수 있는 접근 표. 곧 끝나면 새로 받는다."""
    record = active()
    if record is None:
        raise SignInError(t(AGAIN))
    if record["expires_at"] - time.time() > EARLY:
        return record["access_token"]
    with _alone():
        record = active()  # 기다리는 동안 다른 LivePilot이 받아 두었을 수 있다
        if record is None:
            raise SignInError(t(AGAIN))
        if record["expires_at"] - time.time() <= EARLY:
            client = record["client_id"]
            try:
                tokens = _exchange(grant_type="refresh_token", client_id=client, refresh_token=record["refresh_token"])
            except SignInError as error:
                if str(error) == t(AGAIN):
                    _save(client, record | {"access_token": "", "refresh_token": "", "expires_at": 0})
                raise
            kept = _kept(tokens, tokens.get("scope") or " ".join(record["scopes"]))
            record = record | kept | {"refresh_token": kept["refresh_token"] or record["refresh_token"]}
            _save(client, record)
        return record["access_token"]


async def token() -> str:
    return await asyncio.to_thread(fresh_token)


def use(client: str) -> bool:
    """전에 로그인한 계정으로 바꾼다. 다시 로그인해야 하면 거짓."""
    book = _book()
    book["active"] = client
    vault.put("chatgpt", book)
    return active() is not None


def sign_out() -> bool:
    """이 PC에서 로그아웃한다. OpenAI에도 끊었다고 알렸으면 참."""
    book = _book()
    record = book["accounts"].get(book["active"])
    if record is None:
        return True
    told = False
    for wait in (0, 1, 3):
        time.sleep(wait)
        try:
            answer = httpx2.post(_places()["revocation_endpoint"], timeout=15, data={
                "token": record["refresh_token"], "token_type_hint": "refresh_token", "client_id": record["client_id"]})
            told = answer.status_code == 200
            if answer.status_code < 500:
                break
        except httpx2.HTTPError:
            continue
    _save(record["client_id"], record | {"access_token": "", "refresh_token": "", "id_token": "", "expires_at": 0})
    return told


def models() -> list[tuple[str, str]]:
    """이 계정으로 쓸 수 있는 모델의 이름과 보여 줄 이름."""
    answer = httpx2.get(f"{API}/models", headers={"Authorization": f"Bearer {fresh_token()}"}, timeout=20).raise_for_status()
    return [(each["slug"], each.get("display_name") or each["slug"]) for each in answer.json().get("models", [])
            if each.get("visibility") == "list"]
