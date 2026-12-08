const D = 864e5;
let S = { org: null, users: [], meds: [], stock: [], reqs: [], moves: [], log: [] }, me = null, tab = "dash", view = "in", msg = "", newOrg = null, TK = null;
try { TK = sessionStorage.getItem("mn_tk") } catch (e) { }

async function api(p, m = "GET", b) {
    const r = await fetch("/api" + p, {
        method: m,
        headers: {
            "Content-Type": "application/json",
            ...(TK ? { Authorization: "Bearer " + TK } : {})
        },
        body: b ? JSON.stringify(b) : undefined
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || (r.status == 404 || r.status == 405
        ? "The server does not support this action yet. Update app.py and restart python app.py."
        : "Server error (" + r.status + "). Check the PowerShell window."));
    return j;
}

async function L(btn, label, fn) {
    if (btn.disabled) return;
    const old = btn.innerHTML;
    btn.disabled = true;
    btn.classList.add("loading");
    btn.innerHTML = '<span class="spin"></span>' + label;
    try { await fn() }
    catch (e) { console.error(e) }
    finally {
        if (btn.isConnected !== false) {
            btn.disabled = false;
            btn.classList.remove("loading");
            btn.innerHTML = old;
        }
    }
}

async function load() {
    const d = await api("/data");
    S = Object.assign(S, d);
    me = d.me;

    if (me && me.role === "delivery") {
        try {
            await refreshDeliveryOrders(false);
        } catch (e) {
            window.MN_DELIVERY_ERROR = e.message;
        }
    }

    R();
}

async function act(f) {
    try {
        await f();
        await load();
    } catch (e) {
        err(e.message);
    }
}

async function exportXlsx() {
    try {
        const p = new URLSearchParams({ page: tab });
        const tid = { cat: "ct", inv: "it", bat: "bt" }[tab];
        if (tid && QS[tid]) p.set("q", QS[tid]);
        if (tab == "bat") p.set("days", bf);

        const r = await fetch("/api/export.xlsx?" + p, {
            headers: { Authorization: "Bearer " + TK }
        });
        if (!r.ok) throw new Error("Export failed");

        const u = URL.createObjectURL(await r.blob());
        const a = document.createElement("a");
        const cd = r.headers.get("Content-Disposition") || "";
        a.href = u;
        a.download = (cd.split("filename=")[1] || "medinexus.xlsx").replace(/"/g, "");
        a.click();
        URL.revokeObjectURL(u);
    } catch (e) {
        alert(e.message);
    }
}

const $ = id => document.getElementById(id);
const v = id => ($(id) ? $(id).value.trim() : "");

const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;"
}[c]));

const uid = () => Math.random().toString(36).slice(2, 9);
const now = () => new Date().toISOString();
const mine = a => a;
const days = d => Math.ceil((new Date(d) - Date.now()) / D);
const fd = d => new Date(d).toLocaleDateString("en-IN", {
    day: "2-digit",
    month: "short",
    year: "numeric"
});

const isMgr = () => me.role != "staff";
const log = () => { };

const medQty = id => mine(S.stock)
    .filter(b => b.med == id && days(b.exp) >= 0)
    .reduce((s, b) => s + b.qty, 0);

const med = id => S.meds.find(m => m.id == id) || { name: "?", min: 0 };

function bstat(b) {
    const d = days(b.exp), m = med(b.med);
    if (d < 0) return "Expired";
    if (d <= 90) return "Near expiry";
    if (medQty(b.med) <= m.min) return "Low";
    return "Active";
}

const cls = s => s.split(" ")[0];
const tag = s => `<span class="tag ${cls(s)}">${s}</span>`;

function go(t) {
    tab = t;
    msg = "";
    QS = {};
    alm = null;
    R();

    if (t === "ord") refreshOrders();
    if (t === "delivery" || t === "delivery_done") refreshDeliveryOrders();
}

function F(l, id, t = "text", x = "") {
    return `<div class="fld"><label for="${id}">${l}</label><input id="${id}" type="${t}" ${x}></div>`;
}

const rl = r => ({
    admin: "Admin",
    inventory: "Inventory head",
    staff: "Pharmacy staff",
    delivery: "Delivery Person"
}[r] || r);

const ini = n => String(n)
    .replace(/\(.*?\)/g, "")
    .trim()
    .split(/\s+/)
    .map(w => w[0])
    .slice(0, 2)
    .join("")
    .toUpperCase() || "M";

let tf = "";

function sel(l, id, opts) {
    return `<div class="fld"><label for="${id}">${l}</label><select id="${id}">${
        opts.map(o => Array.isArray(o)
            ? `<option value="${o[0]}">${esc(o[1])}</option>`
            : `<option>${o}</option>`
        ).join("")
    }</select></div>`;
}

const PL = (n, w) => w + (n == 1 || /^(ml|g|mg)$/i.test(w) ? "" : "s");

function mp(m) {
    m = m || {};
    if (m.upp) return {
        upp: m.upp,
        pu: m.pu || "pack",
        uu: m.uu || "unit"
    };

    const r = /1\s*(\w+)\s*=\s*(\d+)\s*([a-zA-Z]+)/.exec(m.pack || "");
    if (r) return {
        upp: +r[2],
        pu: r[1],
        uu: r[3].replace(/s$/i, "")
    };

    return { upp: 1, pu: "pack", uu: "unit" };
}

function qd(mid, q, t) {
    const p = mp(med(mid));
    const a = `${q} ${PL(q, p.uu)}`;
    let b = "";

    if (p.upp > 1 && q >= p.upp) {
        const k = Math.floor(q / p.upp);
        const r = q % p.upp;
        b = `${k} ${PL(k, p.pu)}${r ? ` + ${r} ${PL(r, p.uu)}` : ""}`;
    }

    return t ? a + (b ? ` (${b})` : "")
        : a + (b ? `<br><span class="mu">${b}</span>` : "");
}

function mult(ms, ks) {
    const p = mp(med(v(ms))), k = $(ks);
    return k && k.value == "p" ? p.upp : 1;
}

function kset(ms, ks, qs, o) {
    const k = $(ks);
    if (!k) return;

    const p = mp(med(v(ms))), cur = k.value || "p";
    k.innerHTML = p.upp > 1
        ? `<option value="p">${PL(2, p.pu)}</option><option value="u">${PL(2, p.uu)}</option>`
        : `<option value="u">${PL(2, p.uu)}</option>`;

    k.value = [...k.options].some(x => x.value == cur) ? cur : k.options[0].value;

    const q = +v(qs) || 0;
    $(o).textContent = q && p.upp > 1
        ? "= " + qd(v(ms), Math.round(q * (k.value == "p" ? p.upp : 1)), 1)
        : "";
}

function mvp() {
    const u = Math.max(1, +v("mup") || 1), a = v("mpu"), b = v("muu");
    $("mv").textContent = `1 ${a} = ${u} ${PL(u, b)}. Stock is counted in single ${PL(1, b)}s.`
        .replace("single " + PL(1, b) + "s", "single " + PL(2, b));
}

const medOpts = () => mine(S.meds).map(m => [m.id, m.id + " · " + m.name]);

/* ---------- auth ---------- */

async function fpSend() {
    try {
        const r = await api("/password/forgot", "POST", { email: v("fe") });
        fp = { pid: r.pid, email: v("fe").toLowerCase(), dev: r.dev };
        view = "fr";
        R();
    } catch (e) {
        err(e.message);
    }
}

async function fpResend() {
    try {
        const r = await api("/password/forgot", "POST", { email: fp.email });
        fp.pid = r.pid;
        const e = $("er");
        e.className = "ok";
        e.textContent = "A new code was sent.";
    } catch (e) {
        err(e.message);
    }
}

async function fpReset() {
    const p = $("fn").value;
    if (p != $("fc").value) return err("Passwords do not match.");

    try {
        await api("/password/reset", "POST", {
            pid: fp.pid,
            code: v("fcode"),
            password: p
        });
        fp = null;
        view = "in";
        msg = "Password changed. Sign in with your new password.";
        R();
    } catch (e) {
        err(e.message);
    }
}

async function regOrg() {
    const p = $("op").value;
    if (p != $("oc").value) return err("Passwords do not match.");

    try {
        pend = await api("/register/start", "POST", {
            kind: "org",
            name: v("on"),
            lic: v("ol"),
            email: v("oe"),
            mobile: v("om"),
            hphone: v("ph"),
            addr: v("oa"),
            state: v("os"),
            dist: v("od"),
            password: p
        });
        pend.kind = "org";
        view = "ver";
        R();
    } catch (e) {
        err(e.message);
    }
}

async function verifyReg() {
    try {
        const r = await api("/register/verify", "POST", {
            pid: pend.pid,
            email_code: v("ec"),
            phone_code: v("pc")
        });

        if (r.kind == "org") {
            newOrg = r.code;
            msg = "";
        } else {
            newOrg = null;
            msg = "Account created and verified. Your admin must approve it before you can sign in.";
        }

        pend = null;
        view = "in";
        R();
    } catch (e) {
        err(e.message);
    }
}

async function resendReg(w) {
    try {
        await api("/register/resend", "POST", {
            pid: pend.pid,
            which: w
        });
        const e = $("er");
        e.className = "ok";
        e.textContent = "A new code was sent.";
    } catch (e) {
        err(e.message);
    }
}

async function mkAcc() {
    try {
        pend = await api("/register/start", "POST", {
            kind: "user",
            name: v("an"),
            email: v("ae"),
            mobile: v("aph"),
            password: $("ap").value,
            orgCode: v("ac"),
            role: v("ar")
        });
        pend.kind = "user";
        view = "ver";
        R();
    } catch (e) {
        err(e.message);
    }
}

async function signIn() {
    try {
        const r = await api("/auth/login", "POST", {
            email: v("se"),
            password: $("sp").value
        });
        TK = r.token;
        try { sessionStorage.setItem("mn_tk", TK) } catch (e) { }
        tab = "dash";
        newOrg = null;
        msg = "";
        await load();
    } catch (e) {
        err(e.message);
    }
}

function out() {
    TK = null;
    me = null;
    try { sessionStorage.removeItem("mn_tk") } catch (e) { }
    R();
}

function err(m) {
    let e = $("er");
    if (e) {
        e.className = "err";
        e.textContent = m;
    } else alert(m);
    return false;
}

