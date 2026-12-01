"""One-time Stripe setup for an account (test mode first, then live): the Pro product, its two prices and
the customer portal (where subscribers change their card or cancel). Safe to run again: it only creates
what's missing.

  STRIPE_SECRET_KEY=sk_test_... python billing_setup.py

Prices are found by lookup key (pro_monthly, pro_yearly), so billing.py needs no price ids. To change a
price later, make a new price in the dashboard and move the lookup key to it (existing subscribers keep
theirs).
"""
import os, sys
import stripe

PRODUCT = "KelpCowboy Pro"
OLD_PRODUCT = "Surf model Pro"
PRICES = {"pro_monthly": (500, "month"), "pro_yearly": (4000, "year")}       # cents

def main():
    stripe.api_key = os.environ.get("STRIPE_SECRET_KEY") or sys.exit(__doc__)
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
    prices = stripe.Price.list(lookup_keys=list(PRICES), limit=10).data
    portals = list(stripe.billing_portal.Configuration.list(limit=100).auto_paging_iter())
    for portal in portals:
        if (portal.business_profile or {}).get("headline") == OLD_PRODUCT:
            stripe.billing_portal.Configuration.modify(portal.id, business_profile={"headline": PRODUCT})
    if not portals:
        stripe.billing_portal.Configuration.create(
            business_profile={"headline": PRODUCT},
            features={"payment_method_update": {"enabled": True}, "invoice_history": {"enabled": True},
                      "subscription_cancel": {"enabled": True, "mode": "at_period_end"},
                      "subscription_update": {"enabled": True, "default_allowed_updates": ["price"], "proration_behavior": "create_prorations",
                                              "products": [{"product": product.id, "prices": [p.id for p in prices]}]}})
        print("created the customer portal settings")
    print(f"Stripe ({mode} mode) is ready. Next: a webhook endpoint for customer.subscription.* and checkout.session.completed\n"
          f"  local:  stripe listen --forward-to localhost:8090/api/webhook   (prints the signing secret)\n"
          f"  cloud:  https://<site>/api/webhook in the Stripe dashboard (Developers > Webhooks)")

if __name__ == "__main__":
    main()
