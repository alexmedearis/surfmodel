"""One-time Stripe setup for an account (test mode first, then live): the Pro product, its monthly price and
the customer portal (where subscribers change their card or cancel). Safe to run again: it only creates
what's missing.

  python billing_setup.py                                   asks for the secret key (sk_test_... or sk_live_...)
  python billing_setup.py --site https://kelpcowboy.com --project kelpcowboy
      also creates the webhook endpoint <site>/api/webhook and stores the secret key and the webhook's
      signing secret in that project's Secret Manager (stripe-secret-key, stripe-webhook-secret), so
      neither is printed or copied by hand. Stripe shows a webhook's signing secret only when it's created:
      to store it again, delete the endpoint in the dashboard and rerun.

Prices are found by lookup key (kelpcowboy_monthly_200), so billing.py needs no price ids. To change a
price later, make a new price in the dashboard and move the lookup key to it (existing subscribers keep
theirs).
"""
import argparse, getpass, os, subprocess, sys
import stripe

PRODUCT = "KelpCowboy Pro"
OLD_PRODUCT = "Surf model Pro"
PRICES = {"kelpcowboy_monthly_200": (200, "month")}  # cents
APP = "kelpcowboy"                                   # tags this app's Stripe objects in a shared account
EVENTS = ["checkout.session.completed", "customer.subscription.created", "customer.subscription.updated",
          "customer.subscription.deleted"]

def store_secret(project, name, value):
    """Add `value` as the newest version of secret `name` (passed on stdin, never on the command line)."""
    subprocess.run(["gcloud", "secrets", "versions", "add", name, "--data-file=-", f"--project={project}", "--quiet"],
                   input=value.encode(), check=True, stdout=subprocess.DEVNULL)
    print(f"stored {name} in Secret Manager ({project})")

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--site", help="the site's address, e.g. https://kelpcowboy.com: create its webhook endpoint")
    ap.add_argument("--project", help="Google Cloud project to store the two secrets in")
    args = ap.parse_args()
    stripe.api_key = (os.environ.get("STRIPE_SECRET_KEY") or getpass.getpass("Stripe secret key (sk_test_... or sk_live_..., not shown): ")).strip()
    if not stripe.api_key.startswith(("sk_", "rk_")):
        sys.exit("that doesn't look like a Stripe secret key (it starts with sk_test_ or sk_live_)")
    if os.environ.get("STRIPE_API_BASE"):
        stripe.api_base = os.environ["STRIPE_API_BASE"]
    mode = "live" if stripe.api_key.startswith(("sk_live", "rk_live")) else "test"
    have = {p.lookup_key: p for p in stripe.Price.list(lookup_keys=list(PRICES), limit=10).data}
    products = list(stripe.Product.list(active=True, limit=100).auto_paging_iter())
    product = next((p for p in products if p.name == OLD_PRODUCT and any(price.product == p.id for price in have.values())), None)
    if product is None:
        product = next((p for p in products if p.name == PRODUCT), None)
    if product is None:
        product = next((p for p in products if p.name == OLD_PRODUCT), None)
    if product and product.name == OLD_PRODUCT:
        product = stripe.Product.modify(product.id, name=PRODUCT)
    if product is None:
        product = stripe.Product.create(name=PRODUCT, description="Hourly 7-day surf forecasts with wind, tide and rating, and the lineup view, for every California spot.")
        print(f"created product {product.id}")
    for key, (cents, interval) in PRICES.items():
        if key in have:
            print(f"{key}: {have[key].id} (already there)")
            continue
        p = stripe.Price.create(product=product.id, currency="usd", unit_amount=cents, recurring={"interval": interval},
                                lookup_key=key, nickname=f"Pro {interval}ly")
        print(f"{key}: created {p.id}, ${cents / 100:.0f}/{interval}")
    # KelpCowboy's own portal settings (tagged app=kelpcowboy; billing.py asks for them by that tag), so in a
    # Stripe account shared with another business, subscribers never see that business's portal or plans
    portals = list(stripe.billing_portal.Configuration.list(active=True, limit=100).auto_paging_iter())
    ours = next((c for c in portals if (c.metadata.to_dict() if c.metadata else {}).get("app") == APP), None)
    if ours is None:
        ours = next((c for c in portals if getattr(c.business_profile, "headline", None) in (PRODUCT, OLD_PRODUCT)), None)
        if ours is not None:
            stripe.billing_portal.Configuration.modify(ours.id, business_profile={"headline": PRODUCT}, metadata={"app": APP})
            print(f"tagged the existing {PRODUCT} portal settings {ours.id}")
    if ours is None:
        ours = stripe.billing_portal.Configuration.create(
            business_profile={"headline": PRODUCT}, metadata={"app": APP},
            features={"payment_method_update": {"enabled": True}, "invoice_history": {"enabled": True},
                      "subscription_cancel": {"enabled": True, "mode": "at_period_end"},
                      "subscription_update": {"enabled": False}})
        print(f"created the {PRODUCT} portal settings {ours.id}")
    if args.site:
        url = args.site.rstrip("/") + "/api/webhook"
        existing = [e for e in stripe.WebhookEndpoint.list(limit=100).auto_paging_iter() if e.url == url]
        if existing:
            print(f"webhook {url}: already there ({existing[0].id}); its signing secret can't be read back"
                  + (", so stripe-webhook-secret was left as it is" if args.project else ""))
        else:
            hook = stripe.WebhookEndpoint.create(url=url, enabled_events=EVENTS, description="KelpCowboy billing.py")
            print(f"webhook {url}: created {hook.id}")
            if args.project:
                store_secret(args.project, "stripe-webhook-secret", hook.secret)
            else:
                print("  (no --project: copy its signing secret from the dashboard, Developers > Webhooks)")
    if args.project:
        store_secret(args.project, "stripe-secret-key", stripe.api_key)
        print(f"Stripe ({mode} mode) is ready, and {args.project} has both keys. Redeploy to pick them up.")
        return
    print(f"Stripe ({mode} mode) is ready. Next: a webhook endpoint for customer.subscription.* and checkout.session.completed\n"
          f"  local:  stripe listen --forward-to localhost:8090/api/webhook   (prints the signing secret)\n"
          f"  cloud:  https://<site>/api/webhook in the Stripe dashboard (Developers > Webhooks)")

if __name__ == "__main__":
    main()
