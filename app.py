import base64, hashlib, hmac, io, math, os, random, re, secrets, smtplib, ssl, threading, time
import urllib.parse, urllib.request
import datetime as dt
from email.message import EmailMessage
from functools import wraps

import jwt
from bson import ObjectId
from dotenv import load_dotenv
from flask import Flask, g, jsonify, request, send_file
from openpyxl import Workbook
from openpyxl.styles import Font
from pymongo import MongoClient
from werkzeug.security import check_password_hash, generate_password_hash

load_dotenv()
URI = os.getenv("MONGODB_URI")
SECRET = os.getenv("JWT_SECRET", "dev-secret")
if not URI:
    raise SystemExit("Set MONGODB_URI in .env (see .env.example)")

client = MongoClient(URI, serverSelectionTimeoutMS=15000)
db = client[os.getenv("DATABASE_NAME", "MediNexus")]


def ensure_indexes():
    specs = [("users", "email", True), ("orgs", "code", True), ("meds", "org", False), ("stock", "org", False),
             ("reqs", "org", False), ("moves", "org", False), ("log", "org", False),
             ("xreqs", "from_org", False), ("xreqs", "to_org", False),
             ("meds", [("org", 1), ("code", 1)], True), ("reqs", [("org", 1), ("code", 1)], True)]
    for coll, field, unique in specs:
        try:
            db[coll].create_index(field, unique=unique)
        except Exception as e:
            print("Index warning on %s.%s: %s" % (coll, field, str(e)[:90]))


ensure_indexes()

app = Flask(__name__, static_folder="static", static_url_path="")
MGR = ("admin", "inventory")


class Err(Exception):
    def __init__(self, msg, code=400):
        self.msg, self.code = msg, code


@app.errorhandler(Err)
def handle_err(e):
    return jsonify(error=e.msg), e.code


@app.errorhandler(Exception)
def handle_any(e):
    from werkzeug.exceptions import HTTPException
    if isinstance(e, HTTPException):
        return jsonify(error=e.description), e.code
    try:
        from pymongo.errors import PyMongoError
        is_db = isinstance(e, PyMongoError)
    except Exception:
        is_db = False
    if is_db:
        print("DATABASE ERROR:", type(e).__name__, "-", str(e)[:110])
        return jsonify(error="Cannot reach the database. In MongoDB Atlas open Security > Network Access and add "
                             "your current IP address (it changes when you change network), then try again."), 503
    print("SERVER ERROR:", repr(e)[:300])
    return jsonify(error="Server error: " + str(e)[:200]), 500


def now():
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def days(d):
    try:
        return math.ceil((dt.datetime.strptime(d[:10], "%Y-%m-%d") - now()).total_seconds() / 86400)
    except Exception:
        return 9999


def clean(d, id=None):
    o = {k: (v.isoformat() + "Z" if isinstance(v, dt.datetime) else v)
         for k, v in d.items() if k not in ("_id", "org", "pw")}
    o["id"] = id or str(d["_id"])
    return o


def log(u, action):
    db.log.insert_one({"org": u["org"], "who": u["name"], "a": action, "t": now()})


def auth(*roles):
    def deco(f):
        @wraps(f)
        def wrapper(*a, **k):
            try:
                p = jwt.decode(request.headers.get("Authorization", "").replace("Bearer ", ""),
                               SECRET, algorithms=["HS256"])
                u = db.users.find_one({"_id": ObjectId(p["id"])})
                if u and u.get("pwd_at") and p.get("iat", 0) < int(u["pwd_at"].replace(tzinfo=dt.timezone.utc).timestamp()):
                    raise ValueError("password changed since this session started")
            except Exception:
                raise Err("Please sign in again.", 401)
            if not u or u["status"] != "approved":
                raise Err("Access denied.", 401)
            if roles and u["role"] not in roles:
                raise Err("Your role cannot do this.", 403)
            g.u = u
            return f(*a, **k)
        return wrapper
    return deco


@app.route("/")
def index():
    return app.send_static_file("index.html")


# ---------- sending codes and emails ----------
# Email uses SMTP (SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASS, SMTP_FROM in .env).
# SMS uses SMS_PROVIDER = twilio | fast2sms (see .env.example). Without settings the app runs in
# development mode and prints codes/emails in this window instead of sending them.
LAST_EMAIL_ERROR = {"msg": ""}


def email_live():
    return bool(os.getenv("SMTP_HOST"))


def sms_live():
    return (os.getenv("SMS_PROVIDER") or "console").lower() != "console"


def send_email(to, subject, body):
    if not email_live():
        print("\n[DEV EMAIL to %s] %s\n%s\n" % (to, subject, body))
        return True
    try:
        msg = EmailMessage()
        msg["Subject"], msg["To"] = subject, to
        msg["From"] = os.getenv("SMTP_FROM") or os.getenv("SMTP_USER")
        msg.set_content(body)
        host, port = os.getenv("SMTP_HOST"), int(os.getenv("SMTP_PORT") or 587)
        with (smtplib.SMTP_SSL(host, port, timeout=20) if port == 465 else smtplib.SMTP(host, port, timeout=20)) as s:
            if port != 465:
                s.starttls(context=ssl.create_default_context())
            if os.getenv("SMTP_USER"):
                s.login(os.getenv("SMTP_USER"), os.getenv("SMTP_PASS") or "")
            s.send_message(msg)
        print("EMAIL sent to", to)
        return True
    except Exception as e:
        LAST_EMAIL_ERROR["msg"] = type(e).__name__ + ": " + str(e)[:120]
        print("EMAIL ERROR to %s:" % to, LAST_EMAIL_ERROR["msg"])
        return False


