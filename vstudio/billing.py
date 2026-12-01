"""The paywall: customers subscribe monthly through Stripe Checkout after a small free trial.

    ./studio billing setup --price 9.99     sign in with your Stripe secret key (asked, never echoed); makes the
                                            monthly price and the webhook for you, saves them in studio.toml
    ./studio billing status                 test or live, the price, who's subscribed
    ./studio billing off                    remove the keys (customers keep their trial, nobody can subscribe)
    ./studio users free <name>              no paywall for this customer · ./studio users paywall <name> undoes it

Who pays: only customers (public sign-ups). Team accounts never see the paywall, and nor does anyone you made free.
A customer can render while their subscription is active (or Stripe is still retrying a failed payment), or while
they have free-trial renders left. Stripe tells this Mac about payments through the webhook at
https://<your address>/api/stripe/webhook; each message is checked against its signature (and replays are
ignored), so nobody can mark themselves as paid.

Start with a test key (sk_test_…, card 4242 4242 4242 4242), check the whole loop, then run setup again with the
live key: the same command, a new price and webhook in live mode.
"""
import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.stripe.com/v1"
TRIAL_RENDERS = 2
OK_STATES = {"active", "trialing", "past_due"}              # past_due: Stripe is retrying the card, keep them going
EVENTS = ["checkout.session.completed", "customer.subscription.created", "customer.subscription.updated",
          "customer.subscription.deleted"]
TOLERANCE = 300


class BillingError(ValueError):
    pass


def settings(root):
    from .llm import section
    b = section(root, "billing")
    trial = b.get("trial_renders")
    return {"secret": str(b.get("stripe_secret") or ""), "webhook_secret": str(b.get("webhook_secret") or ""),
            "price": str(b.get("price_id") or ""), "label": str(b.get("price_label") or ""),
            "webhook_id": str(b.get("webhook_id") or ""),
            "trial": TRIAL_RENDERS if trial is None else max(0, int(trial))}


def enabled(cfg):
    return bool(cfg["secret"] and cfg["price"] and cfg["webhook_secret"])


def mode(cfg):
    return "live" if cfg["secret"].startswith(("sk_live_", "rk_live_")) else "test" if cfg["secret"] else ""


# ── who may render
def access(root, user, rec=None, cfg=None):
    """{ok, why, trial_left, plan, label, can_subscribe} for one signed-in user."""
    cfg = cfg or settings(root)
    if not user or user.get("role") != "customer":
        return {"ok": True, "why": "team", "paywall": False}
    rec = rec or {}
    plan = (rec.get("billing") or {}).get("status", "")
    left = max(0, cfg["trial"] - int(rec.get("renders", 0)))
    base = {"paywall": True, "plan": plan, "trial_left": left, "trial": cfg["trial"], "label": cfg["label"],
            "can_subscribe": enabled(cfg), "mode": mode(cfg), "manage": bool((rec.get("billing") or {}).get("customer"))}
    if rec.get("free"):
        return base | {"ok": True, "why": "free", "paywall": False}
    if plan in OK_STATES:
        return base | {"ok": True, "why": "subscribed"}
    if left > 0:
        return base | {"ok": True, "why": "trial"}
    return base | {"ok": False, "why": "subscribe" if enabled(cfg) else "closed"}


def paywall_message(a):
    if a["why"] == "closed":
        return "your free renders are used up, and subscriptions aren't open yet: check back soon"
    if a.get("plan") in ("canceled", "unpaid", "incomplete_expired"):
        return "your subscription has ended: subscribe again to keep rendering"
    return f"your {a['trial']} free renders are used up: subscribe to keep going"


# ── Stripe API (no SDK: form-encoded HTTPS)
def _form(d, prefix=""):
    out = []
    for k, v in d.items():
        key = f"{prefix}[{k}]" if prefix else k
        if isinstance(v, dict):
            out += _form(v, key)
        elif isinstance(v, (list, tuple)):
            for i, x in enumerate(v):
                if isinstance(x, dict):
                    out += _form(x, f"{key}[{i}]")
                else:
                    out.append((f"{key}[{i}]", str(x)))
        elif v is not None:
            out.append((key, "true" if v is True else "false" if v is False else str(v)))
    return out