let pend = null, fp = null, QS = {}, bf = "all", nf = 90;
function authUI() {
    const t = (k, l) => `<button class="${view == k ? "on" : ""}" onclick="view='${k}';msg='';newOrg=null;R()">${l}</button>`;
    let b = "";
    if (view == "in") b = (newOrg ? `<p>Organization registered and verified. Your ORGID is</p><div class="org">${newOrg}</div><p class="mu">Share it with staff so they can create accounts. Sign in below with your organization email.</p>` : "") + (msg ? `<p class="ok">${msg}</p>` : "") + F("Email", "se", "email") + F("Password", "sp", "password") + `<p><button class="btn p" onclick="L(this,'Signing in…',signIn)">Sign in</button></p><p style="margin:4px 0 14px"><button class="lnk" onclick="view='fp';msg='';R()">Forgot password?</button></p><div class="alt"><p>New user? <button class="lnk" onclick="view='acc';msg='';R()">Create account</button></p><p>New organization? <button class="lnk" onclick="view='org';msg='';newOrg=null;R()">Register</button></p></div>`;
    if (view == "org") b = F("Hospital / medical store name", "on") + F("Registration number (license)", "ol") + F("Email", "oe", "email") + F("Mobile number", "om", "tel", `placeholder="e.g. 98765 43210"`) + F("Hospital contact number", "ph", "tel", `placeholder="Hospital reception or helpdesk number"`) + F("Organization Address", "oa") + `<div class="g">${F("State", "os")}${F("District", "od")}</div>` + F("Password", "op", "password") + F("Confirm password", "oc", "password") + `<p><button class="btn p" onclick="L(this,'Sending codes…',regOrg)">Continue to verification</button></p>`;
    if (view == "acc") b = F("Name", "an") + F("Email", "ae", "email") + F("Mobile number", "aph", "tel", `placeholder="e.g. 98765 43210"`) + F("Password", "ap", "password") + F("ORGID (e.g. OG261MX)", "ac") + sel("Role", "ar", [["admin", "Admin"], ["inventory", "Inventory head"], ["staff", "Pharmacy staff"], ["delivery", "Delivery Person"]]) + `<p><button class="btn p" onclick="L(this,'Sending codes…',mkAcc)">Continue to verification</button></p>`;
    if (view == "ver" && pend) b = `<h3>Verify your details</h3><p class="mu">We sent a 6-digit code to <b>${esc(pend.email)}</b> and another to <b>${esc(pend.mobile)}</b>. Both expire in 10 minutes.</p>${pend.dev ? `<p class="bad">Development mode: SMS sending is not set up yet, so the codes are printed in the server window.</p>` : ""}<div class="g">${F("Email code", "ec", "text", `inputmode="numeric" maxlength="6" autocomplete="one-time-code"`)}${F("Mobile code", "pc", "text", `inputmode="numeric" maxlength="6"`)}</div><p class="row" style="flex-wrap:wrap"><button class="btn p" onclick="L(this,'Verifying…',verifyReg)">Verify and finish</button><button class="btn" onclick="L(this,'Sending…',()=>resendReg('email'))">Resend email code</button><button class="btn" onclick="L(this,'Sending…',()=>resendReg('mobile'))">Resend mobile code</button><button class="btn" onclick="view=pend.kind=='org'?'org':'acc';R()">Back</button></p>`;
    if (view == "fp") b = `<h3>Forgot password</h3><p class="mu">Enter your registered email. We will send a 6-digit code to verify it.</p>${F("Email", "fe", "email")}<p class="row" style="flex-wrap:wrap"><button class="btn p" onclick="L(this,'Sending code…',fpSend)">Send code</button><button class="btn" onclick="view='in';R()">Back to sign in</button></p>`;
    if (view == "fr" && fp) b = `<h3>Reset password</h3><p class="mu">Enter the code sent to <b>${esc(fp.email)}</b> (valid 10 minutes), then choose a new password. If that email has an account, the code is on its way.</p>${fp.dev ? `<p class="bad">Development mode: email sending is not set up yet, so the code is printed in the server window (PowerShell).</p>` : ""}${F("Email code", "fcode", "text", `inputmode="numeric" maxlength="6" autocomplete="one-time-code"`)}${F("New password", "fn", "password")}${F("Confirm new password", "fc", "password")}<p class="row" style="flex-wrap:wrap"><button class="btn p" onclick="L(this,'Changing…',fpReset)">Change password</button><button class="btn" onclick="L(this,'Sending…',fpResend)">Resend code</button><button class="btn" onclick="view='in';R()">Back to sign in</button></p>`;
    return `<div class="auth"><div class="brand"><span class="logo">M</span>Medinexus</div><p class="mu">Medicine inventory for hospitals and medical stores.</p>${["ver", "fp", "fr"].includes(view) ? "" : `<div class="tabs">${t("in", "Sign in")}${t("org", "Register organization")}${t("acc", "Create account")}</div>`}<div class="card">${b}<div class="err" id="er"></div></div></div>`
}