def send_sms(to, text):
    prov = (os.getenv("SMS_PROVIDER") or "console").lower()
    if prov == "console":
        print("\n[DEV SMS to %s] %s\n" % (to, text))
        return True
    try:
        if prov == "twilio":
            sid, tok = os.getenv("TWILIO_SID"), os.getenv("TWILIO_TOKEN")
            data = urllib.parse.urlencode({"To": to, "From": os.getenv("TWILIO_FROM"), "Body": text}).encode()
            req = urllib.request.Request("https://api.twilio.com/2010-04-01/Accounts/%s/Messages.json" % sid, data=data)
            req.add_header("Authorization", "Basic " + base64.b64encode(("%s:%s" % (sid, tok)).encode()).decode())
        elif prov == "fast2sms":
            if not to.startswith("+91"):
                raise ValueError("Fast2SMS sends to Indian (+91) numbers only")
            q = urllib.parse.urlencode({"authorization": os.getenv("FAST2SMS_KEY"), "route": "otp",
                                        "variables_values": re.search(r"\d{6}", text).group(0),
                                        "numbers": to[-10:], "flash": 0})
            req = urllib.request.Request("https://www.fast2sms.com/dev/bulkV2?" + q)
        else:
            raise ValueError("Unknown SMS_PROVIDER " + prov)
        urllib.request.urlopen(req, timeout=20).read()
        return True
    except Exception as e:
        print("SMS ERROR:", str(e)[:150])
        return False


def norm_phone(p, label="Phone number"):
    s = re.sub(r"[\s\-().]", "", p or "")
    if s.startswith("00"):
        s = "+" + s[2:]
    if not s.startswith("+"):
        d = re.sub(r"\D", "", s)
        if len(d) == 12 and d.startswith("91"):
            d = d[2:]
        if len(d) == 11 and d.startswith("0"):
            d = d[1:]
        if len(d) != 10:
            raise Err(label + ": enter a 10-digit number, or start with the country code like +91.")
        s = "+91" + d
    if not re.fullmatch(r"\+\d{8,15}", s):
        raise Err(label + " is not valid.")
    return s


OTP_TTL = 600


def otp_hash(pid, code):
    return hashlib.sha256((SECRET + str(pid) + code).encode()).hexdigest()


def new_otp():
    return "%06d" % secrets.randbelow(10 ** 6)


def deliver(kind_email, kind_phone, p, ec=None, pc=None):
    if ec and not send_email(p["email"], "Your Medinexus verification code",
                             "Your Medinexus email verification code is %s.\nIt expires in 10 minutes. If you did not ask for it, ignore this email." % ec):
        raise Err("The EMAIL code could not be sent. Check the SMTP settings in your .env file "
                  "(the exact reason is printed in the server window), or leave SMTP_HOST empty for development mode.")
    if pc and not send_sms(p["mobile"], "Medinexus verification code: %s (valid 10 minutes)" % pc):
        raise Err("The MOBILE code could not be sent. Check SMS_PROVIDER and its keys in your .env file "
                  "(the exact reason is printed in the server window), or set SMS_PROVIDER=console for development mode.")
    return True


# ---------- expiry email alerts ----------
def digest_lines(items):
    groups = {}
    for b, m, d, t in items:
        groups.setdefault(t, []).append((b, m, d))
    out = []
    for t in sorted(groups):
        out.append("EXPIRED" if t < 0 else "Within %d days" % t)
        for b, m, d in sorted(groups[t], key=lambda x: x[2]):
            when = "expired %d day(s) ago" % -d if d < 0 else ("expires today" if d == 0 else "expires in %d day(s)" % d)
            out.append("  - %s, batch %s, %s (%s), %d units" % (m["name"] if m else b["med"], b["batch"], when, b["exp"], b["qty"]))
        out.append("")
    return "\n".join(out)


def alert_recipients(o):
    """Main (organization) email first, then every approved admin and inventory head. Duplicates removed."""
    seen, out = set(), []
    for a in [o.get("email")] + [u.get("email") for u in db.users.find({"org": o["_id"], "status": "approved"}) if u.get("role") in MGR]:
        a = (a or "").strip().lower()
        if a and a not in seen:
            seen.add(a)
            out.append(a)
    return out


