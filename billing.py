"""Payments: Pro subscriptions through Stripe (docs/business.md). A small HTTP service:

  POST /api/checkout   {"plan": "monthly"}  signed-in user -> {"url": Stripe Checkout page}
  POST /api/portal     {}                            subscriber -> {"url": Stripe's page to change card / cancel}
  POST /api/webhook    from Stripe                   keeps users/{uid}.paidUntil in step with the subscription

  python billing.py [port]          (Cloud Run sets $PORT; deploy/deploy.sh deploys it as surf-billing)

Stripe holds the truth about who pays; this service only copies the end of the paid period (plus a
couple of days' grace) onto the account as `paidUntil`, which the Storage rules check, like `proUntil`
for earned Pro. Card details never touch this code or the site: Checkout and the portal are Stripe's pages.

Settings (environment): STRIPE_SECRET_KEY, STRIPE_WEBHOOK_SECRET, SITE_URL (where Checkout returns to),
ALLOW_ORIGINS (other sites allowed to call it, comma separated: the emulator site), GOOGLE_CLOUD_PROJECT.
STRIPE_API_BASE points it at stripe-mock for offline tests. With FIREBASE_AUTH_EMULATOR_HOST set it trusts
the Auth emulator's unsigned tokens (local only: that variable is never set in the cloud).
The prices are found by lookup key (kelpcowboy_monthly_200): python billing_setup.py creates them.
"""
import base64, json, os, sys, time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import stripe

PRICES = {"monthly": "kelpcowboy_monthly_200"}
LAUNCH_END = datetime(2027, 1, 16, 8, tzinfo=timezone.utc)
GRACE = timedelta(days=2)                 # a failed renewal gets retried for a few days: keep Pro meanwhile
ACTIVE = ("active", "trialing", "past_due")
PROJECT = os.environ.get("GOOGLE_CLOUD_PROJECT", "")
SITE_URL = os.environ.get("SITE_URL", "").rstrip("/")
ORIGINS = {o.strip().rstrip("/") for o in os.environ.get("ALLOW_ORIGINS", "").split(",") if o.strip()}
EMULATED_AUTH = bool(os.environ.get("FIREBASE_AUTH_EMULATOR_HOST"))

stripe.api_key = os.environ.get("STRIPE_SECRET_KEY", "")
if os.environ.get("STRIPE_API_BASE"):
    stripe.api_base = os.environ["STRIPE_API_BASE"]

class Fail(Exception):
    def __init__(self, status, msg):
        super().__init__(msg); self.status = status

_db = None
def db():
    global _db
    if _db is None:
        from google.cloud import firestore
        _db = firestore.Client(project=PROJECT or None)
    return _db

# ---------- who is asking ----------
def signed_in_user(header):
    """(uid, email) from the Firebase sign-in token in an `Authorization: Bearer <token>` header."""
    token = (header or "").removeprefix("Bearer ").strip()
    if not token:
        raise Fail(401, "sign in first")
    if EMULATED_AUTH:                    # the Auth emulator's tokens aren't signed
        part = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    else:
        from google.oauth2 import id_token
        from google.auth.transport import requests as greq
        try:
            claims = id_token.verify_firebase_token(token, greq.Request(), audience=PROJECT)
        except Exception as e:
            raise Fail(401, f"sign-in expired, reload the page ({e.__class__.__name__})")
    uid = claims.get("user_id") or claims.get("sub")
    if not uid:
        raise Fail(401, "sign in first")
    return uid, claims.get("email")

_prices = {}
def price_id(plan):
    if plan not in PRICES:
        raise Fail(400, "unknown plan")
    if plan not in _prices:
        found = stripe.Price.list(lookup_keys=[PRICES[plan]], active=True, limit=1).data
        if not found:
            raise Fail(500, f"no Stripe price with lookup key {PRICES[plan]}: run python billing_setup.py")
        _prices[plan] = found[0].id
    return _prices[plan]

def site(origin):
    return origin if origin in ORIGINS else SITE_URL

# ---------- the three endpoints ----------
def checkout(uid, email, body, origin):
    # Midnight Pacific on January 16. Keep in sync with web/js/account.js and firebase/storage.rules.
    now = datetime.now(timezone.utc)
    if LAUNCH_END - timedelta(hours=49) <= now < LAUNCH_END:
        raise Fail(409, "New subscriptions reopen January 16. Until then, access is free.")
    ref = db().document(f"users/{uid}")
    user = (ref.get().to_dict() or {})
    if user.get("paidUntil") and user["paidUntil"] > now and (user.get("billing") or {}).get("status") in ACTIVE:
        raise Fail(409, "you already have a subscription: manage it from your account page")
    base = site(origin)
    sub = {"metadata": {"uid": uid}}
    if now < LAUNCH_END:
        sub["trial_end"] = int(LAUNCH_END.timestamp())
    params = dict(mode="subscription", payment_method_collection="always", payment_method_types=["card"], line_items=[{"price": price_id(body.get("plan")), "quantity": 1}],
                  client_reference_id=uid, metadata={"uid": uid}, subscription_data=sub,
                  success_url=f"{base}/account.html?checkout=done", cancel_url=f"{base}/account.html?checkout=cancel")
    if user.get("stripeCustomer"):
        params["customer"] = user["stripeCustomer"]
    elif email:
        params["customer_email"] = email
    return {"url": stripe.checkout.Session.create(**params).url}