/* ---------- views ---------- */
function stats() {
    const st = mine(S.stock), m = mine(S.meds);
    const low = m.filter(x => medQty(x.id) <= x.min), exp = st.filter(b => ["Expired", "Near expiry"].includes(bstat(b)) && b.qty > 0), rq = mine(S.reqs).filter(r => r.status == "Pending");
    return { st, m, low, exp, rq }
}
function dash() {
    const { low, exp } = stats(), ex = exp.filter(b => days(b.exp) < 0).length, nr = exp.length - ex, p = [];
    if (ex) p.push(`${ex} expired batch${ex == 1 ? "" : "es"}`);
    if (nr) p.push(`${nr} batch${nr == 1 ? "" : "es"} expiring within 90 days`);
    if (low.length) p.push(`${low.length} medicine${low.length == 1 ? "" : "s"} low on stock`);
    return (p.length ? `<div class="card ex"><div class="sh"><h3>Needs attention</h3></div><p>${p.join(" · ")}</p><button class="btn s" onclick="go('not')">View details</button></div>` : "") + dash0()
}
function dash0() {
    const { m, low, exp, rq } = stats();
    return `<div class="stats"><div class="stat"><b>${m.length}</b><span>Medicine types</span></div><div class="stat w"><b>${low.length}</b><span>Low stock</span></div><div class="stat e"><b>${exp.length}</b><span>Expiring or expired batches</span></div><div class="stat"><b>${rq.length}</b><span>Open requests</span></div></div>
 <div class="card"><h3>Low stock</h3>${low.length ? low.map(x => `<div class="n">${esc(x.name)} <span class="mu">${qd(x.id, medQty(x.id), 1)} left, alert below ${x.min} ${PL(x.min, mp(x).uu)}</span></div>`).join("") : '<p class="mu">Nothing below its reorder level.</p>'}</div>
 <div class="card"><h3>Expiry</h3>${exp.length ? exp.map(b => `<div class="n">${esc(med(b.med).name)} · ${esc(b.batch)} ${tag(bstat(b))} <span class="mu">${fd(b.exp)}</span></div>`).join("") : '<p class="mu">No batches close to expiry.</p>'}</div>
 <div class="card"><h3>Requests</h3>${rq.length ? rq.map(r => `<div class="n">${r.id} · ${esc(med(r.med).name)} × ${r.qty} <span class="mu">${r.urg} urgency</span></div>`).join("") : '<p class="mu">No pending requests.</p>'}</div>
 `
}
function cat() {
    const m = mine(S.meds);
    const form = isMgr() ? `<div class="card form"><div class="fh"><h3>Add medicine</h3><span class="mu">Entered once. It then appears in the catalogue for everyone.</span></div>
 <div class="fs"><h4>Basic details</h4><div class="g">${F("Brand / medicine name *", "mn", "text", 'placeholder="e.g. Paracetamol"')}${F("Manufacturer", "mc", "text", 'placeholder="e.g. Cipla"')}${sel("Dosage form", "mf", ["Tablet", "Capsule", "Syrup", "Ointment", "Injection", "Drops"])}${F("Strength / volume", "ms", "text", 'placeholder="650mg or 100ml"')}</div></div>
 <div class="fs"><h4>Packaging and stock rules</h4><div class="g">${sel("Pack type", "mpu", ["strip", "bottle", "box", "tube", "vial", "packet", "sachet"])}${F("Units in one pack *", "mup", "number", `min="1" value="1" oninput="mvp()"`)}${sel("Unit is counted as", "muu", ["tablet", "capsule", "ml", "g", "injection", "dose", "piece"])}${F("Storage condition", "mt", "text", 'placeholder="Below 25°C, dry place"')}${F("Alert when stock below (in units)", "mm", "number", 'min="0" placeholder="e.g. 200"')}</div><p class="mu hint" id="mv"></p></div>
 <div class="fa"><span class="err" id="er"></span><button class="btn p" onclick="addMed()">Add to catalogue</button></div></div>` : "";
    return form + `<div class="card">${tl("Medicine catalogue", "ct", "Search medicine")}<div class="sc"><table id="ct"><tr><th>ID</th><th>Name</th><th>Maker</th><th>Form</th><th>Strength</th><th>Pack</th><th>Storage</th><th>Alert below</th><th>In stock</th></tr>${m.map(x => `<tr data-n="${esc((x.name + " " + x.id + " " + (x.co || "")).toLowerCase())}"><td>${x.id}</td><td><b>${esc(x.name)}</b></td><td>${esc(x.co)}</td><td>${x.form}</td><td>${esc(x.str)}</td><td>${esc(x.pack)}</td><td>${esc(x.stor)}</td><td>${x.min} ${PL(x.min, mp(x).uu)}</td><td><b>${qd(x.id, medQty(x.id))}</b></td></tr>`).join("")}</table></div></div>`
}
function tl(t, id, ph) { return `<div class="tools"><h3>${t}</h3><div class="tb"><input type="search" placeholder="${ph}" aria-label="${ph}" oninput="rf(this.value,'${id}')"><button class="btn" onclick="exportXlsx()">Download Excel</button></div></div>` }
function rf(q, id) { QS[id] = q; document.querySelectorAll("#" + id + " tr[data-n]").forEach(r => r.style.display = r.dataset.n.includes(q.trim().toLowerCase()) ? "" : "none") }
function pv() {
    const e = $("pv"); if (!e) return; const p = mp(med(v("bm"))), m = +v("br"), d = +v("bx") || 0, c = +v("bc");
    if (!m) { e.textContent = ""; return } const s = m * (1 - d / 100);
    e.textContent = `Selling price per ${p.pu}: ₹${s.toFixed(2)}${d ? ` (customer saves ₹${(m - s).toFixed(2)})` : ""}${c ? ` · Profit per ${p.pu}: ₹${(s - c).toFixed(2)}` : ""}`
}
function filt(q) { document.querySelectorAll("#ct tr[data-n]").forEach(r => r.style.display = r.dataset.n.includes(q.toLowerCase()) ? "" : "none") }
function addMed() {
    if (!v("mn")) return err("Enter the medicine name."); const upp = Math.max(1, Math.round(+v("mup") || 1)), pu = v("mpu"), uu = v("muu");
    act(() => api("/meds", "POST", { name: v("mn"), co: v("mc"), form: v("mf"), str: v("ms"), pack: `1 ${pu} = ${upp} ${PL(upp, uu)}`, pu, uu, upp, stor: v("mt"), min: +v("mm") || 0 }))
}
function inv() {
    const st = mine(S.stock), mo = medOpts(), mg = isMgr();
    const form = mg ? `<div class="card form"><div class="fh"><h3>Record delivery</h3></div>${mo.length ? `
 <div class="fs"><h4>Medicine and batch</h4><div class="g">${sel("Medicine", "bm", mo)}${F("Batch / lot number *", "bb", "text", 'placeholder="e.g. B1234"')}${F("Manufactured on", "bd", "date")}${F("Expiry date *", "be", "date")}</div></div>
 <div class="fs"><h4>Quantity received</h4><div class="g">${F("How many *", "bq", "number", `min="1" placeholder="e.g. 100" oninput="kset('bm','bk','bq','qv')"`)}<div class="fld"><label for="bk">Counted in</label><select id="bk" onchange="kset('bm','bk','bq','qv')"></select></div></div><div class="pv" id="qv"></div></div>
 <div class="fs"><h4>Pricing (per pack, as printed)</h4><div class="g">${F("Purchase cost per pack (₹)", "bc", "number", `min="0" step="0.01" oninput="pv()"`)}${F("MRP per pack (₹)", "br", "number", `min="0" step="0.01" oninput="pv()"`)}${F("Discount % given to customer", "bx", "number", `min="0" max="100" oninput="pv()"`)}${F("Supplier", "bs", "text", 'placeholder="Supplier name"')}</div><div class="pv" id="pv"></div></div>
 <div class="fa"><span class="err" id="er"></span><button class="btn p" onclick="addBatch()">Add batch</button></div>` : '<p class="mu">Add medicines to the catalogue first.</p><div class="err" id="er"></div>'}</div>` : "";
    const upd = b => {
        const p = mp(med(b.med)); if (days(b.exp) < 0) return mg ? `<button class="btn s d" onclick="rmBatch('${b.id}')">Remove from store</button>` : '<span class="mu">Expired: do not dispense</span>';
        return `<div class="row"><input type="number" min="1" id="u${b.id}" aria-label="How many"><select id="k${b.id}" aria-label="Counted in"><option value="u">${PL(2, p.uu)}</option>${p.upp > 1 ? `<option value="p">${PL(2, p.pu)}</option>` : ""}</select><button class="btn s" onclick="adj('${b.id}',-1)">Dispense</button><button class="btn s" onclick="adj('${b.id}',1)">Add</button></div>`
    };
    return form + `<div class="card">${tl("Stock by batch", "it", "Search by medicine, batch or supplier")}<div class="sc"><table id="it"><tr><th>Medicine</th><th>Batch</th><th>Expiry</th><th>Quantity</th><th>MRP / pack</th><th>Discount</th><th>Selling / pack</th><th>Supplier</th><th>Status</th><th>Update</th></tr>${st.map(b => { const u = mp(med(b.med)).upp, mrp = b.mrp ? b.mrp * u : 0; return `<tr data-n="${esc((med(b.med).name + " " + b.batch + " " + (b.sup || "")).toLowerCase())}"><td><b>${esc(med(b.med).name)}</b></td><td>${esc(b.batch)}</td><td>${fd(b.exp)}</td><td>${qd(b.med, b.qty)}</td><td>${mrp ? "₹" + mrp.toFixed(2) : "-"}</td><td>${b.disc ? b.disc + "%" : "-"}</td><td>${mrp ? "₹" + (mrp * (1 - (b.disc || 0) / 100)).toFixed(2) : "-"}</td><td>${esc(b.sup)}</td><td>${tag(bstat(b))}</td><td>${upd(b)}</td></tr>` }).join("")}</table></div></div>`
}
function addBatch() {
    const p = mp(med(v("bm"))), q = Math.round(+v("bq") * mult("bm", "bk"));
    act(() => api("/stock", "POST", { med: v("bm"), batch: v("bb"), mfg: v("bd"), exp: v("be"), qty: q, cost: +((+v("bc")) / p.upp).toFixed(4), mrp: +((+v("br")) / p.upp).toFixed(4), disc: +v("bx"), sup: v("bs") }))
}
function adj(id, s) { const b = S.stock.find(x => x.id == id), p = mp(med(b.med)), k = $("k" + id), n = Math.round(+v("u" + id) * (k && k.value == "p" ? p.upp : 1)); if (!(n > 0)) return; act(() => api("/stock/" + id + "/adjust", "POST", { delta: s * n })) }
function bat() {
    const all = mine(S.stock).slice().sort((a, b) => new Date(a.exp) - new Date(b.exp)), inw = b => { const d = days(b.exp); return bf == "all" || (bf == "expired" ? d < 0 : d >= 0 && d <= +bf) }, st = all.filter(inw);
    const lab = bf == "all" ? "all batches" : bf == "expired" ? "expired batches" : `batches expiring within ${bf} days`;
    return `<div class="card">${tl("Batch and expiry tracking", "bt", "Search by medicine or batch")}${chips(bf, "setBf", true)}<p class="mu">Showing ${st.length} of ${all.length}: ${lab}.</p><div class="sc"><table id="bt"><tr><th>Medicine</th><th>Batch</th><th>Manufactured</th><th>Expiry</th><th>Days left</th><th>Quantity</th><th>Status</th><th></th></tr>${st.map(b => `<tr data-n="${esc((med(b.med).name + " " + b.batch).toLowerCase())}"><td><b>${esc(med(b.med).name)}</b></td><td>${esc(b.batch)}</td><td>${b.mfg ? fd(b.mfg) : "-"}</td><td>${fd(b.exp)}</td><td>${days(b.exp)}</td><td>${qd(b.med, b.qty)}</td><td>${tag(bstat(b))}</td><td>${days(b.exp) < 0 && isMgr() ? `<button class="btn s d" onclick="rmBatch('${b.id}')">Remove from store</button>` : ""}</td></tr>`).join("")}</table></div></div>`
}
const PRE = [5, 10, 30, 60, 90];
function chips(cur, fn, all) { return `<div class="chips">${all ? `<button class="chip ${cur == "all" ? "on" : ""}" onclick="${fn}('all')">All</button><button class="chip ${cur == "expired" ? "on" : ""}" onclick="${fn}('expired')">Expired</button>` : ""}${PRE.map(n => `<button class="chip ${cur == n ? "on" : ""}" onclick="${fn}(${n})">Within ${n} days</button>`).join("")}<span class="cust"><input type="number" min="1" max="365" id="${fn}c" placeholder="days" aria-label="Custom number of days"><button class="btn s" onclick="${fn}(Math.round(+v('${fn}c'))||0)">Apply</button></span></div>` }
function setBf(x) { if (x <= 0) return; bf = x; R() }
function setNf(x) { if (!(x > 0)) return; nf = x; R() }
function exsec(a, f) { if (!a.length && nf == 90) return ""; return `<div class="card nr"><div class="sh"><h3>Expiring within ${nf} days</h3><span class="pill">${a.length}</span></div>${chips(nf, "setNf", false)}${a.length ? a.map(f).join("") : '<p class="mu">Nothing expires in this period.</p>'}</div>` }
let alm = null;
function alertsCard(o) { const a = o.exp_alert || { on: true, days: [30, 10, 5] }; return `<div class="card"><h3>Email alerts</h3><div class="g"><div class="fld"><label for="ead">Alert before expiry (days, comma separated)</label><input id="ead" value="${esc((a.days || []).join(", "))}"></div><div class="fld"><label for="eao"><input type="checkbox" id="eao" ${a.on ? "checked" : ""} style="width:auto"> Send email alerts</label></div></div><p class="row" style="flex-wrap:wrap"><button class="btn p" onclick="L(this,'Saving…',saveAlerts)">Save alerts</button><button class="btn" onclick="L(this,'Sending…',testAlerts)">Send test email</button><span id="alm" class="${alm && alm.ok ? "ok" : "err"}">${alm ? esc(alm.t) : ""}</span></p></div>` }
function say(t, ok) { const s = $("alm"); if (s) { s.className = ok ? "ok" : "err"; s.textContent = t } }
async function saveAlerts() {
    const ds = v("ead").split(/[ ,]+/).filter(Boolean).map(Number);
    if (!ds.length || ds.some(n => !(n >= 1 && n <= 365))) return say("Enter days between 1 and 365, separated by commas.", false);
    try { await api("/org/alerts", "PATCH", { on: $("eao").checked, days: ds }); alm = { t: "Saved.", ok: true }; await load() } catch (e) { say(e.message, false) }
}
async function testAlerts() { try { const r = await api("/org/alerts/test", "POST"); say(!r.items ? "Nothing is low or close to expiry right now, so no email was sent." : (r.live ? "" : "Email sending is not set up (printed in the server log). ") + "Sent to: " + (r.sent.join(", ") || "nobody") + (r.failed.length ? ". FAILED: " + r.failed.map(f => f.to + " (" + f.why + ")").join("; ") : ""), !r.failed.length) } catch (e) { say(e.message, false) } }
function rmBatch(id) { const b = S.stock.find(x => x.id == id); if (!b || !confirm("Remove expired batch " + b.batch + " of " + med(b.med).name + " from the store? Its remaining " + qd(b.med, b.qty, 1) + " will be deleted from stock.")) return; act(() => api("/stock/" + id, "DELETE")) }
function reqsIn() {
    const r = mine(S.reqs), ST = { Pending: "Low", Rejected: "Expired", Approved: "Active", Fulfilled: "Active" };
    return `<div class="card form"><div class="fh"><h3>Request medicine</h3></div>${medOpts().length ? `<div class="fs"><div class="g">${sel("Medicine", "rm", medOpts())}${F("How many", "rq", "number", `min="1" oninput="kset('rm','rk','rq','rv')"`)}<div class="fld"><label for="rk">Counted in</label><select id="rk" onchange="kset('rm','rk','rq','rv')"></select></div>${sel("Urgency", "ru", ["Normal", "High", "Emergency"])}</div><div class="pv" id="rv"></div>${F("Note / reason", "rn")}</div><div class="fa"><span class="err" id="er"></span><button class="btn p" onclick="addReq()">Send request</button></div>` : '<p class="mu">No medicines in the catalogue yet.</p><div class="err" id="er"></div>'}</div>
 <div class="card"><h3>Requests</h3><div class="sc"><table><tr><th>ID</th><th>Medicine</th><th>Quantity</th><th>Urgency</th><th>Current stock</th><th>By</th><th>Date</th><th>Note</th><th>Status</th><th></th></tr>${r.slice().reverse().map(x => `<tr><td>${x.id}</td><td><b>${esc(med(x.med).name)}</b></td><td>${qd(x.med, x.qty)}</td><td>${x.urg}</td><td>${qd(x.med, medQty(x.med))}</td><td>${esc(x.by)}</td><td>${fd(x.t)}</td><td>${esc(x.note)}</td><td><span class="tag ${ST[x.status]}">${x.status}</span></td><td>${isMgr() && x.status == "Pending" ? `<button class="btn s" onclick="rs('${x.id}','Approved')">Approve</button> <button class="btn s d" onclick="rs('${x.id}','Rejected')">Reject</button>` : isMgr() && x.status == "Approved" ? `<button class="btn s" onclick="rs('${x.id}','Fulfilled')">Mark fulfilled</button>` : ""}</td></tr>`).join("")}</table></div></div>`
}
function addReq() { const n = +v("rq"); if (!(n > 0)) return err("Enter a quantity."); act(() => api("/reqs", "POST", { med: v("rm"), qty: Math.round(n * mult("rm", "rk")), urg: v("ru"), note: v("rn") })) }
let rt = "in";
function reqs() { const pend = (S.xreqs || []).filter(x => x.dir == "in" && x.status == "Pending").length, t = isMgr() ? `<div class="tabs"><button class="${rt == "in" ? "on" : ""}" onclick="rt='in';R()">Within my hospital</button><button class="${rt == "net" ? "on" : ""}" onclick="rt='net';R()">Nearby hospitals${pend ? " (" + pend + ")" : ""}</button></div>` : ""; return t + (isMgr() && rt == "net" ? netReq() : reqsIn()) }
async function loadHosp() {
    const s = $("xh"); if (!s) return; try {
        const r = await api("/network/hospitals?med=" + encodeURIComponent(v("xm"))), u = mp(med(v("xm"))).uu;
        s.innerHTML = r.hospitals.length ? r.hospitals.map(h => `<option value="${h.id}">${esc(h.name)} · ${esc(h.district || h.state || "")}${h.same_district ? "" : " (other district)"} · can share up to ${h.can_share} ${PL(h.can_share, u)}</option>`).join("") : '<option value="">No nearby hospital has spare stock of this medicine</option>'
    } catch (e) { s.innerHTML = '<option value="">Could not load hospitals: ' + esc(e.message) + '</option>' }
}
function addX() { const n = +v("xq"); if (!(n > 0)) return err("Enter a quantity."); if (!v("xh")) return err("Choose a hospital from the list."); act(() => api("/xreqs", "POST", { to: v("xh"), med: v("xm"), qty: Math.round(n * mult("xm", "xk")), urg: v("xu"), note: v("xn") })) }
function xa(id, a) { if (a == "deliver" && !confirm("Mark as shared? The units will be deducted from your stock and added to the requesting hospital.")) return; act(() => api("/xreqs/" + id, "PATCH", { action: a, reply: v("rp" + id) })) }
function netReq() {
    const X = S.xreqs || [], ST = { Pending: "Low", Accepted: "Active", Delivered: "Active", Declined: "Expired", Cancelled: "Expired" }, tg = x => `<span class="tag ${ST[x.status]}">${x.status}</span>`, qt = x => `${x.qty} ${PL(x.qty, x.unit || "unit")}`, ct = (e, a, p) => e || a || p ? `<div class="mu">${p ? "Hospital phone: " + esc(p) + "<br>" : ""}${esc(e)}${a ? " · " + esc(a) : ""}</div>` : "", out = X.filter(x => x.dir == "out"), inn = X.filter(x => x.dir == "in");
    const form = `<div class="card form"><div class="fh"><h3>Request from nearby hospitals</h3></div>${medOpts().length ? `<div class="fs"><div class="g">${sel("Medicine", "xm", medOpts())}${F("How many", "xq", "number", `min="1" oninput="kset('xm','xk','xq','xv')"`)}<div class="fld"><label for="xk">Counted in</label><select id="xk" onchange="kset('xm','xk','xq','xv')"></select></div>${sel("Priority", "xu", ["Normal", "High", "Emergency"])}</div><div class="pv" id="xv"></div><div class="g"><div class="fld"><label for="xh">Send to hospital</label><select id="xh"><option value="">Loading…</option></select></div>${F("Note", "xn", "text", 'placeholder="Why you need it"')}</div></div><div class="fa"><span class="err" id="er"></span><button class="btn p" onclick="addX()">Send request</button></div>` : '<p class="mu">Add medicines to the catalogue first.</p><div class="err" id="er"></div>'}</div>`;
    const so = `<div class="card"><h3>Sent to other hospitals</h3>${out.length ? `<div class="sc"><table><tr><th>Hospital</th><th>Medicine</th><th>Quantity</th><th>Priority</th><th>Date</th><th>Status</th><th>Reply and contact</th><th></th></tr>${out.map(x => `<tr><td><b>${esc(x.to_name)}</b><br><span class="mu">${esc(x.to_dist)}</span></td><td>${esc(x.med_name)} ${esc(x.med_str)}</td><td>${qt(x)}</td><td>${x.urg}</td><td>${fd(x.t)}</td><td>${tg(x)}</td><td>${esc(x.reply)}${ct(x.to_email, x.to_addr, x.to_phone)}</td><td>${x.status == "Pending" ? `<button class="btn s d" onclick="xa('${x.id}','cancel')">Cancel</button>` : ""}</td></tr>`).join("")}</table></div>` : '<p class="mu">Nothing sent yet.</p>'}</div>`;
    const si = `<div class="card"><h3>Received from other hospitals</h3>${inn.length ? `<div class="sc"><table><tr><th>From</th><th>Medicine</th><th>Quantity</th><th>Priority</th><th>Date</th><th>Note</th><th>Status</th><th>Action</th></tr>${inn.map(x => `<tr><td><b>${esc(x.from_name)}</b><br><span class="mu">${esc(x.from_dist)}</span></td><td>${esc(x.med_name)} ${esc(x.med_str)}</td><td>${qt(x)}</td><td>${x.urg}</td><td>${fd(x.t)}</td><td>${esc(x.note)}</td><td>${tg(x)}</td><td>${x.status == "Pending" ? `<input id="rp${x.id}" placeholder="Reply note" aria-label="Reply note" style="width:150px"> <button class="btn s p" onclick="xa('${x.id}','accept')">Accept</button> <button class="btn s d" onclick="xa('${x.id}','decline')">Decline</button>` : x.status == "Accepted" ? `${ct(x.from_email, x.from_addr, x.from_phone)}<button class="btn s p" onclick="xa('${x.id}','deliver')">Mark as shared</button>` : esc(x.reply)}</td></tr>`).join("")}</table></div>` : '<p class="mu">No requests from other hospitals.</p>'}</div>`;
    return form + si + so
}
function rs(id, s) { act(() => api("/reqs/" + id, "PATCH", { status: s })) }
function notes() {
    const { low, rq } = stats(), st = mine(S.stock).filter(b => b.qty > 0), mg = isMgr();
    const ex = st.filter(b => days(b.exp) < 0), nr = st.filter(b => days(b.exp) >= 0 && days(b.exp) <= +nf).sort((a, b) => new Date(a.exp) - new Date(b.exp));
    const pu = me.role == "admin" ? S.users.filter(u => u.status == "pending") : [], XR = S.xreqs || [], xi = mg ? XR.filter(x => x.dir == "in" && x.status == "Pending") : [], xo = mg ? XR.filter(x => x.dir == "out" && (x.status == "Accepted" || (x.status == "Declined" && Date.now() - new Date(x.upd || x.t) < 3 * D))) : [];
    const sec = (c, t, a, f) => a.length ? `<div class="card ${c}"><div class="sh"><h3>${t}</h3><span class="pill">${a.length}</span></div>${a.map(f).join("")}</div>` : "";
    const h = sec("ex", "Expired batches", ex, b => `<div class="n sp"><div><b>${esc(med(b.med).name)}</b> · batch ${esc(b.batch)}<br><span class="mu">Expired ${-days(b.exp)} day${-days(b.exp) == 1 ? "" : "s"} ago (${fd(b.exp)}) · ${qd(b.med, b.qty, 1)}</span></div>${mg ? `<button class="btn s d" onclick="rmBatch('${b.id}')">Remove from store</button>` : '<span class="mu">Ask the inventory head to remove it</span>'}</div>`)
        + exsec(nr, b => `<div class="n"><b>${esc(med(b.med).name)}</b> · batch ${esc(b.batch)}<br><span class="mu">Expires in ${days(b.exp)} day${days(b.exp) == 1 ? "" : "s"} (${fd(b.exp)}) · ${qd(b.med, b.qty, 1)}</span></div>`)
        + sec("lw", "Low stock", low, x => `<div class="n"><b>${esc(x.name)}</b><br><span class="mu">${qd(x.id, medQty(x.id), 1)} left. Alert level is ${x.min} ${PL(x.min, mp(x).uu)}.</span></div>`)
        + (mg ? sec("", "Medicine requests waiting", rq, r => `<div class="n sp"><div><b>${r.id}</b> · ${esc(med(r.med).name)} × ${qd(r.med, r.qty, 1)}<br><span class="mu">${esc(r.by)} · ${r.urg} urgency</span></div><button class="btn s" onclick="go('req')">Review</button></div>`) : "")
        + sec("", "Requests from other hospitals", xi, x => `<div class="n sp"><div><b>${esc(x.from_name)}</b> · ${esc(x.med_name)} × ${x.qty} ${PL(x.qty, x.unit || "unit")}<br><span class="mu">${x.urg} priority · ${esc(x.from_dist)}</span></div><button class="btn s" onclick="rt='net';go('req')">Review</button></div>`) + sec("", "Updates on your hospital requests", xo, x => `<div class="n sp"><div><b>${esc(x.to_name)}</b> ${x.status == "Accepted" ? "accepted" : "declined"} your request for ${esc(x.med_name)}<br><span class="mu">${esc(x.reply)}</span></div><button class="btn s" onclick="rt='net';go('req')">View</button></div>`) + sec("", "Members waiting for approval", pu, u => `<div class="n sp"><div><b>${esc(u.name)}</b><br><span class="mu">${rl(u.role)} · ${esc(u.email)}</span></div><button class="btn s" onclick="go('team')">Review in Team</button></div>`);
    return h || '<div class="card"><h3>Notifications</h3><p class="mu">All clear. Nothing needs your attention.</p></div>'
}
function ai() {
    const meds = mine(S.meds), stock = mine(S.stock), moves = mine(S.moves);
    if (!meds.length) return '<div class="card"><h3>AI insights</h3><p class="mu">Add medicines and record stock movements to see useful inventory insights.</p></div>';
    const today = new Date(); today.setHours(0,0,0,0);
    const dayKey = d => { const x=new Date(d); x.setHours(0,0,0,0); return x.getFullYear()+'-'+x.getMonth()+'-'+x.getDate(); };
    const validMoves = moves.map(a=>({...a,_date:new Date(a.t)})).filter(a=>!isNaN(a._date) && Number(a.qty)>0);
    const daily = Array.from({length:7},(_,i)=>{const d=new Date(today);d.setDate(today.getDate()-(6-i));return {label:d.toLocaleDateString('en-IN',{weekday:'short'}),value:validMoves.filter(a=>dayKey(a._date)===dayKey(d)).reduce((n,a)=>n+Number(a.qty||0),0)}});
    const weekly = Array.from({length:4},(_,i)=>{const end=new Date(today);end.setDate(today.getDate()-(3-i)*7+1);end.setHours(0,0,0,0);const begin=new Date(end);begin.setDate(end.getDate()-7);return {label:begin.toLocaleDateString('en-IN',{day:'numeric',month:'short'}),value:validMoves.filter(a=>a._date>=begin&&a._date<end).reduce((n,a)=>n+Number(a.qty||0),0)}});
    const totalQty=meds.reduce((n,m)=>n+medQty(m.id),0), lowRows=meds.filter(m=>medQty(m.id)<=Number(m.min||0)), outRows=meds.filter(m=>medQty(m.id)<=0), soonBatches=stock.filter(b=>days(b.exp)>=0&&days(b.exp)<=90);
    const last7=daily.reduce((n,x)=>n+x.value,0),last28=weekly.reduce((n,x)=>n+x.value,0),expValue=soonBatches.reduce((n,b)=>n+Number(b.qty||0)*Number(b.cost||0),0);
    const rows=meds.map(m=>{const q=medQty(m.id),used=validMoves.filter(a=>a.med==m.id&&Date.now()-a._date.getTime()<30*D).reduce((n,a)=>n+Number(a.qty||0),0),rate=used/30;return {m,q,rate,left:rate>0?Math.floor(q/rate):null}});
    const stat=(n,l,ico,cls='')=>`<div class="mn-kpi ${cls}"><span class="mn-kpi-icon">${ico}</span><div><b>${n}</b><small>${l}</small></div></div>`;
    const bars=(items,colorLabel)=>{const max=Math.max(1,...items.map(x=>x.value)),slot=620/items.length;return `<div class="mn-bars">${items.map(x=>`<div class="mn-bar-col"><b>${x.value.toLocaleString('en-IN')}</b><div class="mn-bar-track"><i style="height:${Math.max(3,x.value/max*100)}%"></i></div><small>${esc(x.label)}</small></div>`).join('')}</div>`};
    const stockRows=meds.map(m=>({m,q:Math.max(0,medQty(m.id)),min:Math.max(0,Number(m.min||0))})).sort((a,b)=>a.q-b.q).slice(0,10);
    const maxStock=Math.max(1,...stockRows.map(x=>Math.max(x.q,x.min)));
    const stockChart=stockRows.length?`<div class="mn-stock-list">${stockRows.map(x=>{const pct=Math.min(100,x.q/maxStock*100),mark=Math.min(100,x.min/maxStock*100),status=x.q<=0?'Out of stock':x.q<=x.min?'Reorder needed':'Healthy';return `<div class="mn-stock-row"><div class="mn-stock-name"><b>${esc(x.m.name)}</b><span class="${x.q<=x.min?'mn-low':''}">${x.q.toLocaleString('en-IN')} units</span></div><div class="mn-stock-track"><i style="width:${pct}%"></i><em style="left:${mark}%" title="Minimum alert level"></em></div><small>${status} · Alert level ${x.min}</small></div>`}).join('')}</div><p class="mn-legend"><i></i> Current stock <em></em> Minimum reorder level</p>`:'<p class="mu">No stock records yet.</p>';
    const alerts=[];
    if(outRows.length)alerts.push(`<div class="mn-alert danger"><b>${outRows.length} medicine(s) out of stock</b><span>${outRows.map(x=>esc(x.name)).join(', ')}</span></div>`);
    if(lowRows.length)alerts.push(`<div class="mn-alert warn"><b>${lowRows.length} medicine(s) at or below alert level</b><span>${lowRows.map(x=>esc(x.name)).join(', ')}</span></div>`);
    if(soonBatches.length)alerts.push(`<div class="mn-alert info"><b>${soonBatches.length} batch(es) expiring within 90 days</b><span>Recorded purchase value: ₹${Math.round(expValue).toLocaleString('en-IN')}</span></div>`);
    if(!alerts.length)alerts.push('<div class="mn-alert good"><b>Inventory looks healthy</b><span>No low-stock or near-expiry alerts based on the recorded data.</span></div>');
    const table=rows.slice().sort((a,b)=>(a.left??99999)-(b.left??99999)).map(r=>`<tr><td><b>${esc(r.m.name)}</b></td><td>${r.q.toLocaleString('en-IN')}</td><td>${r.rate.toFixed(1)}</td><td>${r.left===null?'—':r.left+' days'}</td><td>${r.q<=Number(r.m.min||0)?'<span class="tag Low">Reorder</span>':'<span class="tag Active">Healthy</span>'}</td></tr>`).join('');
    return `<style>
    .mn-ai{display:grid;gap:18px;color:var(--tx)}.mn-ai .mn-head{padding:8px 2px 2px}.mn-ai .mn-head h2{margin:0;font-size:27px;letter-spacing:-.5px}.mn-ai .mn-sub{font-size:13px;color:var(--mu);margin:5px 0 0}.mn-ai .mn-kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}.mn-ai .mn-kpi{background:var(--card,white);border:1px solid var(--bd);border-radius:14px;padding:15px;display:flex;align-items:center;gap:12px;min-width:0;box-shadow:0 3px 14px #17324d08}.mn-ai .mn-kpi-icon{width:40px;height:40px;border-radius:12px;display:grid;place-items:center;background:#e8f4f3;color:#117b70;font-size:19px;flex:none}.mn-ai .mn-kpi b{display:block;font-size:23px;line-height:1.2}.mn-ai .mn-kpi small{display:block;color:var(--mu);font-size:12px;margin-top:4px}.mn-ai .mn-section-head{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;margin-bottom:10px}.mn-ai .mn-section-head h3{margin:0}.mn-ai .mn-grid{display:grid;grid-template-columns:1fr 1fr;gap:16px}.mn-ai .mn-panel{min-width:0}.mn-ai .mn-bars{height:205px;display:flex;align-items:stretch;gap:10px;padding:16px 5px 0}.mn-ai .mn-bar-col{flex:1;min-width:0;display:flex;flex-direction:column;align-items:center;gap:7px}.mn-ai .mn-bar-col>b{font-size:12px}.mn-ai .mn-bar-track{height:145px;width:min(38px,70%);background:#eef2f4;border-radius:9px 9px 4px 4px;display:flex;align-items:flex-end;overflow:hidden}.mn-ai .mn-bar-track i{display:block;width:100%;border-radius:8px 8px 3px 3px;background:linear-gradient(180deg,#24a394,#126f68)}.mn-ai .mn-bar-col small{font-size:11px;color:var(--mu);white-space:nowrap}.mn-ai .mn-stock-list{display:grid;gap:15px;margin-top:14px}.mn-ai .mn-stock-name{display:flex;justify-content:space-between;gap:12px;font-size:13px;margin-bottom:6px}.mn-ai .mn-stock-name span{font-weight:700}.mn-ai .mn-stock-name .mn-low{color:#b54736}.mn-ai .mn-stock-track{height:13px;border-radius:20px;background:#edf1f3;position:relative;overflow:visible}.mn-ai .mn-stock-track i{height:100%;display:block;border-radius:20px;background:linear-gradient(90deg,#168579,#24a394)}.mn-ai .mn-stock-track em{position:absolute;top:-5px;height:23px;width:3px;background:#c4473b;transform:translateX(-50%);border-radius:3px}.mn-ai .mn-stock-row>small{display:block;color:var(--mu);font-size:11px;margin-top:5px}.mn-ai .mn-legend{display:flex;align-items:center;gap:7px;color:var(--mu);font-size:11px;margin:16px 0 0}.mn-ai .mn-legend i,.mn-ai .mn-legend em{width:12px;height:12px;border-radius:3px;background:#168579;display:inline-block}.mn-ai .mn-legend em{width:3px;border-radius:0;background:#c4473b;margin-left:9px}.mn-ai .mn-alerts{display:grid;gap:9px}.mn-ai .mn-alert{padding:12px 14px;border-radius:11px;border:1px solid var(--bd);display:grid;gap:3px}.mn-ai .mn-alert span{font-size:13px;color:var(--mu)}.mn-ai .mn-alert.danger{border-left:4px solid #c4473b}.mn-ai .mn-alert.warn{border-left:4px solid #d58b25}.mn-ai .mn-alert.info{border-left:4px solid #3689bd}.mn-ai .mn-alert.good{border-left:4px solid #16856f}.mn-ai .mn-note{font-size:11px;color:var(--mu);margin-top:10px}@media(max-width:760px){.mn-ai .mn-kpis{grid-template-columns:repeat(2,minmax(0,1fr))}.mn-ai .mn-grid{grid-template-columns:1fr}.mn-ai .mn-kpi{padding:11px}.mn-ai .mn-kpi b{font-size:19px}}
    </style><div class="mn-ai">
      <div class="mn-head"><h2>AI insights</h2><p class="mn-sub">A clear view of stock health, dispensing activity and what needs attention.</p></div>
      <div class="mn-kpis">${stat(totalQty.toLocaleString('en-IN'),'Total units in stock','▦')}${stat(last7.toLocaleString('en-IN'),'Dispensed · last 7 days','↗')}${stat(lowRows.length,'At/below reorder level','⚑','warn')}${stat(soonBatches.length,'Batches expiring · 90 days','◷')}</div>
      <div class="card mn-panel"><div class="mn-section-head"><div><h3>Stock against alert level</h3><p class="mn-sub">Current stock compared with each medicine’s minimum reorder level.</p></div><span class="pill">Top 10 medicines</span></div>${stockChart}</div>
      <div class="mn-grid">
        <div class="card mn-panel"><div class="mn-section-head"><div><h3>Daily update</h3><p class="mn-sub">Recorded stock movement · last 7 days</p></div><b>${last7.toLocaleString('en-IN')} units</b></div>${bars(daily)}</div>
        <div class="card mn-panel"><div class="mn-section-head"><div><h3>Weekly update</h3><p class="mn-sub">Recorded stock movement · last 4 weeks</p></div><b>${last28.toLocaleString('en-IN')} units</b></div>${bars(weekly)}</div>
      </div>
      <div class="card"><div class="mn-section-head"><div><h3>Action required</h3><p class="mn-sub">Alerts based on available stock, reorder levels and expiry dates.</p></div></div><div class="mn-alerts">${alerts.join('')}</div></div>
      <div class="card"><div class="mn-section-head"><div><h3>Medicine-wise stock forecast</h3><p class="mn-sub">Estimated using recorded movement over the last 30 days.</p></div></div><div class="sc"><table><thead><tr><th>Medicine</th><th>In stock</th><th>Avg. units/day</th><th>Estimated stock left</th><th>Status</th></tr></thead><tbody>${table}</tbody></table></div><p class="mn-note">Forecasts are estimates, not guarantees. Charts and totals depend on the movements recorded in MediNexus.</p></div>
    </div>`;
}
function team() {
    const us = S.users, L = S.log, u0 = us.find(u => u.id == tf), cnt = n => L.filter(l => l.who == n).length, ST = { approved: "Active", pending: "Low", rejected: "Expired" };
    const rows = us.map(u => `<tr${u.id == tf ? ' class="hl"' : ''}><td><div class="row"><span class="av sm">${esc(ini(u.name))}</span><b>${esc(u.name)}</b>${u.id == me.id ? ' <span class="mu">(you)</span>' : ''}</div></td><td>${esc(u.email)}</td><td>${esc(u.phone) || "-"}</td><td>${rl(u.role)}</td><td><span class="tag ${ST[u.status]}">${u.status}</span></td><td>${u.last ? new Date(u.last).toLocaleString("en-IN") : "-"}</td><td>${cnt(u.name)}</td><td><button class="btn s p" onclick="viewAct('${u.id}')">View activity</button>${u.id != me.id ? ` ${u.status != "approved" ? `<button class="btn s" onclick="mem('${u.id}','approved')">Approve</button> ` : ""}${u.status != "rejected" ? `<button class="btn s d" onclick="mem('${u.id}','rejected')">Reject</button>` : ""} <button class="btn s d" onclick="delMem('${u.id}')">Delete</button>` : ""}</td></tr>`).join("");
    let det = "";
    if (u0) {
        const ev = L.filter(l => l.who == u0.name), c = re => ev.filter(l => re.test(l.a)).length;
        det = `<div class="card"><div class="prof"><span class="av big">${esc(ini(u0.name))}</span><div><h3>${esc(u0.name)}</h3><span class="mu">${rl(u0.role)} · ${esc(u0.email)}${u0.phone ? " · " + esc(u0.phone) : ""}</span></div></div><div class="stats" style="margin:14px 0 0"><div class="stat"><b>${ev.length}</b><span>Actions logged</span></div><div class="stat w"><b>${c(/^Dispensed/)}</b><span>Dispensed</span></div><div class="stat"><b>${c(/^(Received|Added \d)/)}</b><span>Stock added</span></div><div class="stat"><b>${c(/^(Requested|REQ-)/)}</b><span>Request actions</span></div></div></div>`
    }
    const ev = L.filter(l => !u0 || l.who == u0.name).slice().reverse().slice(0, 60), dot = a => /^Dispensed/.test(a) ? "w" : /^(Received|Added)/.test(a) ? "o" : /^Signed/.test(a) ? "m" : "";
    return `<div class="card"><h3>Members</h3>${us.length ? `<div class="sc"><table><tr><th>Member</th><th>Email</th><th>Contact</th><th>Role</th><th>Status</th><th>Last sign in</th><th>Actions</th><th></th></tr>${rows}</table></div>` : '<p class="mu">No members yet. Share your ORGID.</p>'}</div>${det}
 <div class="card" id="act"><div class="tools"><h3>${u0 ? "Activity of " + esc(u0.name) : "Activity of all members"}</h3><select id="tfs" aria-label="Filter by member" onchange="setTf(this.value)"><option value="">All members</option>${us.map(u => `<option value="${u.id}"${u.id == tf ? " selected" : ""}>${esc(u.name)}</option>`).join("")}</select></div>
 ${ev.length ? ev.map(l => `<div class="ev"><span class="dot ${dot(l.a)}"></span><div><div>${u0 ? "" : `<b>${esc(l.who)}</b> · `}${esc(l.a)}</div><span class="mu">${new Date(l.t).toLocaleString("en-IN")}</span></div></div>`).join("") : '<p class="mu">No activity recorded yet.</p>'}<p class="mu">Shows the latest 100 events across the organization.</p></div>`
}
function ovw() {
    const st = S.stock, live = st.filter(b => days(b.exp) >= 0), gone = st.filter(b => days(b.exp) < 0), near = live.filter(b => days(b.exp) <= 90);
    const c = b => b.cost || 0, sp = b => (b.mrp || 0) * (1 - (b.disc || 0) / 100), sm = (a, f) => a.reduce((s, b) => s + b.qty * f(b), 0), sum = a => a.reduce((s, b) => s + b.qty, 0), inr = n => "₹" + Math.round(n).toLocaleString("en-IN");
    const sold = S.moves.filter(m => Date.now() - new Date(m.t) < 30 * D), avg = id => { const a = st.filter(b => b.med == id && b.mrp); return a.length ? a.reduce((s, b) => s + sp(b), 0) / a.length : 0 };
    const rc = s => S.reqs.filter(r => r.status == s).length, uc = (r, s) => S.users.filter(u => u.role == r && u.status == s).length, stat = (k, n, l) => `<div class="stat ${k}"><b>${n}</b><span>${l}</span></div>`;
    const rows = S.meds.map(m => { const bs = st.filter(b => b.med == m.id), lv = bs.filter(b => days(b.exp) >= 0), ex = bs.filter(b => days(b.exp) < 0); return `<tr><td><b>${esc(m.name)}</b></td><td>${bs.length}</td><td>${qd(m.id, sum(lv))}</td><td>${inr(sm(lv, c))}</td><td>${inr(sm(lv, sp))}</td><td>${ex.length ? `<span class="bad">${qd(m.id, sum(ex), 1)}</span>` : "-"}</td></tr>` }).join("");
    const sup = {}; live.forEach(b => { const k = b.sup || "Unknown", s = sup[k] = sup[k] || { n: 0, u: 0, v: 0 }; s.n++; s.u += b.qty; s.v += b.qty * c(b) });
    return `<h3 class="sech">Money</h3><div class="stats">${stat("", inr(sm(live, c)), "Stock value at purchase cost")}${stat("", inr(sm(live, sp)), "Stock value at selling price")}${stat("", inr(sm(live, sp) - sm(live, c)), "Expected profit on stock")}${stat("e", inr(sm(gone, c)), "Lost to expiry (at cost)")}${stat("w", inr(sm(near, c)), "Expiring in 90 days (at cost)")}${stat("", inr(sold.reduce((s, m) => s + m.qty * avg(m.med), 0)), "Dispensed, last 30 days (estimate)")}</div>
 <h3 class="sech">Counts</h3><div class="stats">${stat("", S.meds.length, "Medicine types")}${stat("", st.length, "Batches in store")}${stat("", sum(live).toLocaleString("en-IN"), "Units in stock")}${stat("e", gone.length, "Expired batches")}${stat("w", near.length, "Batches expiring in 90 days")}${stat("", sold.reduce((s, m) => s + m.qty, 0).toLocaleString("en-IN"), "Units dispensed, 30 days")}</div>
 <div class="card"><h3>By medicine</h3><div class="sc"><table><tr><th>Medicine</th><th>Batches</th><th>In stock</th><th>Value at cost</th><th>Value at selling price</th><th>Expired</th></tr>${rows || '<tr><td colspan="6" class="mu">No medicines yet.</td></tr>'}</table></div></div>
 <div class="g2"><div class="card"><h3>By supplier</h3>${Object.keys(sup).length ? `<div class="sc"><table><tr><th>Supplier</th><th>Batches</th><th>Units</th><th>Value at cost</th></tr>${Object.keys(sup).map(k => `<tr><td>${esc(k)}</td><td>${sup[k].n}</td><td>${sup[k].u.toLocaleString("en-IN")}</td><td>${inr(sup[k].v)}</td></tr>`).join("")}</table></div>` : '<p class="mu">No stock yet.</p>'}</div>
 <div class="card"><h3>Requests and members</h3>${kv([["Requests pending", rc("Pending")], ["Requests approved", rc("Approved")], ["Requests fulfilled", rc("Fulfilled")], ["Requests rejected", rc("Rejected")], ["Admins", uc("admin", "approved")], ["Inventory heads", uc("inventory", "approved")], ["Pharmacy staff", uc("staff", "approved")], ["Waiting approval", S.users.filter(u => u.status == "pending").length]])}</div></div>
 <p class="mu">Values use the purchase cost and MRP entered with each delivery. Dispensed value is an estimate at the medicine's average selling price.</p>`
}
function setTf(x) { tf = x; R() }
function viewAct(id) { tf = id; R(); const a = $("act"); if (a) a.scrollIntoView({ behavior: "smooth" }) }
function kv(a) { return `<dl class="kv">${a.map(x => `<dt>${x[0]}</dt><dd>${esc(x[1] || "-")}</dd>`).join("")}</dl>` }
function prof() {
    const o = S.org || {};
    return `<div class="card prof"><span class="av big">${esc(ini(me.name))}</span><div><h3>${esc(me.name)}</h3><span class="tag Active">${rl(me.role)}</span><div class="mu" style="margin-top:6px">${esc(me.email)}${me.phone ? " · " + esc(me.phone) : ""}</div></div></div>
 <div class="card"><h3>Organization</h3>${kv([["Name", o.name]].concat(me.role == "admin" ? [["ORGID", o.code], ["License no.", o.lic], ["Email", o.email], ["Hospital contact number", o.phone]] : [], [["Address", o.addr], ["State", o.state], ["District", o.dist]]))}</div>${me.role == "admin" ? alertsCard(o) : ""}`
}
function sq(q) {
    const r = $("sr"); q = q.trim().toLowerCase(); if (!q) { r.hidden = true; return }
    const hits = S.meds.filter(m => (m.name + " " + m.id + " " + (m.co || "")).toLowerCase().includes(q) || S.stock.some(b => b.med == m.id && String(b.batch).toLowerCase().includes(q))).slice(0, 8); r.hidden = false;
    r.innerHTML = hits.length ? hits.map(m => { const bs = S.stock.filter(b => b.med == m.id && b.qty > 0), ex = bs.map(b => b.exp).sort()[0]; return `<button class="hit" onclick="go('inv')"><b>${esc(m.name)}</b><span class="mu">${m.id} · ${esc(m.form || "")} ${esc(m.str || "")}</span><span>${qd(m.id, medQty(m.id), 1)} in stock · ${bs.length} batch${bs.length == 1 ? "" : "es"}${ex ? " · earliest expiry " + fd(ex) : ""}</span></button>` }).join("") : '<div class="hit mu">No matching medicine.</div>'
}
document.addEventListener("click", e => { const r = $("sr"); if (r && !e.target.closest(".gs")) r.hidden = true });
function delMem(id) { const u = S.users.find(x => x.id == id); if (!u || !confirm("Delete " + u.name + "? They will lose access. Their past activity stays in the log.")) return; act(() => api("/users/" + id, "DELETE")) }
function mem(id, s) { act(() => api("/users/" + id, "PATCH", { status: s })) }