def run_alerts(org_id=None, force=False, only=None):
    result = {"sent": [], "failed": [], "items": 0}
    for o in db.orgs.find({"_id": org_id} if org_id else {}):
        cfg = o.get("exp_alert") or {"on": True, "days": [30, 10, 5]}
        if not cfg.get("on") and not force:
            continue
        ths = sorted(int(x) for x in (cfg.get("days") or [30, 10, 5]))
        meds = {m["code"]: m for m in db.meds.find({"org": o["_id"]})}
        stock = list(db.stock.find({"org": o["_id"]}))
        live = {}
        for b in stock:
            if days(b["exp"]) >= 0:
                live[b["med"]] = live.get(b["med"], 0) + b["qty"]
        items = []
        for b in stock:
            if b["qty"] <= 0:
                continue
            d = days(b["exp"])
            t = -1 if d < 0 else next((x for x in ths if d <= x), None)
            if t is None:
                continue
            last = b.get("alerted_t")
            if not force and last is not None and last <= t:
                continue  # already alerted at this window or a tighter one
            items.append((b, meds.get(b["med"]), d, t))
        low = []
        for m in meds.values():
            q, mn = live.get(m["code"], 0), (m.get("min") or 0)
            is_low = mn > 0 and q <= mn
            if is_low and (force or not m.get("low_alerted")):
                low.append((m, q))
            elif not is_low and m.get("low_alerted"):
                db.meds.update_one({"_id": m["_id"]}, {"$set": {"low_alerted": False}})
        if not items and not low:
            continue
        parts = ["Hello,", "", "These need attention at %s:" % o["name"], ""]
        if low:
            parts.append("LOW STOCK")
            parts += ["  - %s: %d %s left (alert level %d)" % (m["name"], q, m.get("uu") or "units", m.get("min") or 0) for m, q in low]
            parts.append("")
        if items:
            parts.append(digest_lines(items))
        parts.append("Open Medinexus > Notifications for details.")
        body = "\n".join(parts)
        subject = "Medinexus: stock and expiry alert for %s" % o["name"]
        ok_any = False
        for a in ([only] if only else alert_recipients(o)):
            if send_email(a, subject, body):
                result["sent"].append(a)
                ok_any = True
            else:
                result["failed"].append({"to": a, "why": LAST_EMAIL_ERROR["msg"]})
        result["items"] += len(items) + len(low)
        if ok_any and not force:
            for b, m, d, t in items:
                db.stock.update_one({"_id": b["_id"]}, {"$set": {"alerted_t": t}})
            for m, q in low:
                db.meds.update_one({"_id": m["_id"]}, {"$set": {"low_alerted": True}})
    return result


run_expiry_alerts = run_alerts


def alert_loop():
    while True:
        try:
            run_alerts()
        except Exception as e:
            print("Expiry alert job error:", str(e)[:120])
        time.sleep(3600)


def insert_coded(coll, prefix, doc):
    """Insert with the next MED-001 / REQ-001 style code. If two people add at the same moment and get the
    same code, the unique index rejects one of them and it simply tries the next number."""
    from pymongo.errors import DuplicateKeyError
    for _ in range(10):
        doc["code"] = "%s-%03d" % (prefix, db[coll].count_documents({"org": doc["org"]}) + 1)
        try:
            db[coll].insert_one(dict(doc))
            return doc["code"]
        except DuplicateKeyError:
            continue
    raise Err("The system is busy. Please try again.", 503)


_hits = {}


def client_ip():
    return request.headers.get("X-Forwarded-For", "").split(",")[0].strip() or request.remote_addr or "?"


def rate(key, limit, window):
    """Simple per-server limit so nobody can hammer sign-in or flood email/SMS."""
    n = time.time()
    if len(_hits) > 5000:
        _hits.clear()
    q = [x for x in _hits.get(key, []) if n - x < window]
    if len(q) >= limit:
        _hits[key] = q
        raise Err("Too many attempts. Please wait a few minutes and try again.", 429)
    q.append(n)
    _hits[key] = q


def clean_phone(p):
    p = (p or "").strip()
    digits = [c for c in p if c.isdigit()]
    if not (7 <= len(digits) <= 15) or any(c not in "0123456789+-() " for c in p):
        raise Err("Enter a valid contact number (7 to 15 digits).")
    return p


# ---------- accounts ----------
def find_pending(pid):
    p = db.pending.find_one({"_id": pid or ""})
    if not p or p["exp"] < now():
        raise Err("This verification has expired. Please register again.")
    return p


@app.post("/api/register/start")
def register_start():
    rate("reg:" + client_ip(), 8, 600)
    b = request.get_json() or {}
    kind = b.get("kind")
    email = (b.get("email") or "").strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise Err("Enter a valid email address.")
    pw = b.get("password") or ""
    if len(pw) < 6:
        raise Err("Password needs at least 6 characters.")
    if db.users.find_one({"email": email}):
        raise Err("This email already has an account.")
    mobile = norm_phone(b.get("mobile"), "Mobile number")
    data = {"email": email, "mobile": mobile, "pw": generate_password_hash(pw)}
    if kind == "org":
        if not (b.get("name") and b.get("lic")):
            raise Err("Fill in the hospital name and registration number.")
        data.update(name=b["name"].strip(), lic=b["lic"].strip(), addr=b.get("addr"), state=b.get("state"),
                    dist=b.get("dist"), hphone=norm_phone(b.get("hphone"), "Hospital contact number"))
    elif kind == "user":
        org = db.orgs.find_one({"code": (b.get("orgCode") or "").strip().upper()})
        if not org:
            raise Err("ORGID not found. Ask your admin for the code.")
        if b.get("role") not in ("admin", "inventory", "staff") or not (b.get("name") or "").strip():
            raise Err("Enter your name and choose a role.")
        data.update(name=b["name"].strip(), org=org["_id"], role=b["role"])
    else:
        raise Err("Unknown registration type.")
    db.pending.delete_many({"exp": {"$lt": now()}})
    db.pending.delete_many({"email": email})
    pid, ec, pc = secrets.token_urlsafe(16), new_otp(), new_otp()
    p = {"_id": pid, "kind": kind, "data": data, "email": email, "mobile": mobile, "eh": otp_hash(pid, ec),
         "ph": otp_hash(pid, pc), "exp": now() + dt.timedelta(seconds=OTP_TTL), "tries": 0, "resends": 0, "sent": now()}
    db.pending.insert_one(p)
    try:
        deliver(True, True, p, ec, pc)
    except Err:
        db.pending.delete_one({"_id": pid})
        raise
    return jsonify(pid=pid, email=email, mobile=mobile, dev=not (email_live() and sms_live()))


