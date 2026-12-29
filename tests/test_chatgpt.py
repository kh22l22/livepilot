"""ChatGPT 구독 로그인. OpenAI의 로그인 서버와 브라우저만 가짜다."""

from __future__ import annotations

import base64
import hashlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit

import httpx2
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from conftest import until
from fake_claude import say, script
from fake_model import FakeModel
from livepilot import chatgpt, config, vault

PRIVATE = rsa.generate_private_key(public_exponent=65537, key_size=2048)
WRONG = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class FakeOpenAI:
    """로그인 서버와, 사용자를 대신해 허락하는 브라우저."""

    def __init__(self):
        self.asked: list[dict] = []  # 브라우저로 연 주소에 담긴 것
        self.posts: list[tuple[str, dict]] = []
        self.answer: dict = {}  # 브라우저가 돌아올 때 바꿔 넣을 것
        self.claims: dict = {}  # 신분증에 바꿔 넣을 것
        self.signer, self.scope, self.lasts = PRIVATE, chatgpt.SCOPE, 3600
        self.refuse: tuple[int, dict] | None = None
        self.count = 0
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def _send(self, body: dict, status: int = 200) -> None:
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:
                if self.path == "/jwks":
                    key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(PRIVATE.public_key()))
                    self._send({"keys": [key | {"kid": "k", "use": "sig", "alg": "RS256"}]})
                elif self.path == "/models":
                    self._send({"models": [{"slug": "gpt-6.1-terra", "display_name": "Terra", "visibility": "list"},
                                           {"slug": "secret", "visibility": "hide"}]})
                else:
                    self._send({"jwks_uri": fake.url + "/jwks", "revocation_endpoint": fake.url + "/revoke"})

            def do_POST(self) -> None:
                form = dict(parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode()))
                fake.posts.append((self.path, form))
                if self.path == "/revoke":
                    return self._send({})
                if fake.refuse:
                    return self._send(fake.refuse[1], fake.refuse[0])
                self._send(fake.tokens(form))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def tokens(self, form: dict) -> dict:
        self.count += 1
        fresh = {"access_token": f"access{self.count}", "refresh_token": f"refresh{self.count}", "expires_in": self.lasts,
                 "scope": self.scope}
        if form["grant_type"] == "authorization_code":
            asked = self.asked[-1]
            digest = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode()
            assert digest == asked["code_challenge"] and form["redirect_uri"] == asked["redirect_uri"]
            claims = {"iss": self.url, "aud": form["client_id"], "sub": "user1", "email": "a@example.com",
                      "nonce": asked["nonce"], "iat": time.time(), "exp": time.time() + 600} | self.claims
            fresh["id_token"] = jwt.encode(claims, self.signer, "RS256", headers={"kid": "k"})
        return fresh

    def browse(self, url: str) -> None:
        asked = {name: values[0] for name, values in parse_qs(urlsplit(url).query).items()}
        self.asked.append(asked)
        back = {"code": "one-time", "state": asked["state"], "client_id": "oaiapp_1"} | self.answer
        back = {name: value for name, value in back.items() if value is not None}
        threading.Thread(target=lambda: httpx2.get(f"{asked['redirect_uri']}?{urlencode(back)}")).start()


@pytest.fixture
def openai(monkeypatch, tmp_path):
    fake = FakeOpenAI()
    monkeypatch.setattr(config, "HOME", tmp_path)
    monkeypatch.setattr(chatgpt, "ISSUER", fake.url)
    monkeypatch.setattr(chatgpt, "API", fake.url)
    yield fake
    fake.server.shutdown()
    fake.server.server_close()


def test_first_sign_in_registers_this_computer(openai):
    assert chatgpt.signed_in() == ""
    assert chatgpt.sign_in(browse=openai.browse) == "a@example.com" == chatgpt.signed_in()
    asked = openai.asked[0]
    assert asked["client_id"] == chatgpt.NEW and asked["agent_name_hint"] == "LivePilot"
    assert asked["ext_agent_host_id"].startswith("urn:uuid:") and chatgpt.DIRECT in asked["scope"]
    assert asked["redirect_uri"].startswith("http://127.0.0.1:") and asked["redirect_uri"].endswith("/auth/callback")
    assert openai.posts[0][1]["client_id"] == "oaiapp_1"
    assert chatgpt.fresh_token() == "access1" and chatgpt.models() == [("gpt-6.1-terra", "Terra")]
    assert b"access1" not in (config.HOME / "keys.bin").read_bytes()


def test_signing_in_again_reuses_the_registration(openai):
    chatgpt.sign_in(browse=openai.browse)
    openai.answer = {"client_id": None}  # 다시 로그인할 때는 번호를 돌려주지 않을 수 있다
    chatgpt.sign_in("oaiapp_1", openai.browse)
    first, again = openai.asked
    assert again["client_id"] == "oaiapp_1" and "agent_name_hint" not in again and again["id_token_hint"]
    assert again["ext_agent_host_id"] == first["ext_agent_host_id"] and again["state"] != first["state"]