/* ---------- ordering & prescription ---------- */
window.MN_ORD_TAB = "ordering"; // "ordering" | "prescription"
window.MN_RX_PREVIEW = null;
window.MN_RX_REQUESTS = [];
window.MN_TRACK_ID = null;

async function refreshOrders() {
    try {
        // Load normal medicine orders and standalone prescription requests together.
        const [orders, prescriptions] = await Promise.all([
            api("/orders"),
            api("/prescription-requests")
        ]);

        window.MN_ORDERS = orders.orders || [];
        window.MN_DELIVERY = orders.delivery_people || [];
        window.MN_RX_REQUESTS = prescriptions.requests || [];
        R();
    } catch (e) {
        err(e.message);
    }
}

function openRxSide(id) {
    const o = (window.MN_ORDERS || []).find(x => String(x.id) === String(id));
    if (!o || !o.prescription) return;
    window.MN_RX_PREVIEW = {
        code: o.order_code || o.id,
        customer: o.customer_name || "Customer",
        url: o.prescription
    };
    R();
}

function openPrescriptionRequest(id) {
    const r = (window.MN_RX_REQUESTS || []).find(x => String(x.id) === String(id));
    if (!r || !r.prescription || !r.prescription.data) {
        return err("Prescription file is not available. Refresh and try again.");
    }

    window.MN_RX_PREVIEW = {
        code: r.request_code || r.id,
        customer: r.customer_name || "Customer",
        url: r.prescription.data,
        type: r.prescription.type || ""
    };
    R();
}