@app.post("/api/register/resend")
def register_resend():
    b = request.get_json() or {}
    p = find_pending(b.get("pid"))
    if (now() - p["sent"]).total_seconds() < 60:
        raise Err("Please wait a minute before asking for a new code.")
    if p["resends"] >= 5:
        raise Err("Too many resend requests. Please register again.")
    which = b.get("which")
    ec = new_otp() if which in ("email", "both") else None
    pc = new_otp() if which in ("mobile", "both") else None
    upd = {"sent": now(), "resends": p["resends"] + 1, "exp": now() + dt.timedelta(seconds=OTP_TTL)}
    if ec:
        upd["eh"] = otp_hash(p["_id"], ec)
    if pc:
        upd["ph"] = otp_hash(p["_id"], pc)
    if not (ec or pc):
        raise Err("Choose which code to resend.")
    deliver(True, True, p, ec, pc)
    db.pending.update_one({"_id": p["_id"]}, {"$set": upd})
    return jsonify(ok=True)


@app.post("/api/register/verify")
def register_verify():
    rate("ver:" + client_ip(), 40, 600)
    b = request.get_json() or {}
    p = find_pending(b.get("pid"))
    if p["tries"] >= 5:
        db.pending.delete_one({"_id": p["_id"]})
        raise Err("Too many wrong attempts. Please register again.")
    ok_e = hmac.compare_digest(p["eh"], otp_hash(p["_id"], (b.get("email_code") or "").strip()))
    ok_p = hmac.compare_digest(p["ph"], otp_hash(p["_id"], (b.get("phone_code") or "").strip()))
    if not (ok_e and ok_p):
        db.pending.update_one({"_id": p["_id"]}, {"$inc": {"tries": 1}})
        raise Err(("The email code is wrong. " if not ok_e else "") + ("The mobile code is wrong. " if not ok_p else "")
                  + "%d attempt(s) left." % max(4 - p["tries"], 0))
    d = p["data"]
    db.pending.delete_one({"_id": p["_id"]})
    if db.users.find_one({"email": d["email"]}):
        raise Err("This email already has an account.")
    verified = {"email": True, "mobile": True}
    if p["kind"] == "org":
        letters = "ABCDEFGHJKLMNPQRSTUVWXYZ"
        while True:
            code = "OG%d%s%s" % (random.randint(100, 999), random.choice(letters), random.choice(letters))
            if not db.orgs.find_one({"code": code}):
                break
        o = db.orgs.insert_one({"name": d["name"], "lic": d["lic"], "email": d["email"], "phone": d["hphone"],
                                "addr": d.get("addr"), "state": d.get("state"), "dist": d.get("dist"), "code": code,
                                "exp_alert": {"on": True, "days": [30, 10, 5]}, "verified": verified})
        db.users.insert_one({"org": o.inserted_id, "name": d["name"] + " (Admin)", "email": d["email"], "pw": d["pw"],
                             "phone": d["mobile"], "role": "admin", "status": "approved", "last": None, "verified": verified})
        return jsonify(kind="org", code=code)
    db.users.insert_one({"org": d["org"], "name": d["name"], "email": d["email"], "pw": d["pw"], "phone": d["mobile"],
                         "role": d["role"], "status": "pending", "last": None, "verified": verified})
    return jsonify(kind="user")


@app.post("/api/auth/login")
def login():
    b = request.get_json() or {}
    rate("login:%s:%s" % (client_ip(), (b.get("email") or "").strip().lower()), 10, 900)
    u = db.users.find_one({"email": (b.get("email") or "").strip().lower()})
    if not u or not check_password_hash(u["pw"], b.get("password") or ""):
        raise Err("Email or password is incorrect.", 401)
    if u["status"] == "pending":
        raise Err("Your account is waiting for admin approval.", 403)
    if u["status"] == "rejected":
        raise Err("Your access was rejected by the admin.", 403)
    db.users.update_one({"_id": u["_id"]}, {"$set": {"last": now()}})
    log(u, "Signed in")
    token = jwt.encode({"id": str(u["_id"]), "iat": now(), "exp": now() + dt.timedelta(hours=12)}, SECRET, algorithm="HS256")
    return jsonify(token=token)


def xview(x, o):
    d = {k: (v.isoformat() + "Z" if isinstance(v, dt.datetime) else v)
         for k, v in x.items() if k not in ("_id", "from_org", "to_org")}
    d["id"] = str(x["_id"])
    d["dir"] = "out" if x["from_org"] == o else "in"
    if x["status"] not in ("Accepted", "Delivered"):  # contact details are shared only after acceptance
        for k in ("from_email", "from_addr", "from_phone", "to_email", "to_addr", "to_phone"):
            d.pop(k, None)
    return d


def org_view(o, adm):
    org = clean(db.orgs.find_one({"_id": o}))
    if not adm:  # ORGID, license number and org email are admin-only
        for k in ("code", "lic", "email", "phone"):
            org.pop(k, None)
    return org


