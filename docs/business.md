# KelpCowboy business model

## The pitch
**Surf forecasts built from the seafloor up.** Every California break gets its own wave model: we trace
how each swell bends, shrinks and wraps over the real seafloor (NOAA depth data) into that spot, drive it
with live buoys, NOAA's swell forecast, wind and tide, and keep it honest with reports from surfers in the
water.

Why someone pays for it instead of the big incumbent:
1. **Spot-level physics, not a regional guess.** Two breaks a mile apart get different numbers because the
   model knows the reef, the headland and the canyon between them.
2. **You can see why.** The swell map shows each swell's path into the spot; the lineup view shows what the
   mix will look like at the break. Nobody else shows their work.
3. **One monthly price.** Membership is $2/month after the free launch.
4. **Built with the people who surf it.** Reports from the lineup are shown to everyone and feed the model's
   calibration, so the forecast at your spot gets better the more your crew uses it.

## Membership
Signed-in surfers get full access free through January 15, 2027 Pacific time. Membership is $2/month. Paid and contributing members get the same forecasts and maps.
Visitors can browse the spot directory. Signed-in surfers can contribute before unlocking a forecast.

## Keeping Pro free (earned Pro)
These are the community loop, and they directly improve the product:
- **Report a session: +3 days of Pro.** One credit per day (reporting two spots the same day counts once);
  the days stack, up to 30 days ahead.
  Reports (size, quality, wind, a note) show on the spot page for everyone, and they're the observations the
  model is calibrated against (they replace the private session log as the calibration source).
- **Add a cam: Pro while it's live.** Host a cam at a spot or share one you know about. Once approved it shows
  on the spot page, and you have Pro for as long as it stays up.
- Later: **refer a friend**, both get a month.

How it's enforced: the Pro files (`forecast.json`, `weather.json`, `lineup.*`) are readable only by an account whose
`proUntil` (earned) or `paidUntil` (subscribed) is in the future (firebase/storage.rules, checking Firestore). `proUntil`
can only be written by the server: the `credits` job recomputes it from reports and live cams every 15 minutes.
Nobody can grant themselves Pro from the browser.

## Payments (Stripe)
- **Subscribe** on the account page: $2/month through Stripe Checkout (Stripe's page; cards never
  touch our code). During launch, optional card signup schedules the first charge for January 16 Pacific time. Stripe requires advance notice for a dated trial, so checkout pauses for the last 49 hours of the launch and reopens January 16.
- **Manage subscription** opens Stripe's customer portal: change card, invoices, cancel (at the end
  of the paid period).
- `billing.py` (Cloud Run service `surf-billing`, reached at `/api` through a Hosting rewrite) creates those
  sessions and receives Stripe's webhooks, copying the paid-through date onto the account as `paidUntil`
  (+2 days' grace for retried payments). The Storage rules accept `paidUntil` like `proUntil`.
- Going live, once: create the Stripe account, then
  1. `STRIPE_SECRET_KEY=sk_test_... python billing_setup.py` (product, prices, portal), test mode first;
  2. a webhook endpoint `https://<site>/api/webhook` for `checkout.session.completed` and
     `customer.subscription.created/updated/deleted`;
  3. the secret key and the webhook's signing secret into Secret Manager (`deploy/setup.sh` prints how);
  4. repeat 1-3 with the live keys when ready to charge real cards. Turn on Stripe Tax and the receipt emails
     in the dashboard.
- Locally: `make emulators`, then `STRIPE_SECRET_KEY=sk_test_... make billing` and
  `stripe listen --forward-to localhost:8090/api/webhook` (Stripe CLI) to try real test-mode checkouts with
  card 4242 4242 4242 4242; or with no Stripe account at all, `STRIPE_API_BASE=http://stripe-mock:12111`
  runs against Stripe's offline mock.

## Not done yet (in order)
1. **Staging project**: now that money moves, try releases there before production.
2. **Surf alerts**: "tell me when my spot is good or better" (email, then push in the iPhone app). The best
   reason to pay.
3. **Moderation**: flag/hide reports and cams (admins approve cams in the Firestore console today: set
   `status` to `live`).
4. **Calibration from reports**: feed `reports` into calibrate.py alongside the session log.
5. Legal: terms, privacy policy, safety disclaimer; CDIP data terms for commercial use.