async function updatePrescriptionRequest(id, status) {
    const field = $("rxmsg_" + id);
    const message = field ? field.value.trim() : "";

    try {
        await api("/prescription-requests/" + encodeURIComponent(id), "PATCH", {
            status: status,
            message: message
        });
        alert("Prescription request updated successfully.");
        await refreshOrders();
    } catch (e) {
        err(e.message);
    }
}

function closeRxSide() {
    window.MN_RX_PREVIEW = null;
    R();
}

function toggleTrack(id) {
    window.MN_TRACK_ID = (window.MN_TRACK_ID === id) ? null : id;
    R();
}

function isHomeOrder(o) {
    return /home|delivery/i.test(o.delivery_type || "");
}

function orderCenter() {
    const all = window.MN_ORDERS || [];
    const rxRequests = window.MN_RX_REQUESTS || [];
    const sub = window.MN_ORD_TAB || "ordering";
    const rxOrders = all.filter(o => !!o.prescription);
    const list = sub === "prescription" ? rxOrders : all;
    const prev = window.MN_RX_PREVIEW;

    const statusTag = s => {
        const c = /accept|deliver|collect|ready/i.test(s) ? "Active"
            : /reject|cancel/i.test(s) ? "Expired"
            : "Low";
        return `<span class="tag ${c}">${esc(s)}</span>`;
    };

    const topTabs = `
        <div class="tools" style="margin-bottom:14px">
            <div class="tabs" style="margin:0">
                <button class="${sub === "ordering" ? "on" : ""}" onclick="window.MN_ORD_TAB='ordering';R()">Ordering (${all.length})</button>
                <button class="${sub === "prescription" ? "on" : ""}" onclick="window.MN_ORD_TAB='prescription';R()">Prescription (${rxOrders.length + rxRequests.length})</button>
            </div>
            <button class="btn" onclick="refreshOrders()">Refresh</button>
        </div>`;

    const cards = list.length ? list.map(o => {
        const home = isHomeOrder(o);
        const st = o.status || "Pending";
        const trackOpen = window.MN_TRACK_ID === o.id;
        const logs = o.tracking_updates || o.tracking || o.location_logs || [];

        const itemsTable = (o.items || []).length
            ? `<div class="sc">
                <table>
                    <tr><th>Medname / detail</th><th style="width:90px">Qty</th></tr>
                    ${(o.items || []).map(x => `
                        <tr>
                            <td><b>${esc(x.name || "Medicine")}</b>${x.strength || x.detail ? ` <span class="mu">(${esc(x.strength || x.detail)})</span>` : ""}</td>
                            <td><b>${esc(x.quantity ?? "-")}</b> ${esc(x.unit || "")}</td>
                        </tr>`).join("")}
                </table>
               </div>`
            : `<p class="mu">Prescription-only request</p>`;

        const rxBtn = o.prescription
            ? `<button class="btn s" onclick="openRxSide('${esc(o.id)}')">View prescription</button>`
            : "";

        const actionBtns = `
            <div class="ord-acts">
                <button class="btn s p" onclick="orderStatus('${esc(o.id)}','Accepted')">Accept</button>
                <button class="btn s" onclick="orderStatus('${esc(o.id)}','Packed')">Packed</button>
                <button class="btn s" onclick="orderStatus('${esc(o.id)}','Shipped')">Shipped</button>
                <label class="btn s" style="margin:0;cursor:pointer">Packing photo<input type="file" accept="image/*" hidden onchange="packingPhoto('${esc(o.id)}',this)"></label>
                ${rxBtn}
                ${home
                    ? `<button class="btn s" onclick="toggleTrack('${esc(o.id)}')">Delivery track</button>`
                    : `<button class="btn s p" onclick="orderStatus('${esc(o.id)}','Collected')">Update after collect</button>`
                }
                <button class="btn s d" style="margin-left:auto" onclick="orderStatus('${esc(o.id)}','Rejected')">Reject</button>
            </div>`;

        const trackPanel = (home && trackOpen) ? `
            <div class="alt" style="margin-top:12px">
                <b>Delivery Track (${esc(o.order_code || o.id)})</b>
                <p class="mu">Current status: <b>${esc(st)}</b>${o.delivery_name ? ` · Delivery Person: <b>${esc(o.delivery_name)}</b>` : ""}</p>
                ${logs.length
                    ? logs.map(l => `<div class="n"><b>${esc(l.location || l.status || "Update")}</b> <span class="mu">· ${l.at || l.time ? new Date(l.at || l.time).toLocaleString("en-IN") : ""}</span></div>`).join("")
                    : `<p class="mu">No tracking updates yet.</p>`}
            </div>` : "";

        if (sub === "prescription") {
            return `
                <article class="ord-card">
                    <div class="ord-head">
                        <div>
                            <b style="font-size:15.5px">Order ID: ${esc(o.order_code || o.id)}</b>
                            <div class="mu">${esc(o.customer_name || "Customer")} · ${esc(o.customer_phone || "")}</div>
                        </div>
                        ${statusTag(st)}
                    </div>
                    <div class="ord-meta">
                        <div><strong>Type</strong>${home ? "Home Delivery" : "Collect"}</div>
                        ${home ? `<div><strong>Address</strong>${esc(o.delivery_address || "Not provided")}</div>` : ""}
                    </div>
                    <div style="margin:8px 0">
                        <button class="btn s" onclick="openRxSide('${esc(o.id)}')">View prescription</button>
                    </div>
                    ${actionBtns}
                    ${trackPanel}
                </article>`;
        }

        const availTxt = (o.available || []).map(x => `${x.name} (${x.available_quantity})`).join(", ") || "None";
        const unavailTxt = (o.unavailable || []).map(x => `${x.name} (req ${x.quantity}, avail ${x.available_quantity})`).join(", ") || "None";

        return `
            <article class="ord-card">
                <div class="ord-head">
                    <div>
                        <b style="font-size:15.5px">Order no / ID: ${esc(o.order_code || o.id)}</b>
                        <div class="mu">${esc(o.customer_name || "Customer")} · ${esc(o.customer_phone || "")}</div>
                    </div>
                    ${statusTag(st)}
                </div>

                <div class="ord-meta">
                    <div><strong>Type</strong>${home ? "Home Delivery" : "Collect"}</div>
                    ${home ? `<div><strong>Delivery Address</strong>${esc(o.delivery_address || "Not provided")}</div>` : ""}
                    <div><strong>Available in Stock</strong><span class="ok">${esc(availTxt)}</span></div>
                    <div><strong>Unavailable / Short</strong><span class="${unavailTxt === "None" ? "mu" : "bad"}">${esc(unavailTxt)}</span></div>
                </div>

                ${itemsTable}
                ${actionBtns}
                ${trackPanel}
            </article>`;
    }).join("") : (sub === "ordering" ? `<div class="card"><p class="mu">No customer orders have arrived yet.</p></div>` : "");

    const requestCards = sub === "prescription" && rxRequests.length
        ? rxRequests.map(r => {
            const rid = esc(r.id);
            const rstatus = r.status || "Submitted";
            const created = r.created_at ? new Date(r.created_at).toLocaleString("en-IN") : "";
            const fileType = (r.prescription && r.prescription.type) || "";
            return `
                <article class="ord-card">
                    <div class="ord-head">
                        <div>
                            <b style="font-size:15.5px">Request ID: ${esc(r.request_code || r.id)}</b>
                            <div class="mu">${esc(r.customer_name || "Customer")} · ${esc(r.customer_phone || "")}</div>
                        </div>
                        ${statusTag(rstatus)}
                    </div>
                    <div class="ord-meta">
                        <div><strong>File</strong>${esc(r.file_name || (r.prescription && r.prescription.name) || "Prescription")}</div>
                        <div><strong>Submitted</strong>${esc(created)}</div>
                        <div><strong>Email</strong>${esc(r.customer_email || "Not provided")}</div>
                    </div>
                    ${r.note ? `<div class="alt" style="margin-top:10px"><b>Customer note</b><p>${esc(r.note)}</p></div>` : ""}
                    <div class="ord-acts" style="margin-top:12px">
                        <button class="btn s p" onclick="openPrescriptionRequest('${rid}')">View prescription</button>
                        <button class="btn s" onclick="updatePrescriptionRequest('${rid}','Under Review')">Under Review</button>
                        <button class="btn s" onclick="updatePrescriptionRequest('${rid}','Ready for Document Collection')">Ready for Collection</button>
                        <button class="btn s d" onclick="updatePrescriptionRequest('${rid}','Rejected')">Reject</button>
                    </div>
                    <div class="fld" style="margin-top:10px">
                        <label for="rxmsg_${rid}">Message to customer (optional)</label>
                        <textarea id="rxmsg_${rid}" rows="2" placeholder="Add a message for the customer">${esc(r.message || "")}</textarea>
                    </div>
                </article>`;
        }).join("") : "";

    const noPrescriptionItems = sub === "prescription" && !rxOrders.length && !rxRequests.length
        ? `<div class="card"><p class="mu">No prescription requests have arrived yet.</p></div>`
        : "";

    const rightSideRx = prev ? `
        <aside class="rx-box">
            <div class="ord-head">
                <div>
                    <h3>Prescription</h3>
                    <span class="mu">${esc(prev.code)} · ${esc(prev.customer)}</span>
                </div>
                <button class="btn s" onclick="closeRxSide()">Close</button>
            </div>
            ${prev.type === "application/pdf"
                ? `<iframe src="${esc(prev.url)}" title="Prescription PDF" style="width:100%;height:70vh;border:1px solid var(--bd);border-radius:8px"></iframe>`
                : `<img src="${esc(prev.url)}" alt="Prescription preview">`}
            <div style="margin-top:10px;text-align:right">
                <a class="btn s" href="${esc(prev.url)}" target="_blank" rel="noopener">Open full file</a>
            </div>
        </aside>` : "";

    return `
        ${topTabs}
        <div class="ord-grid ${prev ? "split" : ""}">
            <div>${cards}${requestCards}${noPrescriptionItems}</div>
            ${rightSideRx}
        </div>`;
}