@app.post("/api/password/forgot")
def password_forgot():
    rate("fp:" + client_ip(), 8, 600)
    b = request.get_json() or {}
    email = (b.get("email") or "").strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise Err("Enter a valid email address.")
    db.resets.delete_many({"exp": {"$lt": now()}})
    old = db.resets.find_one({"email": email})
    if old and (now() - old["sent"]).total_seconds() < 60:
        raise Err("Please wait a minute before asking for a new code.")
    db.resets.delete_many({"email": email})
    u = db.users.find_one({"email": email})
    pid, code = secrets.token_urlsafe(16), new_otp()
    # The same answer is given whether or not the email exists, so nobody can probe for accounts.
    db.resets.insert_one({"_id": pid, "email": email, "uid": u["_id"] if u else None, "h": otp_hash(pid, code),
                          "exp": now() + dt.timedelta(seconds=OTP_TTL), "tries": 0, "sent": now()})
    if u and u.get("status") != "rejected":
        if not send_email(email, "Reset your Medinexus password",
                          "Your Medinexus password reset code is %s.\nIt expires in 10 minutes. If you did not ask for it, ignore this email and your password stays the same." % code):
            db.resets.delete_one({"_id": pid})
            raise Err("The EMAIL code could not be sent. Check the SMTP settings in your .env file "
                      "(the exact reason is printed in the server window), or leave SMTP_HOST empty for development mode.")
    return jsonify(pid=pid, dev=not email_live())


@app.post("/api/password/reset")
def password_reset():
    rate("ver:" + client_ip(), 40, 600)
    b = request.get_json() or {}
    r = db.resets.find_one({"_id": b.get("pid") or ""})
    if not r or r["exp"] < now():
        raise Err("This code has expired. Please ask for a new one.")
    if r["tries"] >= 5:
        db.resets.delete_one({"_id": r["_id"]})
        raise Err("Too many wrong attempts. Please ask for a new code.")
    pw = b.get("password") or ""
    if len(pw) < 6:
        raise Err("Password needs at least 6 characters.")
    if not r["uid"] or not hmac.compare_digest(r["h"], otp_hash(r["_id"], (b.get("code") or "").strip())):
        db.resets.update_one({"_id": r["_id"]}, {"$inc": {"tries": 1}})
        raise Err("The code is wrong. %d attempt(s) left." % max(4 - r["tries"], 0))
    db.users.update_one({"_id": r["uid"]}, {"$set": {"pw": generate_password_hash(pw), "pwd_at": now()}})
    db.resets.delete_one({"_id": r["_id"]})
    u = db.users.find_one({"_id": r["uid"]})
    log(u, "Password changed after email verification")
    return jsonify(ok=True)


@app.get("/api/data")
@auth()
def data():
    u, o = g.u, g.u["org"]
    adm = u["role"] == "admin"
    since = now() - dt.timedelta(days=90)
    return jsonify(
        org=org_view(o, adm),
        me={"id": str(u["_id"]), "name": u["name"], "email": u["email"], "phone": u.get("phone"), "role": u["role"]},
        meds=[clean(m, m["code"]) for m in db.meds.find({"org": o}).sort("code", 1)],
        stock=[clean(b) for b in db.stock.find({"org": o})],
        reqs=[clean(r, r["code"]) for r in db.reqs.find({"org": o}).sort("t", 1)],
        moves=[clean(m) for m in db.moves.find({"org": o, "t": {"$gt": since}})],
        users=[clean(x) for x in db.users.find({"org": o})] if adm else [],
        xreqs=[xview(x, o) for x in db.xreqs.find({"$or": [{"from_org": o}, {"to_org": o}]}).sort("t", -1).limit(100)] if u["role"] in MGR else [],
        log=[clean(x) for x in reversed(list(db.log.find({"org": o}).sort("t", -1).limit(100)))] if adm else [],
    )


# ---------- catalogue, stock, requests ----------
@app.post("/api/meds")
@auth(*MGR)
def add_med():
    b = request.get_json() or {}
    if not b.get("name"):
        raise Err("Enter the medicine name.")
    insert_coded("meds", "MED", {"org": g.u["org"], "name": b["name"], "co": b.get("co"),
                        "form": b.get("form"), "str": b.get("str"), "pack": b.get("pack"),
                        "pu": b.get("pu") or "pack", "uu": b.get("uu") or "unit",
                        "upp": max(1, int(b.get("upp") or 1)),
                        "stor": b.get("stor"), "min": int(b.get("min") or 0)})
    log(g.u, "Added medicine " + b["name"])
    return jsonify(ok=True)


@app.post("/api/stock")
@auth(*MGR)
def add_stock():
    b = request.get_json() or {}
    qty = int(b.get("qty") or 0)
    if not b.get("batch") or not b.get("exp") or qty < 1:
        raise Err("Enter batch number, expiry date and quantity.")
    if not db.meds.find_one({"org": g.u["org"], "code": b.get("med")}):
        raise Err("Unknown medicine.")
    db.stock.insert_one({"org": g.u["org"], "med": b["med"], "batch": b["batch"], "mfg": b.get("mfg"),
                         "exp": b["exp"], "qty": qty, "cost": b.get("cost") or 0, "mrp": b.get("mrp") or 0,
                         "disc": b.get("disc") or 0, "sup": b.get("sup")})
    log(g.u, "Received %d of %s, batch %s" % (qty, b["med"], b["batch"]))
    return jsonify(ok=True)


@app.post("/api/stock/<sid>/adjust")
@auth()
def adjust(sid):
    d = int((request.get_json() or {}).get("delta") or 0)
    try:
        b = db.stock.find_one({"_id": ObjectId(sid), "org": g.u["org"]})
    except Exception:
        b = None
    if not b or not d:
        raise Err("Batch not found.")
    if b["qty"] + d < 0:
        raise Err("Only %d units in this batch." % b["qty"])
    db.stock.update_one({"_id": b["_id"]}, {"$inc": {"qty": d}})
    if d < 0:
        db.moves.insert_one({"org": g.u["org"], "med": b["med"], "qty": -d, "t": now()})
    log(g.u, "%s %d of %s, batch %s" % ("Dispensed" if d < 0 else "Added", abs(d), b["med"], b["batch"]))
    return jsonify(ok=True)