@pytest.mark.parametrize("answer, claims, words", [
    ({"code": None, "error": "access_denied"}, {}, "허락하지 않으셔서"),
    ({"state": "남의 것"}, {}, "이번 요청의 것이 아니"),
    ({"client_id": None}, {}, "등록 번호"),
    ({}, {"nonce": "다른 것"}, "이번 요청의 것이 아니"),
    ({}, {"aud": "oaiapp_2"}, "확인하지 못했습니다"),
    ({}, {"exp": 1000}, "확인하지 못했습니다"),
    ({}, {"iss": "https://evil.example"}, "확인하지 못했습니다"),
])
def test_doubtful_answers_are_turned_away(openai, answer, claims, words):
    openai.answer, openai.claims = answer, claims
    with pytest.raises(chatgpt.SignInError, match=words):
        chatgpt.sign_in(browse=openai.browse)
    assert chatgpt.signed_in() == ""


def test_a_forged_signature_is_turned_away(openai):
    openai.signer = WRONG
    with pytest.raises(chatgpt.SignInError, match="확인하지 못했습니다"):
        chatgpt.sign_in(browse=openai.browse)
    assert chatgpt.signed_in() == ""


def test_the_plan_must_be_allowed_too(openai):
    openai.scope = "openid profile email"
    with pytest.raises(chatgpt.SignInError, match="구독을 쓰는 것은 허락하지"):
        chatgpt.sign_in(browse=openai.browse)
    assert chatgpt.signed_in() == ""


def test_giving_up_closes_the_door(openai):
    gone = threading.Event()
    gone.set()
    with pytest.raises(chatgpt.SignInError, match="그만두었습니다"):
        chatgpt.sign_in(browse=lambda url: None, given_up=gone)


def test_an_old_token_is_renewed_once(openai):
    openai.lasts = 60
    chatgpt.sign_in(browse=openai.browse)
    openai.lasts = 3600
    got = []
    threads = [threading.Thread(target=lambda: got.append(chatgpt.fresh_token())) for _ in range(4)]
    [thread.start() for thread in threads]
    [thread.join() for thread in threads]
    renewed = [form for _, form in openai.posts if form.get("grant_type") == "refresh_token"]
    assert got == ["access2"] * 4 and len(renewed) == 1
    assert renewed[0]["refresh_token"] == "refresh1" and renewed[0]["client_id"] == "oaiapp_1"
    assert vault.get("chatgpt")["accounts"]["oaiapp_1"]["refresh_token"] == "refresh2"


def test_a_dead_session_asks_to_sign_in_but_a_sick_server_does_not(openai):
    openai.lasts = 1
    chatgpt.sign_in(browse=openai.browse)
    openai.refuse = 503, {}
    with pytest.raises(chatgpt.SignInError, match="답하지 않습니다"):
        chatgpt.fresh_token()
    assert chatgpt.signed_in()
    openai.refuse = 400, {"error": "invalid_grant"}
    with pytest.raises(chatgpt.SignInError, match="로그인되어 있지 않습니다"):
        chatgpt.fresh_token()
    assert chatgpt.signed_in() == "" and chatgpt.accounts() == {"oaiapp_1": "a@example.com"}  # 다시 로그인할 수 있다


def test_signing_out_tells_the_server_and_forgets(openai):
    chatgpt.sign_in(browse=openai.browse)
    assert chatgpt.sign_out() and chatgpt.signed_in() == ""
    path, form = openai.posts[-1]
    assert path == "/revoke" and form["token"] == "refresh1"
    assert not vault.get("chatgpt")["accounts"]["oaiapp_1"]["id_token"]


def test_two_accounts(openai):
    chatgpt.sign_in(browse=openai.browse)
    openai.answer, openai.claims = {"client_id": "oaiapp_2"}, {"sub": "user2", "email": "b@example.com"}
    assert chatgpt.sign_in(browse=openai.browse) == "b@example.com" and len(chatgpt.accounts()) == 2
    assert chatgpt.use("oaiapp_1") and chatgpt.signed_in() == "a@example.com"
    with pytest.raises(chatgpt.SignInError, match="다른 계정"):
        chatgpt.sign_in("oaiapp_1", browse=lambda url: (openai.answer.update(client_id="oaiapp_1"), openai.browse(url)))


def test_the_plan_runs_a_task_and_tells_about_its_limit(openai, start):
    server = FakeModel(script([say("했습니다.")]))
    agent, events = start(server, tier="terra", account="plan")
    agent.submit("해 줘")
    assert "로그인되어 있지 않습니다" in events.wait("error")["text"] and events.wait("signin")["provider"] == "chatgpt"
    chatgpt.sign_in(browse=openai.browse)
    until(lambda: agent.state == "idle")
    agent.submit("이제 해 줘")
    events.wait("done")
    assert server.headers[0]["Authorization"] == "Bearer access1" and events.of("cost")[0]["spent"] is None
    until(lambda: agent.state == "idle")
    server.fail_with = [(429, {"error": {"code": "subscription_sharing_usage_limit_exceeded", "message": "limit"}})]
    agent.submit("또 해 줘")
    assert "한도에 도달" in events.wait("error", 2)["text"] and events.wait("limit")["url"].startswith("https://chatgpt.com/")
    assert len(server.requests) == 2 and not server.rejected  # 한도에 걸리면 되풀이해 묻지 않는다