async function orderStatus(id, status) {
    try {
        await api("/orders/" + id, "PATCH", { status });
        await refreshOrders();
    } catch (e) {
        err(e.message);
    }
}

async function packingPhoto(id, input) {
    const f = input.files && input.files[0];
    if (!f) return;
    if (f.size > 3 * 1024 * 1024) return err("Choose an image smaller than 3 MB.");
    const rd = new FileReader();
    rd.onload = async () => {
        try {
            await api("/orders/" + id, "PATCH", { packing_photo: rd.result });
            await refreshOrders();
        } catch (e) {
            err(e.message);
        }
    };
    rd.readAsDataURL(f);
}

/* ---------- delivery person dashboard ---------- */
window.MN_DELIVERIES = [];
window.MN_DELIVERY_ERROR = "";

async function refreshDeliveryOrders(render = true) {
    try {
        const d = await api("/delivery/orders");
        window.MN_DELIVERIES = d.orders || [];
        window.MN_DELIVERY_ERROR = "";

        if (render && me && me.role === "delivery") R();
    } catch (e) {
        window.MN_DELIVERY_ERROR = e.message;
        if (render && me && me.role === "delivery") R();
        else throw e;
    }
}

async function claimParcelById() {
    const parcelId = v("dp_parcel_id");
    if (!parcelId) return err("Enter the Order / Parcel ID.");
    try {
        await api("/delivery/claim", "POST", { parcel_id: parcelId, status: "Shipped" });
        if ($("dp_parcel_id")) $("dp_parcel_id").value = "";
        await refreshDeliveryOrders();
    } catch (e) {
        err(e.message);
    }
}