@app.post("/api/reqs")
@auth()
def add_req():
    b = request.get_json() or {}
    qty = int(b.get("qty") or 0)
    if qty < 1:
        raise Err("Enter a quantity.")
    insert_coded("reqs", "REQ", {"org": g.u["org"], "med": b.get("med"), "qty": qty,
                        "urg": b.get("urg"), "note": b.get("note"), "by": g.u["name"],
                        "status": "Pending", "t": now()})
    log(g.u, "Requested %d of %s" % (qty, b.get("med")))
    return jsonify(ok=True)


@app.patch("/api/reqs/<code>")
@auth(*MGR)
def set_req(code):
    s = (request.get_json() or {}).get("status")
    if s not in ("Approved", "Rejected", "Fulfilled"):
        raise Err("Invalid status.")
    db.reqs.update_one({"org": g.u["org"], "code": code}, {"$set": {"status": s}})
    log(g.u, "%s %s" % (code, s))
    return jsonify(ok=True)


@app.patch("/api/users/<uid>")
@auth("admin")
def set_user(uid):
    s = (request.get_json() or {}).get("status")
    if s not in ("approved", "rejected"):
        raise Err("Invalid status.")
    if uid == str(g.u["_id"]):
        raise Err("You cannot change your own access.")
    try:
        db.users.update_one({"_id": ObjectId(uid), "org": g.u["org"]}, {"$set": {"status": s}})
    except Exception:
        raise Err("Member not found.")
    log(g.u, "Member " + s)
    return jsonify(ok=True)


@app.delete("/api/stock/<sid>")
@auth(*MGR)
def remove_batch(sid):
    try:
        b = db.stock.find_one({"_id": ObjectId(sid), "org": g.u["org"]})
    except Exception:
        b = None
    if not b:
        raise Err("Batch not found.")
    if days(b["exp"]) >= 0:
        raise Err("Only expired batches can be removed.")
    db.stock.delete_one({"_id": b["_id"]})
    log(g.u, "Removed expired batch %s of %s (%d units)" % (b["batch"], b["med"], b["qty"]))
    return jsonify(ok=True)


@app.delete("/api/users/<uid>")
@auth("admin")
def del_user(uid):
    if uid == str(g.u["_id"]):
        raise Err("You cannot delete yourself.")
    try:
        u = db.users.find_one({"_id": ObjectId(uid), "org": g.u["org"]})
    except Exception:
        u = None
    if not u:
        raise Err("Member not found.")
    db.users.delete_one({"_id": u["_id"]})
    log(g.u, "Deleted member " + u["name"])
    return jsonify(ok=True)


# ---------- requests between hospitals ----------
# A hospital's "priority range" is its own alert-below level for a medicine.
# It may share only the stock that is ABOVE that level (minus what it already promised).
def norm(s):
    return " ".join((s or "").lower().split())


def log_org(org, who, action):
    db.log.insert_one({"org": org, "who": who, "a": action, "t": now()})


def shareable(org_id, name, strength, exclude=None):
    for m in db.meds.find({"org": org_id}):
        if norm(m["name"]) == norm(name) and norm(m.get("str")) == norm(strength):
            live = sum(b["qty"] for b in db.stock.find({"org": org_id, "med": m["code"]}) if days(b["exp"]) >= 0)
            held = sum(x["qty"] for x in db.xreqs.find({"to_org": org_id, "status": "Accepted"})
                       if x["_id"] != exclude and norm(x["med_name"]) == norm(name)
                       and norm(x.get("med_str")) == norm(strength))
            return m, max(0, live - (m.get("min") or 0) - held)
    return None, 0


def nearby(org_id, med):
    me = db.orgs.find_one({"_id": org_id})
    my_d, my_s = norm(me.get("dist")), norm(me.get("state"))
    out = []
    for o in db.orgs.find({"_id": {"$ne": org_id}}):
        same_d = bool(my_d) and norm(o.get("dist")) == my_d
        same_s = bool(my_s) and norm(o.get("state")) == my_s
        if not (same_d or same_s):
            continue
        _, share = shareable(o["_id"], med["name"], med.get("str"))
        if share > 0:
            out.append({"id": str(o["_id"]), "name": o["name"], "district": o.get("dist"), "state": o.get("state"),
                        "can_share": share, "same_district": same_d})
    out.sort(key=lambda h: (not h["same_district"], -h["can_share"]))
    return out


@app.get("/api/network/hospitals")
@auth(*MGR)
def hospitals():
    med = db.meds.find_one({"org": g.u["org"], "code": request.args.get("med")})
    if not med:
        raise Err("Medicine not found.")
    return jsonify(hospitals=nearby(g.u["org"], med))