def api(secret, method, path, params=None):
    data = urllib.parse.urlencode(_form(params or {})).encode() if params and method != "GET" else None
    url = API + path + ("?" + urllib.parse.urlencode(_form(params)) if params and method == "GET" else "")
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {secret}", "Stripe-Version": "2024-06-20"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read())["error"]["message"]
        except Exception:                                        # noqa: BLE001
            msg = f"HTTP {e.code}"
        raise BillingError(f"Stripe: {msg}") from None
    except (urllib.error.URLError, OSError) as e:
        raise BillingError(f"couldn't reach Stripe: {getattr(e, 'reason', e)}") from None


def checkout(root, name, email, base, rec=None):
    """A Stripe Checkout page for this customer's monthly subscription. Returns its URL."""
    cfg = settings(root)
    if not enabled(cfg):
        raise BillingError("subscriptions aren't open yet")
    cust = (rec or {}).get("billing", {}).get("customer")
    p = {"mode": "subscription", "line_items": [{"price": cfg["price"], "quantity": 1}],
         "client_reference_id": name, "success_url": f"{base}/?paid=1#/", "cancel_url": f"{base}/?paid=0#/",
         "subscription_data": {"metadata": {"studio_user": name}}, "metadata": {"studio_user": name},
         "allow_promotion_codes": True}
    if cust:
        p["customer"] = cust
    elif email:
        p["customer_email"] = email
    return api(cfg["secret"], "POST", "/checkout/sessions", p)["url"]


def portal(root, rec, base):
    """Stripe's own page for changing card, invoices and cancelling. Returns its URL."""
    cfg = settings(root)
    cust = (rec or {}).get("billing", {}).get("customer")
    if not cfg["secret"] or not cust:
        raise BillingError("there's no subscription to manage yet")
    return api(cfg["secret"], "POST", "/billing_portal/sessions", {"customer": cust, "return_url": f"{base}/#/"})["url"]


# ── webhook
def verify(payload, header, secret, now=None):
    """The event from a Stripe webhook, if its Stripe-Signature is right and recent. Raises BillingError if not."""
    if not secret:
        raise BillingError("billing isn't set up")
    parts = {}
    for item in (header or "").split(","):
        k, _, v = item.strip().partition("=")
        parts.setdefault(k, []).append(v)
    try:
        t = int(parts.get("t", [""])[0])
    except ValueError:
        raise BillingError("bad signature header") from None
    if abs((now or time.time()) - t) > TOLERANCE:
        raise BillingError("signature too old")
    want = hmac.new(secret.encode(), f"{t}.".encode() + payload, hashlib.sha256).hexdigest()
    if not any(hmac.compare_digest(want, v) for v in parts.get("v1", [])):
        raise BillingError("bad signature")
    return json.loads(payload)


def _seen(root, eid):
    """True if this event was already handled (Stripe can send one twice). Keeps the last 500 ids."""
    p = os.path.join(root, ".studio", "stripe-events.json")
    try:
        ids = json.load(open(p))
    except (OSError, ValueError):
        ids = []
    if eid in ids:
        return True
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump((ids + [eid])[-500:], open(p, "w"))
    return False


def handle(root, A, event):
    """Apply one Stripe event to the accounts. Returns a short note of what changed (or why nothing did)."""
    if _seen(root, event.get("id", "")):
        return "duplicate, ignored"
    kind, obj = event.get("type", ""), (event.get("data") or {}).get("object") or {}
    us = A.users()
    if kind == "checkout.session.completed":
        name = obj.get("client_reference_id") or (obj.get("metadata") or {}).get("studio_user")
        if name not in us:
            return f"checkout for unknown account {name!r}"
        b = dict(us[name].get("billing") or {})
        b.update(customer=obj.get("customer"), subscription=obj.get("subscription") or b.get("subscription"))
        if obj.get("payment_status") in ("paid", "no_payment_required"):
            b["status"] = b.get("status") if b.get("status") in OK_STATES else "active"
        A.update(name, billing=b)
        return log(root, f"{name}: checkout done ({b.get('status', 'pending')})")
    if kind.startswith("customer.subscription."):
        cust = obj.get("customer")
        name = (obj.get("metadata") or {}).get("studio_user")
        if name not in us:
            name = next((n for n, u in us.items() if (u.get("billing") or {}).get("customer") == cust), None)
        if not name:
            return f"subscription for unknown customer {cust}"
        b = dict(us[name].get("billing") or {})
        if b.get("subscription") and obj.get("id") != b["subscription"] and kind != "customer.subscription.created" \
                and b.get("status") in OK_STATES and obj.get("status") not in OK_STATES:
            return f"{name}: an older subscription changed, the current one stands"
        status = "canceled" if kind.endswith(".deleted") else obj.get("status", "")
        b.update(customer=cust, subscription=obj.get("id"), status=status, period_end=obj.get("current_period_end"))
        A.update(name, billing=b)
        return log(root, f"{name}: subscription {status}")
    return f"{kind}: not used"