async function addDeliveryLocation(id) {
    const loc = v("loc_" + id);
    if (!loc) return err("Enter current location.");
    try {
        await api("/delivery/orders/" + encodeURIComponent(id), "PATCH", {
            location: loc,
            time: now()
        });
        await refreshDeliveryOrders();
    } catch (e) {
        err(e.message);
    }
}

async function markOutForDelivery(id) {
    try {
        await api("/delivery/orders/" + encodeURIComponent(id), "PATCH", {
            status: "Out for delivery",
            time: now()
        });
        await refreshDeliveryOrders();
    } catch (e) {
        err(e.message);
    }
}

async function verifyDeliveryOtp(id) {
    const otp = v("otp_" + id);
    if (!otp) return err("Enter customer OTP.");
    try {
        await api("/delivery/orders/" + encodeURIComponent(id), "PATCH", {
            status: "Delivered",
            otp: otp,
            time: now()
        });
        await refreshDeliveryOrders();
    } catch (e) {
        err(e.message);
    }
}

function deliveryStatsHeader(ongoingCount, completedCount) {
    return `
        <div class="tools">
            <h3>Delivery Summary</h3>
            <button class="btn" onclick="refreshDeliveryOrders()">Refresh</button>
        </div>
        <div class="stats">
            <div class="stat w">
                <b>${ongoingCount}</b>
                <span>Ongoing deliveries</span>
            </div>
            <div class="stat">
                <b>${completedCount}</b>
                <span>Completed deliveries</span>
            </div>
        </div>`;
}