_portal = []
def portal_config():
    """KelpCowboy's own portal settings (billing_setup.py tags them app=kelpcowboy), never the Stripe account's
    default, which may belong to another business sharing the account."""
    if not _portal:
        found = [c.id for c in stripe.billing_portal.Configuration.list(active=True, limit=100).auto_paging_iter()
                 if (c.metadata.to_dict() if c.metadata else {}).get("app") == "kelpcowboy"]
        if not found:
            raise Fail(500, "no KelpCowboy portal settings in Stripe: run python billing_setup.py")
        _portal.append(found[0])
    return _portal[0]

def portal(uid, origin):
    user = db().document(f"users/{uid}").get().to_dict() or {}
    if not user.get("stripeCustomer"):
        raise Fail(404, "no subscription on this account")
    s = stripe.billing_portal.Session.create(customer=user["stripeCustomer"], configuration=portal_config(),
                                             return_url=f"{site(origin)}/account.html")
    return {"url": s.url}

def period_end(sub):
    """End of the period paid for (newer Stripe API versions keep it on the subscription's items)."""
    ends = [sub.get("current_period_end"), sub.get("trial_end")] + \
           [i.get("current_period_end") for i in (sub.get("items") or {}).get("data", [])]
    ends = [e for e in ends if e]
    return datetime.fromtimestamp(max(ends), timezone.utc) if ends else None

def user_for(customer):
    q = db().collection("users").where("stripeCustomer", "==", customer).limit(1).get()
    return q[0].id if q else None

def webhook(payload, signature):
    secret = os.environ.get("STRIPE_WEBHOOK_SECRET", "")
    try:
        stripe.WebhookSignature.verify_header(payload.decode(), signature or "", secret, tolerance=300)
    except Exception:
        raise Fail(400, "bad signature")
    event = json.loads(payload)
    kind, o = event["type"], event["data"]["object"]
    if kind == "checkout.session.completed":
        uid = o.get("client_reference_id")
        if uid and o.get("customer"):
            db().document(f"users/{uid}").set({"stripeCustomer": o["customer"]}, merge=True)
        return {"ok": True}
    if not kind.startswith("customer.subscription."):
        return {"ok": True, "ignored": kind}
    uid = (o.get("metadata") or {}).get("uid") or user_for(o.get("customer"))
    if not uid:
        print(f"webhook: {kind} for {o.get('customer')}: no account")
        return {"ok": True, "ignored": "no account"}
    ref = db().document(f"users/{uid}")
    user = ref.get().to_dict() or {}
    if not user:
        return {"ok": True, "ignored": "no account"}
    if (user.get("billing") or {}).get("event", 0) > event["created"]:   # Stripe doesn't promise order
        return {"ok": True, "ignored": "older event"}
    end, now = period_end(o), datetime.now(timezone.utc)
    paying = o.get("status") in ACTIVE and kind != "customer.subscription.deleted" and end
    item = ((o.get("items") or {}).get("data") or [{}])[0]
    ref.set({"stripeCustomer": o.get("customer"),
             "paidUntil": end + GRACE if paying else now,
             "billing": {"status": "canceled" if kind == "customer.subscription.deleted" else o.get("status"),
                         "interval": ((item.get("price") or {}).get("recurring") or {}).get("interval"),
                         "cancelAtPeriodEnd": bool(o.get("cancel_at_period_end")),
                         "periodEnd": end, "event": event["created"]}}, merge=True)
    print(f"webhook: {kind} {uid} {o.get('status')} until {end}")
    return {"ok": True}

# ---------- HTTP ----------
class Handler(BaseHTTPRequestHandler):
    def _cors(self):
        o = (self.headers.get("Origin") or "").rstrip("/")
        if o in ORIGINS:
            self.send_header("Access-Control-Allow-Origin", o)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
            self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")

    def _send(self, status, obj):
        b = json.dumps(obj).encode()
        self.send_response(status)
        self._cors()
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_OPTIONS(self):
        self.send_response(204); self._cors(); self.end_headers()

    def do_GET(self):
        self._send(200 if self.path == "/api/health" else 404, {"ok": self.path == "/api/health"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(min(n, 1 << 20))
        origin = (self.headers.get("Origin") or "").rstrip("/")
        try:
            if self.path == "/api/webhook":
                return self._send(200, webhook(raw, self.headers.get("Stripe-Signature")))
            body = json.loads(raw or b"{}")
            uid, email = signed_in_user(self.headers.get("Authorization"))
            if self.path == "/api/checkout":
                return self._send(200, checkout(uid, email, body, origin))
            if self.path == "/api/portal":
                return self._send(200, portal(uid, origin))
            self._send(404, {"error": "not found"})
        except Fail as e:
            self._send(e.status, {"error": str(e)})
        except stripe.StripeError as e:
            print(f"stripe error: {e}", file=sys.stderr)
            self._send(502, {"error": "the payment service had a problem, try again in a minute"})
        except Exception as e:
            print(f"error: {e!r}", file=sys.stderr)
            self._send(500, {"error": "something went wrong"})

    def log_message(self, fmt, *args):
        print(f"{self.command} {self.path} -> {args[1] if len(args) > 1 else ''}")

if __name__ == "__main__":
    port = int(os.environ.get("PORT") or (sys.argv[1] if len(sys.argv) > 1 else 8090))
    if not stripe.api_key:
        sys.exit("set STRIPE_SECRET_KEY (a test key sk_test_... for local use)")
    print(f"billing on :{port}" + (" (Auth emulator tokens)" if EMULATED_AUTH else "") + (f" (Stripe at {stripe.api_base})" if os.environ.get("STRIPE_API_BASE") else ""))
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
