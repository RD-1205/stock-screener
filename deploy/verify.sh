#!/bin/sh
# Live-site checks. Usage: [HEALTH_TOKEN=...] ./verify.sh example.com
# Prints PASS/FAIL per line; exit 1 if anything failed.
D="${1:?usage: verify.sh <domain>}"
D="${D#https://}"; D="${D%/}"
FAILS=0
pass() { echo "PASS  $1"; }
fail() { echo "FAIL  $1"; FAILS=$((FAILS+1)); }
check() { if [ "$2" = 0 ]; then pass "$1"; else fail "$1"; fi; }
code() { curl -s -o /dev/null -w '%{http_code}' --max-time 20 "$@"; }

loc=$(curl -s -o /dev/null -w '%{http_code} %{redirect_url}' --max-time 20 "http://$D/")
case "$loc" in 301*https://*|302*https://*|307*https://*|308*https://*) pass "http redirects to https";; *) fail "http redirects to https ($loc)";; esac

[ "$(code "https://$D/")" = 200 ]; check "HTTPS works (200 on /)" $?

# an old TLS version must be refused
if curl -s -o /dev/null --max-time 20 --tlsv1.1 --tls-max 1.1 "https://$D/" 2>/dev/null; then fail "TLS 1.1 is refused (it connected)"; else pass "TLS 1.1 is refused (TLS >= 1.2 only)"; fi

H=$(curl -sI --max-time 20 "https://$D/")
has() { echo "$H" | grep -qi "^$1:"; }
has strict-transport-security; check "header Strict-Transport-Security" $?
has content-security-policy;   check "header Content-Security-Policy" $?
has x-content-type-options;    check "header X-Content-Type-Options" $?
{ has x-frame-options || echo "$H" | grep -i '^content-security-policy:' | grep -qi 'frame-ancestors'; }; check "frame protection (X-Frame-Options or frame-ancestors)" $?
has referrer-policy;           check "header Referrer-Policy" $?
echo "$H" | grep -qi '^server:.*uvicorn'; [ $? -ne 0 ]; check "no 'Server: uvicorn' header" $?

[ "$(code "https://$D/api/docs")" = 404 ];   check "/api/docs is 404" $?
[ "$(code "https://$D/api/screen")" = 404 ]; check "/api/screen is 404" $?
[ "$(code "https://$D/healthz")" = 200 ];    check "/healthz is 200" $?
[ "$(code "https://$D/healthz/data")" = 404 ]; check "/healthz/data without token is 404" $?
if [ -n "${HEALTH_TOKEN:-}" ]; then
  body=$(curl -s --max-time 20 -H "X-Health-Token: $HEALTH_TOKEN" "https://$D/healthz/data")
  case "$body" in ALL_OK*) pass "/healthz/data reports ALL_OK";; *) fail "/healthz/data reports ALL_OK (got: $(echo "$body" | cut -c1-120))";; esac
else
  echo "SKIP  /healthz/data with token (set HEALTH_TOKEN to check)"
fi

echo
echo "Manual checks:"
echo "  SSL Labs           https://www.ssllabs.com/ssltest/analyze.html?d=$D"
echo "  securityheaders    https://securityheaders.com/?q=https://$D"
echo "  Mozilla Observatory https://observatory.mozilla.org/analyze/$D"
[ "$FAILS" = 0 ] && { echo "ALL PASS"; exit 0; }
echo "$FAILS FAILED"; exit 1