function deliveryCenter() {
    const orders = window.MN_DELIVERIES || [];

    if (window.MN_DELIVERY_ERROR) {
        return `
            <div class="card">
                <h3>Could not load deliveries</h3>
                <p class="err">${esc(window.MN_DELIVERY_ERROR)}</p>
                <button class="btn p" onclick="refreshDeliveryOrders()">Try again</button>
            </div>`;
    }

    const ongoing = orders.filter(o => !["Delivered", "Cancelled", "Rejected"].includes(o.status));
    const completed = orders.filter(o => o.status === "Delivered");

    const addParcelCard = `
        <div class="card form">
            <div class="fh">
                <h3>Add Order / Parcel ID</h3>
            </div>
            <div class="fs">
                <div class="g">
                    ${F("Order ID", "dp_parcel_id", "text", 'placeholder="e.g. MN-261207-A32AEB"')}
                </div>
            </div>
            <div class="fa">
                <span class="err" id="er"></span>
                <button class="btn p" onclick="claimParcelById()">Add & Mark Shipped</button>
            </div>
        </div>`;

    const cards = ongoing.length ? ongoing.map(o => {
        const st = o.status || "Shipped";
        const logs = o.location_logs || [];
        const isOut = st === "Out for delivery";

        const checkpoints = logs.map(l => {
            const tStr = l.time ? new Date(l.time).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit" }) : "";
            return `
                <div style="display:flex;flex-direction:column;align-items:center;z-index:1;max-width:95px;text-align:center">
                    <span style="width:11px;height:11px;border-radius:50%;background:var(--pr);border:2px solid var(--card);box-shadow:0 0 0 1.5px var(--pr)"></span>
                    <span style="font-size:11.5px;font-weight:600;margin-top:5px;line-height:1.15">${esc(l.location || "")}</span>
                    <span class="mu" style="font-size:10.5px">${tStr}</span>
                </div>`;
        }).join("");

        const progressLine = `
            <div style="margin:16px 0 8px;padding:14px 12px;border:1px solid var(--bd);border-radius:10px;background:var(--bg)">
                <div class="mu" style="text-align:center;font-size:11.5px;margin-bottom:10px">update location with time</div>
                <div style="position:relative;display:flex;align-items:flex-start;justify-content:space-between;padding:0 10px">
                    <div style="position:absolute;top:9px;left:24px;right:24px;height:3px;background:${isOut ? "var(--pr)" : "var(--bd)"};z-index:0"></div>

                    <div style="display:flex;flex-direction:column;align-items:center;z-index:1">
                        <span style="width:18px;height:18px;border-radius:50%;background:var(--pr);border:3px solid var(--card);box-shadow:0 0 0 2px var(--pr)"></span>
                        <b style="font-size:12px;margin-top:6px">Shipped</b>
                    </div>

                    ${checkpoints}

                    <div style="display:flex;flex-direction:column;align-items:center;z-index:1">
                        <span style="width:18px;height:18px;border-radius:50%;background:${isOut ? "var(--pr)" : "var(--card)"};border:3px solid var(--card);box-shadow:0 0 0 2px ${isOut ? "var(--pr)" : "var(--mu)"}"></span>
                        <b style="font-size:12px;margin-top:6px;color:${isOut ? "var(--tx)" : "var(--mu)"}">Out for delivery</b>
                    </div>
                </div>
            </div>`;

        return `
            <article class="ord-card">
                <div class="ord-head">
                    <div>
                        <b style="font-size:15.5px">Order ID: ${esc(o.order_code || o.id)}</b>
                        <div class="mu">Address / Contact</div>
                    </div>
                    <span class="tag Low">${esc(st)}</span>
                </div>

                <div class="ord-meta">
                    <div><strong>Customer & Contact</strong>${esc(o.customer_name || "Customer")} · ${esc(o.customer_phone || "Not provided")}</div>
                    <div><strong>Delivery Address</strong>${esc(o.delivery_address || "Not provided")}</div>
                </div>

                <div class="fs">
                    <h4>Location & Transit</h4>
                    <div class="row" style="gap:8px;flex-wrap:wrap;align-items:flex-end">
                        <div style="flex:1;min-width:200px">
                            ${F("Update location", "loc_" + esc(o.id), "text", 'placeholder="Enter current location"')}
                        </div>
                        <button class="btn" onclick="addDeliveryLocation('${esc(o.id)}')">Update location</button>
                    </div>

                    ${progressLine}

                    ${!isOut ? `
                        <div style="margin-top:10px;text-align:right">
                            <button class="btn p" onclick="markOutForDelivery('${esc(o.id)}')">Out for delivery</button>
                        </div>` : ""}
                </div>

                <div class="fs" style="margin-bottom:0">
                    <h4>Complete Delivery</h4>
                    <div class="row" style="gap:8px;flex-wrap:wrap;align-items:flex-end">
                        <div style="flex:1;min-width:180px">
                            ${F("Enter OTP", "otp_" + esc(o.id), "text", 'inputmode="numeric" maxlength="6" placeholder="----"')}
                        </div>
                        <button class="btn p" onclick="verifyDeliveryOtp('${esc(o.id)}')">Success · Delivered</button>
                    </div>
                </div>
            </article>`;
    }).join("") : `
        <div class="card">
            <h3>No ongoing deliveries</h3>
            <p class="mu">Enter an Order ID above after collecting the parcel to start tracking.</p>
        </div>`;

    return `
        ${deliveryStatsHeader(ongoing.length, completed.length)}
        ${addParcelCard}
        ${cards}`;
}

function deliveryCompletedCenter() {
    const orders = window.MN_DELIVERIES || [];
    const ongoing = orders.filter(o => !["Delivered", "Cancelled", "Rejected"].includes(o.status));
    const completed = orders.filter(o => o.status === "Delivered");

    const rows = completed.length ? completed.map(o => `
        <article class="ord-card">
            <div class="ord-head">
                <div>
                    <b style="font-size:15.5px">Order ID: ${esc(o.order_code || o.id)}</b>
                    <div class="mu">${esc(o.customer_name || "Customer")} · ${esc(o.customer_phone || "")}</div>
                </div>
                <span class="tag Active">Delivered</span>
            </div>
            <div class="ord-meta" style="margin-bottom:0">
                <div><strong>Delivery Address</strong>${esc(o.delivery_address || "Not provided")}</div>
                <div><strong>Completed On</strong>${o.delivered_at ? new Date(o.delivered_at).toLocaleString("en-IN") : "Completed"}</div>
            </div>
        </article>`).join("") : `
        <div class="card">
            <h3>No completed orders yet</h3>
            <p class="mu">Orders verified with OTP will appear here.</p>
        </div>`;

    return `
        ${deliveryStatsHeader(ongoing.length, completed.length)}
        ${rows}`;
}

function R() {
    if (!me) {
        $("app").innerHTML = authUI();
        return;
    }

    const o = S.org || {};

    /*
- Delivery Person: a separate role-based dashboard in this same page.
- Inventory, stock, expiry, alerts and hospital navigation are not rendered.
     */
    if (me.role === "delivery") {
        const N = [
            ["delivery", "▣", "Ongoing Deliveries"],
            ["delivery_done", "✓", "Completed Orders"]
        ];
        const PR = ["prof", "◉", "Profile"];
        const V = {
            delivery: deliveryCenter,
            delivery_done: deliveryCompletedCenter,
            prof: prof
        };
        const T = {
            delivery: "Ongoing Deliveries",
            delivery_done: "Completed Orders",
            prof: "Profile"
        };

        if (!V[tab]) tab = "delivery";

        const btn = x => `
            <button class="${tab === x[0] ? "on" : ""}" onclick="go('${x[0]}')">
                <i aria-hidden="true">${x[1]}</i>${x[2]}
            </button>`;

        $("app").innerHTML = `
            <div class="shell">
                <aside class="side">
                    <div class="brand">
                        <span class="logo">M</span>Medinexus
                    </div>

                    <nav class="nav" aria-label="Delivery navigation">
                        ${N.map(btn).join("")}
                        <div class="nsep">Account</div>
                        ${btn(PR)}
                    </nav>

                    <button class="me" onclick="go('prof')">
                        <span class="av">${esc(ini(me.name))}</span>
                        <span>
                            <b>${esc(me.name)}</b><br>
                            <small>Delivery Person</small>
                        </span>
                    </button>
                </aside>

                <main class="main">
                    <div class="bar">
                        <div>
                            <h2>${T[tab]}</h2>
                            <span class="mu">${esc(o.name || "")}</span>
                        </div>
                        <div class="row">
                            <button class="btn" onclick="out()">Sign out</button>
                        </div>
                    </div>

                    ${V[tab]()}
                </main>
            </div>`;

        return;
    }

    /*
- Existing hospital dashboard for Admin, Staff and Inventory.
- Its navigation and rendering are retained.
     */
    const n = notes().match(/class="n/g)?.length || 0;

    const N = [
        ["dash", "▦", "Dashboard"],
        ["cat", "✚", "Medicine catalogue"],
        ["inv", "▤", "Inventory"],
        ["bat", "◷", "Batch & expiry"],
        ["req", "⇄", "Requests"],
        ["not", "◔", "Notifications"],
        ["ai", "✦", "AI insights"]
    ];

    if (["admin", "staff", "inventory"].includes(me.role)) {
        N.splice(5, 0, ["ord", "▣", "Ordering & Prescription"]);
    }

    if (me.role === "admin") {
        N.splice(1, 0, ["ovw", "◈", "Overview"]);
        N.push(["team", "☰", "Team"]);
    }

    const PR = ["prof", "◉", "Profile"];
    const V = {
        dash, ovw, cat, inv, bat,
        req: reqs,
        ord: orderCenter,
        not: notes,
        ai, team, prof
    };
    const T = {};

    N.concat([PR]).forEach(x => T[x[0]] = x[2]);

    if (!V[tab]) tab = "dash";

    const btn = x => `
        <button class="${tab === x[0] ? "on" : ""}" onclick="go('${x[0]}')">
            <i aria-hidden="true">${x[1]}</i>${x[2]}
            ${x[0] === "not" && n ? `<span class="cnt">${n}</span>` : ""}
        </button>`;

    $("app").innerHTML = `
        <div class="shell">
            <aside class="side">
                <div class="brand">
                    <span class="logo">M</span>Medinexus
                </div>
                <nav class="nav" aria-label="Main">
                    ${N.map(btn).join("")}
                    <div class="nsep">Account</div>
                    ${btn(PR)}
                </nav>
                <button class="me" onclick="go('prof')">
                    <span class="av">${esc(ini(me.name))}</span>
                    <span>
                        <b>${esc(me.name)}</b><br>
                        <small>${rl(me.role)}</small>
                    </span>
                </button>
            </aside>

            <main class="main">
                <div class="bar">
                    <div>
                        <h2>${T[tab] || ""}</h2>
                        <span class="mu">${esc(o.name || "")}</span>
                    </div>
                    <div class="row">
                        <button class="btn" onclick="out()">Sign out</button>
                    </div>
                </div>
                ${V[tab]()}
            </main>
        </div>`;

    const bm = $("bm");
    if (bm) {
        bm.onchange = () => {
            kset("bm", "bk", "bq", "qv");
            pv();
        };
        kset("bm", "bk", "bq", "qv");
    }

    const rm = $("rm");
    if (rm) {
        rm.onchange = () => kset("rm", "rk", "rq", "rv");
        kset("rm", "rk", "rq", "rv");
    }

    if ($("mpu")) {
        $("mpu").onchange = $("muu").onchange = mvp;
        mvp();
    }

    const xm = $("xm");
    if (xm) {
        xm.onchange = () => {
            kset("xm", "xk", "xq", "xv");
            loadHosp();
        };
        kset("xm", "xk", "xq", "xv");
        loadHosp();
    }
}

(async () => {
    if (TK) {
        try {
            await load();
            return;
        } catch (e) {
            TK = null;
        }
    }
    R();
})();