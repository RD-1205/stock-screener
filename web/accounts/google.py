"""Sign in with Google: OpenID Connect authorization-code flow with PKCE.

  GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET   from a Google Cloud OAuth client
                                           (redirect URI: SITE_URL/account/google/callback)

The browser leaves with a random `state`, `nonce` and PKCE challenge; their
values ride in a short-lived signed cookie, and the callback only accepts a
reply that matches all three. The ID token's signature is checked against
Google's published keys, plus issuer, audience, expiry and nonce, before any
account is touched.
"""

import base64
import hashlib
import os
import secrets
import time
from urllib.parse import urlencode

import httpx
from joserfc import jwt
from joserfc.jwk import KeySet
from itsdangerous import BadSignature, URLSafeTimedSerializer

DISCOVERY = "https://accounts.google.com/.well-known/openid-configuration"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")
FLOW_COOKIE = "g_flow"
FLOW_TTL = 600
_cache = {}


class GoogleError(Exception):
    pass


def configured():
    return bool(os.environ.get("GOOGLE_CLIENT_ID") and os.environ.get("GOOGLE_CLIENT_SECRET"))


def _serializer():
    secret = os.environ.get("SESSION_SECRET") or os.environ.get("SCREENER_IMG_KEY")
    if not secret:
        secret = _cache.setdefault("dev_secret", secrets.token_urlsafe(32))   # dev: per process
    return URLSafeTimedSerializer(secret, salt="google-oidc")


def _get_json(url, ttl=3600):
    hit = _cache.get(url)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    r = httpx.get(url, timeout=10)
    r.raise_for_status()
    data = r.json()
    _cache[url] = (time.time(), data)
    return data


def redirect_uri(site_url):
    return site_url.rstrip("/") + "/account/google/callback"


def start(site_url, next_path):
    """(url to send the browser to, signed value for the flow cookie)."""
    conf = _get_json(DISCOVERY)
    state, nonce, verifier = (secrets.token_urlsafe(24), secrets.token_urlsafe(24),
                              secrets.token_urlsafe(48))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    url = conf["authorization_endpoint"] + "?" + urlencode({
        "client_id": os.environ["GOOGLE_CLIENT_ID"], "response_type": "code",
        "scope": "openid email profile", "redirect_uri": redirect_uri(site_url),
        "state": state, "nonce": nonce, "code_challenge": challenge,
        "code_challenge_method": "S256", "prompt": "select_account"})
    flow = _serializer().dumps({"state": state, "nonce": nonce, "verifier": verifier, "next": next_path})
    return url, flow


def finish(site_url, flow_cookie, state, code):
    """Verified claims {sub, email, email_verified, name}, or raise GoogleError."""
    try:
        flow = _serializer().loads(flow_cookie or "", max_age=FLOW_TTL)
    except BadSignature:
        raise GoogleError("Sign-in took too long or was started elsewhere. Try again.") from None
    if not state or not secrets.compare_digest(state, flow["state"]) or not code:
        raise GoogleError("Google's reply didn't match this sign-in. Try again.")
    conf = _get_json(DISCOVERY)
    r = httpx.post(conf["token_endpoint"], timeout=10, data={
        "grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri(site_url),
        "client_id": os.environ["GOOGLE_CLIENT_ID"],
        "client_secret": os.environ["GOOGLE_CLIENT_SECRET"], "code_verifier": flow["verifier"]})
    if r.status_code != 200:
        raise GoogleError("Google didn't accept the sign-in. Try again.")
    id_token = r.json().get("id_token")
    keys = KeySet.import_key_set(_get_json(conf["jwks_uri"]))
    try:
        token = jwt.decode(id_token or "", keys, algorithms=["RS256"])
        jwt.JWTClaimsRegistry(
            leeway=60,
            iss={"essential": True, "values": list(ISSUERS)},
            aud={"essential": True, "value": os.environ["GOOGLE_CLIENT_ID"]},
            exp={"essential": True}, sub={"essential": True},
        ).validate(token.claims)
        claims = token.claims
    except Exception:                                   # noqa: BLE001  any bad token
        raise GoogleError("Google's sign-in token didn't check out. Try again.") from None
    if not secrets.compare_digest(str(claims.get("nonce", "")), flow["nonce"]):
        raise GoogleError("Google's reply didn't match this sign-in. Try again.")
    return {"sub": claims["sub"], "email": claims.get("email", ""),
            "email_verified": claims.get("email_verified") is True, "name": claims.get("name", ""),
            "next": flow.get("next") or "/"}