@app.post("/api/xreqs")
@auth(*MGR)
def add_xreq():
    b = request.get_json() or {}
    o = g.u["org"]
    me = db.orgs.find_one({"_id": o})
    med = db.meds.find_one({"org": o, "code": b.get("med")})
    qty = int(b.get("qty") or 0)
    if not med or qty < 1:
        raise Err("Choose a medicine and enter a quantity.")
    h = next((x for x in nearby(o, med) if x["id"] == b.get("to")), None)
    if not h:
        raise Err("That hospital is not nearby or has no spare stock of this medicine.")
    if qty > h["can_share"]:
        raise Err("%s can share at most %d units of this medicine." % (h["name"], h["can_share"]))
    to = db.orgs.find_one({"_id": ObjectId(h["id"])})
    db.xreqs.insert_one({"from_org": o, "to_org": to["_id"], "from_name": me["name"], "to_name": to["name"],
                         "from_dist": me.get("dist"), "to_dist": to.get("dist"), "med_name": med["name"],
                         "med_str": med.get("str"), "from_med": med["code"], "unit": med.get("uu") or "unit",
                         "qty": qty, "urg": b.get("urg") or "Normal", "note": b.get("note"), "by": g.u["name"],
                         "status": "Pending", "reply": "", "from_email": me.get("email"), "from_addr": me.get("addr"), "from_phone": me.get("phone"),
                         "t": now(), "upd": now()})
    log(g.u, "Asked %s for %d of %s" % (to["name"], qty, med["name"]))
    log_org(to["_id"], "Hospital: " + me["name"], "Requested %d of %s (%s priority)" % (qty, med["name"], b.get("urg") or "Normal"))
    return jsonify(ok=True)


def transfer(x):
    m, share = shareable(x["to_org"], x["med_name"], x.get("med_str"), exclude=x["_id"])
    if not m or share < x["qty"]:
        raise Err("You can only share stock above your alert level. Right now you can share %d units." % share)
    if not db.meds.find_one({"org": x["from_org"], "code": x["from_med"]}):
        raise Err("The requesting hospital no longer has this medicine in its catalogue.")
    need = x["qty"]
    batches = sorted([b for b in db.stock.find({"org": x["to_org"], "med": m["code"], "qty": {"$gt": 0}})
                      if days(b["exp"]) >= 0], key=lambda b: b["exp"])
    for b in batches:  # earliest expiry first
        if need <= 0:
            break
        take = min(need, b["qty"])
        need -= take
        db.stock.update_one({"_id": b["_id"]}, {"$inc": {"qty": -take}})
        db.stock.insert_one({"org": x["from_org"], "med": x["from_med"], "batch": b["batch"], "mfg": b.get("mfg"),
                             "exp": b["exp"], "qty": take, "cost": b.get("cost") or 0, "mrp": b.get("mrp") or 0,
                             "disc": 0, "sup": "Shared by " + x["to_name"]})


@app.patch("/api/xreqs/<xid>")
@auth(*MGR)
def act_xreq(xid):
    b = request.get_json() or {}
    action, reply, o = b.get("action"), (b.get("reply") or "").strip()[:300], g.u["org"]
    try:
        x = db.xreqs.find_one({"_id": ObjectId(xid)})
    except Exception:
        x = None
    if not x or o not in (x["from_org"], x["to_org"]):
        raise Err("Request not found.")
    if action == "cancel":
        if x["from_org"] != o or x["status"] != "Pending":
            raise Err("Only your own pending requests can be cancelled.")
        new = "Cancelled"
    elif action in ("accept", "decline"):
        if x["to_org"] != o or x["status"] != "Pending":
            raise Err("This request is not waiting for your answer.")
        if action == "accept":
            _, share = shareable(o, x["med_name"], x.get("med_str"))
            if share < x["qty"]:
                raise Err("You can only share stock above your alert level. Right now you can share %d units." % share)
        new = "Accepted" if action == "accept" else "Declined"
    elif action == "deliver":
        if x["to_org"] != o or x["status"] != "Accepted":
            raise Err("Only an accepted request can be marked as shared.")
        transfer(x)
        new = "Delivered"
    else:
        raise Err("Unknown action.")
    upd = {"status": new, "upd": now()}
    if reply:
        upd["reply"] = reply
    if action == "accept":
        mine = db.orgs.find_one({"_id": o})
        upd.update(to_email=mine.get("email"), to_addr=mine.get("addr"), to_phone=mine.get("phone"))
    db.xreqs.update_one({"_id": x["_id"]}, {"$set": upd})
    log(g.u, "Hospital request %s: %s x %d" % (new, x["med_name"], x["qty"]))
    other = x["from_org"] if o == x["to_org"] else x["to_org"]
    log_org(other, "Hospital: " + (x["to_name"] if o == x["to_org"] else x["from_name"]), "Request for %s marked %s" % (x["med_name"], new))
    return jsonify(ok=True)


# ---------- expiry alert settings ----------
@app.patch("/api/org/alerts")
@auth("admin")
def set_alerts():
    b = request.get_json() or {}
    try:
        ds = sorted({int(x) for x in (b.get("days") or [])}, reverse=True)
    except Exception:
        raise Err("Days must be whole numbers.")
    if not ds or len(ds) > 6 or any(x < 1 or x > 365 for x in ds):
        raise Err("Enter 1 to 6 values between 1 and 365 days.")
    db.orgs.update_one({"_id": g.u["org"]}, {"$set": {"exp_alert": {"on": bool(b.get("on")), "days": ds}}})
    log(g.u, "Changed expiry alert settings")
    return jsonify(ok=True)


@app.post("/api/org/alerts/test")
@auth("admin")
def test_alerts():
    res = run_alerts(g.u["org"], force=True)
    return jsonify(sent=res["sent"], failed=res["failed"], items=res["items"], live=email_live())


# ---------- Excel export (one page at a time) ----------
def upp_of(m):
    if m and m.get("upp"):
        return int(m["upp"])
    r = re.search(r"1\s*\w+\s*=\s*(\d+)", (m or {}).get("pack") or "")
    return int(r.group(1)) if r else 1


