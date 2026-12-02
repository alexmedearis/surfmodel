// Accounts (docs/business.md): sign in with Google or an emailed link, Pro earned by
// reporting sessions and adding cams, and the community data (surf reports, cams) in Firestore.
// Classic script, after data.js: defines the global `Account`, and the account chip in the top bar.
//
// With no Firebase settings in config.js (python serve.py) accounts are off: every file is readable
// and the sign-in parts of the pages hide themselves.
const Account = (function () {
  const FB = SURF.firebase || null;
  const SDK = "https://www.gstatic.com/firebasejs/10.14.1/";
  const REPORT_DAYS = 3, DAY = 864e5;
  // January 16 at midnight Pacific. Keep in sync with firebase/storage.rules and billing.py.
  const LAUNCH_END = Date.parse("2027-01-16T00:00:00-08:00");
  const launchOpen = () => Date.now() < LAUNCH_END;
  const launchCheckoutPaused = () => launchOpen() && LAUNCH_END - Date.now() <= 49 * 60 * 60 * 1000;
  const A = {enabled: !!FB, failed: false, user: null, profile: null, REPORT_DAYS, launchOpen, launchCheckoutPaused};
  const listeners = [];
  let readyNow, sdk;
  A.ready = new Promise(r => readyNow = r);
  const sdkReady = FB ? load() : Promise.resolve(null);
  if (!FB) readyNow();

  async function load() {
    try {
      const [app, auth, fs] = await Promise.all(["app", "auth", "firestore"].map(m => import(`${SDK}firebase-${m}.js`)));
      const a = app.initializeApp(FB), au = auth.getAuth(a), db = fs.getFirestore(a);
      if (FB.emulators) {
        auth.connectAuthEmulator(au, FB.emulators.auth, {disableWarnings: true});
        fs.connectFirestoreEmulator(db, ...FB.emulators.firestore);
      }
      sdk = {auth, fs, au, db};
      let first = true;
      auth.onAuthStateChanged(au, async u => {
        A.user = u;
        A.profile = u ? await profileOf(u).catch(e => { console.warn("profile:", e); return null; }) : null;
        if (first) { first = false; readyNow(); }
        emit();
      });
      return sdk;
    } catch (e) {
      console.warn("accounts unavailable:", e);
      A.failed = true; readyNow(); emit();
      return null;
    }
  }
  const need = async () => { const s = await sdkReady; if (!s) throw new Error("accounts aren't available right now"); return s; };

  // The account's record: created on first sign-in.
  async function profileOf(u) {
    const {fs, db} = sdk, ref = fs.doc(db, "users", u.uid);
    let s = await fs.getDoc(ref);
    if (!s.exists()) {
      await fs.setDoc(ref, {created: fs.serverTimestamp(), name: (u.displayName || "").split(" ")[0].slice(0, 40)});
      s = await fs.getDoc(ref);
    }
    return s.data();
  }
  A.refresh = async () => { if (A.user) { A.profile = await profileOf(A.user); emit(); } };

  // {tier: dev | anon | paid | pro | inactive, pro: bool, until: Date, daysLeft, billing}
  // paid: a Stripe subscription (billing.py sets paidUntil); pro: earned (credits.py sets proUntil)
  A.plan = () => {
    if (!A.enabled) return {tier: "dev", pro: true};
    if (!A.user) return {tier: "anon", pro: false};
    const p = A.profile || {}, now = Date.now();
    const billing = p.billing || null, paid = p.paidUntil ? p.paidUntil.toMillis() : 0;
    if (paid > now) return {tier: "paid", pro: true, until: new Date(paid), daysLeft: Math.ceil((paid - now) / DAY), billing,
                            customer: !!p.stripeCustomer};
    const until = p.proUntil ? p.proUntil.toMillis() : 0;
    if (launchOpen() && until < LAUNCH_END) return {tier: "launch", pro: true, until: new Date(LAUNCH_END)};
    return {tier: until > now ? "pro" : "inactive", pro: until > now, until: new Date(until),
            daysLeft: Math.max(0, Math.ceil((until - now) / DAY)), billing, customer: !!p.stripeCustomer};
  };
  A.onChange = fn => { listeners.push(fn); A.ready.then(() => fn(A.plan())); };
  function emit() { const p = A.plan(); listeners.forEach(fn => fn(p)); }
  A.token = async () => A.user ? A.user.getIdToken() : null;

  // ---------- payments (billing.py): Stripe's own pages for paying and managing ----------
  A.payments = !!SURF.billing;
  async function billing(path, body = {}) {
    const r = await fetch(`${SURF.billing}/${path}`, {method: "POST", body: JSON.stringify(body),
      headers: {"Content-Type": "application/json", Authorization: `Bearer ${await A.token()}`}});
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.error || `payments are unavailable (${r.status})`);
    return d;
  }
  A.subscribe = async plan => { location.href = (await billing("checkout", {plan})).url; };
  A.manageBilling = async () => { location.href = (await billing("portal")).url; };

  // ---------- signing in ----------
  const nextPage = () => {
    const n = new URLSearchParams(location.search).get("next") || "";
    return /^\/(?:spots(?:\/[a-z0-9-]+)?\/?)?(?:\?[^#\s]*)?$/.test(n) ? n : "";    // only pages on this site
  };
  A.signInPage = () => `/account.html?next=${encodeURIComponent(location.pathname + location.search)}`;
  A.nextPage = nextPage;
  A.signInGoogle = async () => { const {auth, au} = await need(); await auth.signInWithPopup(au, new auth.GoogleAuthProvider()); };
  A.sendLink = async email => {
    const {auth, au} = await need();
    const next = nextPage();
    const url = new URL("account.html" + (next ? `?next=${encodeURIComponent(next)}` : ""), location.href).href;
    await auth.sendSignInLinkToEmail(au, email, {url, handleCodeInApp: true});
    try { localStorage.setItem("surf.signin-email", email); } catch { /* asked for again below */ }
  };
  // On the page the emailed link opens: finish signing in. True if it did.
  A.finishLink = async () => {
    const {auth, au} = await need();
    if (!auth.isSignInWithEmailLink(au, location.href)) return false;
    let email = null;
    try { email = localStorage.getItem("surf.signin-email"); } catch { /* */ }
    email = email || prompt("Confirm your email to finish signing in");
    if (!email) return false;
    await auth.signInWithEmailLink(au, email, location.href);
    try { localStorage.removeItem("surf.signin-email"); } catch { /* */ }
    return true;
  };
  A.signOut = async () => { const {auth, au} = await need(); await auth.signOut(au); };
  A.setName = async name => {
    const {fs, db} = await need();
    await fs.updateDoc(fs.doc(db, "users", A.user.uid), {name: name.trim().slice(0, 40)});
    await A.refresh();
  };

  // ---------- surf reports and cams ----------
  const rows = s => s.docs.map(d => ({id: d.id, ...d.data()}));
  A.addReport = async r => {
    const {fs, db} = await need();
    const doc = {uid: A.user.uid, name: A.profile?.name || "", spot: r.spot, at: fs.serverTimestamp(), size: r.size, quality: r.quality};
    if (r.wind) doc.wind = r.wind;
    if (r.note) doc.note = r.note.slice(0, 280);
    return fs.addDoc(fs.collection(db, "reports"), doc);
  };
  A.reports = async (spot, n = 6) => {
    const {fs, db} = await need();
    return rows(await fs.getDocs(fs.query(fs.collection(db, "reports"), fs.where("spot", "==", spot), fs.orderBy("at", "desc"), fs.limit(n))));
  };
  A.myReports = async (n = 30) => {
    const {fs, db} = await need();
    return rows(await fs.getDocs(fs.query(fs.collection(db, "reports"), fs.where("uid", "==", A.user.uid), fs.orderBy("at", "desc"), fs.limit(n))));
  };
  A.deleteReport = async id => { const {fs, db} = await need(); await fs.deleteDoc(fs.doc(db, "reports", id)); };
  A.addCam = async c => {
    const {fs, db} = await need();
    return fs.addDoc(fs.collection(db, "cams"), {uid: A.user.uid, spot: c.spot, url: c.url.trim(), note: (c.note || "").slice(0, 280),
                                                 host: !!c.host, status: "pending", at: fs.serverTimestamp()});
  };
  A.cams = async spot => {
    const {fs, db} = await need();
    return rows(await fs.getDocs(fs.query(fs.collection(db, "cams"), fs.where("status", "==", "live"), fs.where("spot", "==", spot))));
  };
  A.myCams = async () => {
    const {fs, db} = await need();
    return rows(await fs.getDocs(fs.query(fs.collection(db, "cams"), fs.where("uid", "==", A.user.uid), fs.orderBy("at", "desc"))));
  };

  // ---------- the account chip in the top bar ----------
  function chip(p) {
    const nav = document.querySelector("nav.site");
    if (!nav || !A.enabled) return;
    let el = nav.querySelector(".acct");
    if (!el) {
      el = document.createElement("span"); el.className = "acct";
      nav.appendChild(el);
    }
    const here = location.pathname.endsWith("account.html");
    const link = (cls, text, href = A.signInPage()) => `<a class="${cls}" href="${here ? "account.html" : href}">${text}</a>`;
    el.innerHTML = p.tier === "anon"
      ? `<a class="nav-link" href="/#pricing">${launchOpen() ? "Free launch" : "Pricing"}</a>` + link("acct-btn", "Sign in")
      : link("acct-chip " + p.tier, p.tier === "pro" ? `Pro · ${p.daysLeft} day${p.daysLeft === 1 ? "" : "s"}` : p.tier === "paid" ? "Pro" : p.tier === "launch" ? "Your account" : "Membership", "account.html");
  }
  function launchReminder(p) {
    const dialog = document.getElementById("launch-reminder");
    const banner = document.getElementById("launch-banner");
    if (p.tier !== "anon" || !launchOpen()) {
      dialog?.close();
      if (banner) banner.hidden = true;
      return;
    }
    if (A.failed || location.pathname === "/account.html") return;
    if (banner) {
      banner.hidden = false;
    } else {
      const notice = document.createElement("aside");
      notice.id = "launch-banner";
      notice.className = "launch-banner";
      notice.setAttribute("aria-label", "Free launch");
      notice.innerHTML = `<span>Free forecast access through January 15.</span> <a href="${A.signInPage()}">Sign up free <span aria-hidden="true">→</span></a>`;
      document.querySelector("nav.site")?.before(notice);
    }
    // Forecast pages already show an inline signup screen.
    if (dialog || location.pathname.startsWith("/spots/")) return;

    // First visit starts the clock. Record each display before opening the dialog.
    const key = "surf.launch-reminder-at";
    const week = 7 * DAY;
    const now = Date.now();
    try {
      const last = Number(localStorage.getItem(key));
      if (last > 0 && now - last < week) return;
      localStorage.setItem(key, String(now));
      if (!last) return;
    } catch {
      return;
    }

    const reminder = document.createElement("dialog");
    reminder.id = "launch-reminder";
    reminder.className = "card launch-reminder";
    reminder.setAttribute("aria-labelledby", "launch-reminder-title");
    reminder.setAttribute("aria-describedby", "launch-reminder-copy");
    reminder.innerHTML = `
      <h2 id="launch-reminder-title">Get free forecast access</h2>
      <p id="launch-reminder-copy">Sign up to see every forecast and swell map through January 15. No card required.</p>
      <div class="cta-row">
        <a class="cta" href="${A.signInPage()}">Create a free account</a>
        <form method="dialog"><button class="cta ghost" autofocus>Keep browsing</button></form>
      </div>`;
    document.body.append(reminder);
    reminder.showModal();
  }
  A.onChange(p => { chip(p); launchReminder(p); });
  return A;
})();