def log(root, line):
    from .signup import log as _log
    _log(root, "billing: " + line)
    return line


# ── setup (CLI)
def setup(root, secret, base, amount=None, price_id=None, currency="gbp", say=print):
    """Check the key, make (or use) the monthly price, make the webhook, save it all. Returns the settings."""
    from .storage import _write_setting
    secret = (secret or "").strip().strip("'\"")
    if not secret.startswith(("sk_test_", "sk_live_", "rk_test_", "rk_live_")):
        if not secret:
            raise BillingError("nothing was pasted (the prompt stays blank while you paste: paste, then press Enter)")
        if secret.startswith("pk_"):
            raise BillingError("that's the publishable key (pk_…): you need the Secret key below it (sk_test_…), "
                               "click Reveal test key first")
        raise BillingError(f"that isn't a Stripe secret key: it starts {secret[:4]!r}…, they start sk_test_ or sk_live_")
    acct = api(secret, "GET", "/account")
    say(f"Stripe account: {acct.get('settings', {}).get('dashboard', {}).get('display_name') or acct.get('id')} "
        f"({'LIVE' if 'live' in secret[:8] else 'test mode'})")
    if price_id:
        price = api(secret, "GET", f"/prices/{price_id}")
    else:
        if not amount:
            raise BillingError("give a monthly price (--price 9.99) or an existing one (--price-id price_…)")
        pennies = int(round(float(amount) * 100))
        prod = api(secret, "POST", "/products", {"name": "studio subscription",
                                                  "description": "Brand videos from your own footage, monthly"})
        price = api(secret, "POST", "/prices", {"product": prod["id"], "currency": currency.lower(), "unit_amount": pennies,
                                                "recurring": {"interval": "month"}})
        say(f"made the price: {price['id']}")
    rec = price.get("recurring") or {}
    if rec.get("interval") != "month":
        raise BillingError("that price isn't monthly")
    sym = {"gbp": "£", "usd": "$", "eur": "€"}.get(price["currency"], price["currency"].upper() + " ")
    label = f"{sym}{price['unit_amount'] / 100:.2f}/month".replace(".00/", "/")
    old = settings(root)
    if old["webhook_id"] and old["secret"]:                    # the previous webhook goes, test or live
        try:
            api(old["secret"], "DELETE", f"/webhook_endpoints/{old['webhook_id']}")
        except BillingError:
            pass
    hook = api(secret, "POST", "/webhook_endpoints", {"url": f"{base}/api/stripe/webhook", "enabled_events": EVENTS,
                                                       "description": "studio paywall"})
    say(f"webhook: {base}/api/stripe/webhook")
    for k, v in (("stripe_secret", secret), ("webhook_secret", hook["secret"]), ("webhook_id", hook["id"]),
                 ("price_id", price["id"]), ("price_label", label)):
        _write_setting(root, "billing", k, v)
    os.chmod(os.path.join(root, "studio.toml"), 0o600)                # it now holds secrets
    return settings(root)


def off(root):
    from .storage import _write_setting
    cfg = settings(root)
    if cfg["webhook_id"] and cfg["secret"]:
        try:
            api(cfg["secret"], "DELETE", f"/webhook_endpoints/{cfg['webhook_id']}")
        except BillingError:
            pass
    for k in ("stripe_secret", "webhook_secret", "webhook_id", "price_id", "price_label"):
        _write_setting(root, "billing", k, "")