@app.get("/api/export.xlsx")
@auth()
def export():
    o = g.u["org"]
    page, q, dd = request.args.get("page", "inv"), norm(request.args.get("q")), request.args.get("days", "all")
    meds = list(db.meds.find({"org": o}).sort("code", 1))
    stock = list(db.stock.find({"org": o}))
    info = {m["code"]: m for m in meds}
    name = lambda c: info.get(c, {}).get("name", c)
    qty = {}
    for b in stock:
        if days(b["exp"]) >= 0:
            qty[b["med"]] = qty.get(b["med"], 0) + b["qty"]

    def status(b):
        d = days(b["exp"])
        if d < 0:
            return "Expired"
        if d <= 90:
            return "Near expiry"
        return "Low" if qty.get(b["med"], 0) <= info.get(b["med"], {}).get("min", 0) else "Active"

    def packs(c, n):
        u = upp_of(info.get(c))
        return n // u if u > 1 else None

    wb = Workbook()
    ws = wb.active
    if page == "cat":
        ws.title, fn = "Catalogue", "catalogue"
        header = ["Medicine ID", "Name", "Manufacturer", "Form", "Strength", "Pack", "Units per pack", "Storage", "Alert below (units)", "In stock (units)", "In stock (packs)"]
        rows = [[m["code"], m["name"], m.get("co"), m.get("form"), m.get("str"), m.get("pack"), upp_of(m), m.get("stor"), m.get("min"),
                 qty.get(m["code"], 0), packs(m["code"], qty.get(m["code"], 0))]
                for m in meds if q in norm(" ".join([m["name"], m["code"], m.get("co") or ""]))]
        widths = {1: 24, 5: 22}
    else:
        try:
            lim = None if dd in ("all", "expired") else int(dd)
        except ValueError:
            raise Err("Days must be a number.")
        rows_src = [b for b in stock if q in norm(name(b["med"]) + " " + b["batch"] + (" " + (b.get("sup") or "") if page == "inv" else ""))]
        if page == "bat":
            ws.title, fn = "Batch & expiry", "batch-expiry"
            rows_src = [b for b in rows_src if dd == "all" or (dd == "expired" and days(b["exp"]) < 0)
                        or (lim is not None and 0 <= days(b["exp"]) <= lim)]
            rows_src.sort(key=lambda b: b["exp"])
            header = ["Medicine ID", "Medicine", "Batch", "Manufactured", "Expiry", "Days left", "Quantity (units)", "Quantity (packs)", "Status"]
            rows = [[b["med"], name(b["med"]), b["batch"], b.get("mfg"), b["exp"], days(b["exp"]), b["qty"], packs(b["med"], b["qty"]), status(b)] for b in rows_src]
            widths = {1: 24}
        else:
            ws.title, fn = "Inventory", "inventory"
            header = ["Medicine ID", "Medicine", "Batch", "Manufactured", "Expiry", "Days left", "Quantity (units)", "Quantity (packs)",
                      "Purchase cost / pack", "MRP / pack", "Discount %", "Selling price / pack", "Supplier", "Status"]
            rows = []
            for b in rows_src:
                u = upp_of(info.get(b["med"]))
                mrp, cost = round((b.get("mrp") or 0) * u, 2), round((b.get("cost") or 0) * u, 2)
                rows.append([b["med"], name(b["med"]), b["batch"], b.get("mfg"), b["exp"], days(b["exp"]), b["qty"], packs(b["med"], b["qty"]),
                             cost, mrp, b.get("disc") or 0, round(mrp * (1 - (b.get("disc") or 0) / 100), 2), b.get("sup"), status(b)])
            widths = {1: 24, 12: 22}
    ws.append(header)
    for r in rows:
        ws.append(r)
    for c in ws[1]:
        c.font = Font(bold=True)
    ws.freeze_panes = "A2"
    for i, h in enumerate(header):
        ws.column_dimensions[chr(65 + i)].width = widths.get(i, max(14, len(h) + 4))
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name="medinexus-%s-%s.xlsx" % (fn, now().strftime("%Y-%m-%d")),
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


_alerts_started = False


def start_background():
    """Hourly stock/expiry alert emails. Run ONE server process, or two copies will both send."""
    global _alerts_started
    if _alerts_started or os.getenv("RUN_ALERTS", "1") != "1":
        return
    _alerts_started = True
    threading.Thread(target=alert_loop, daemon=True).start()


if SECRET == "dev-secret":
    if os.getenv("APP_ENV") == "production":
        raise SystemExit("Set a long random JWT_SECRET in the environment before running in production.")
    print("WARNING: JWT_SECRET is not set. Set a long random value in .env before sharing this app with anyone.")
start_background()


if __name__ == "__main__":
    # Local use: python app.py  (only this computer).  HOST=0.0.0.0 lets other devices on your Wi-Fi connect.
    # Real hosting: use waitress or gunicorn instead (see README), not this development server.
    port, host = int(os.getenv("PORT", 3000)), os.getenv("HOST", "127.0.0.1")
    rules = [str(r) for r in app.url_map.iter_rules()]
    ok = all(any(r.startswith(p) for r in rules) for p in ("/api/network/hospitals", "/api/password/forgot", "/api/register/start"))
    print("Medinexus build: password reset + verified registration + alerts | all routes loaded =", ok,
          "| email sending:", "ON" if email_live() else "dev mode", "| sms:", "ON" if sms_live() else "dev mode",
          "| open http://%s:%d" % ("127.0.0.1" if host == "127.0.0.1" else "<this-computer-ip>", port))
    app.run(host=host, port=port)