import base64, hashlib, hmac, io, math, os, random, re, secrets, smtplib, ssl, threading, time
import urllib.parse, urllib.request
import datetime as dt
from email.message import EmailMessage
from functools import wraps

import jwt
from bson import ObjectId
from dotenv import load_dotenv
from flask import Flask, g, jsonify, request, send_file
from flask.json.provider import DefaultJSONProvider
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
             ("customers", "email", True), ("orders", "customer_id", False),
             ("orders", "org", False), ("orders", "delivery_user", False),
             ("meds", [("org", 1), ("code", 1)], True), ("reqs", [("org", 1), ("code", 1)], True)]
    for coll, field, unique in specs:
        try:
            db[coll].create_index(field, unique=unique)
        except Exception as e:
            print("Index warning on %s.%s: %s" % (coll, field, str(e)[:90]))


ensure_indexes()

app = Flask(__name__, static_folder="static", static_url_path="")


class CustomJSONProvider(DefaultJSONProvider):
    def default(self, o):
        if isinstance(o, ObjectId):
            return str(o)
        if isinstance(o, dt.datetime):
            return o.isoformat() + "Z"
        return super().default(o)


app.json = CustomJSONProvider(app)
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
                continue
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
        if b.get("role") not in ("admin", "inventory", "staff", "delivery") or not (b.get("name") or "").strip():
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
    if x["status"] not in ("Accepted", "Delivered"):
        for k in ("from_email", "from_addr", "from_phone", "to_email", "to_addr", "to_phone"):
            d.pop(k, None)
    return d


def org_view(o, adm):
    org = clean(db.orgs.find_one({"_id": o}))
    if not adm:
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
    for b in batches:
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


# ---------- customer ordering and delivery extensions ----------
def customer_token(c):
    return jwt.encode({"cid": str(c["_id"]), "kind": "customer", "iat": now(),
                       "exp": now() + dt.timedelta(days=14)}, SECRET, algorithm="HS256")


def current_customer():
    raw = request.headers.get("Authorization", "").replace("Bearer ", "")
    try:
        payload = jwt.decode(raw, SECRET, algorithms=["HS256"])
        if payload.get("kind") != "customer":
            raise ValueError()
        c = db.customers.find_one({"_id": ObjectId(payload["cid"])})
        if not c:
            raise ValueError()
        return c
    except Exception:
        raise Err("Please sign in to your customer account.", 401)


def customer_required(f):
    @wraps(f)
    def wrapped(*a, **k):
        g.customer = current_customer()
        return f(*a, **k)
    return wrapped


def _is_home_delivery(record):
    """Recognise current and older delivery-type labels saved on existing orders."""
    raw = record.get("delivery_type") or record.get("delivery_mode") or record.get("fulfilment") or ""
    value = re.sub(r"[\s_-]+", "", str(raw).strip().lower())
    return value in ("delivery", "home", "homedelivery", "homedeliveryorder", "courier")


def ensure_order_otp(o, generate=False):
    """Return a 4-digit OTP; generate and persist it when a home order goes Out for delivery."""
    existing = str(o.get("otp") or "").strip()
    if generate and _is_home_delivery(o) and not re.fullmatch(r"\d{4}", existing):
        existing = "%04d" % secrets.randbelow(10000)
        o["otp"] = existing
        if o.get("_id"):
            db.orders.update_one({"_id": o["_id"]}, {"$set": {"otp": existing}})
    return existing or None


def ensure_prescription_otp(doc, generate=False):
    """4-digit OTP for a prescription order; generated when it goes Out for delivery."""
    existing = str(doc.get("otp") or "").strip()
    if generate and not re.fullmatch(r"\d{4}", existing):
        existing = "%04d" % secrets.randbelow(10000)
        doc["otp"] = existing
        if doc.get("_id"):
            db.prescription_requests.update_one({"_id": doc["_id"]}, {"$set": {"otp": existing}})
    return existing or None


def order_public(o):
    tr = []
    for t in (o.get("tracking") or []):
        row = dict(t)
        if isinstance(row.get("at"), dt.datetime):
            row["at"] = row["at"].isoformat() + "Z"
        tr.append(row)
    otp_val = ensure_order_otp(o, generate=(str(o.get("status") or "").strip().lower() == "out for delivery"))
    return {
        "id": str(o["_id"]),
        "order_code": o.get("order_code"),
        "otp": otp_val,
        "hospital": o.get("hospital_name"),
        "status": o.get("status"),
        "created_at": o.get("created_at").isoformat() + "Z" if isinstance(o.get("created_at"), dt.datetime) else o.get("created_at"),
        "items": o.get("items", []),
        "available": o.get("available", []),
        "unavailable": o.get("unavailable", []),
        "delivery_type": o.get("delivery_type"),
        "delivery_address": o.get("delivery_address"),
        "packing_photo": o.get("packing_photo"),
        "tracking": tr,
        "location_logs": o.get("location_logs", []),
        "delivered_at": o.get("delivered_at").isoformat() + "Z" if isinstance(o.get("delivered_at"), dt.datetime) else o.get("delivered_at")
    }
    
@app.get("/customer")
def customer_home():
    resp = app.send_static_file("customer.html")
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return resp    


@app.get("/delivery")
def delivery_home():
    return app.send_static_file("delivery.html")


@app.post("/api/store/register")
def store_register():
    b = request.get_json() or {}
    name, email, password = (b.get("name") or "").strip(), (b.get("email") or "").strip().lower(), b.get("password") or ""
    if not name or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise Err("Enter your name and a valid email.")
    if len(password) < 8:
        raise Err("Password must contain at least 8 characters.")
    if db.customers.find_one({"email": email}) or db.users.find_one({"email": email}):
        raise Err("This email already has an account.")
    c = {"name": name, "email": email, "phone": clean_phone(b.get("phone", "")),
         "pw": generate_password_hash(password), "created_at": now()}
    r = db.customers.insert_one(c)
    c["_id"] = r.inserted_id
    return jsonify(token=customer_token(c), customer={"name": name, "email": email})


@app.post("/api/store/login")
def store_login():
    b = request.get_json() or {}
    email = (b.get("email") or "").strip().lower()
    c = db.customers.find_one({"email": email})
    if not c or not check_password_hash(c["pw"], b.get("password") or ""):
        raise Err("Email or password is incorrect.", 401)
    return jsonify(token=customer_token(c), customer={"name": c["name"], "email": c["email"]})


@app.get("/api/store/hospitals")
def store_hospitals():
    out = []
    for o in db.orgs.find({}):
        out.append({"id": str(o["_id"]), "name": o.get("name"), "address": o.get("addr") or "",
                    "district": o.get("dist") or "", "state": o.get("state") or ""})
    return jsonify(hospitals=out)


@app.get("/api/store/medicines")
def store_medicines():
    oid = (request.args.get("hospital") or "").strip()
    query = (request.args.get("q") or "").strip().lower()
    if not oid:
        raise Err("Choose a hospital first.")
    try:
        orgid = ObjectId(oid)
    except Exception:
        raise Err("Invalid hospital.")
    hospital = db.orgs.find_one({"_id": orgid})
    if not hospital:
        raise Err("Hospital not found.")
    meds = list(db.meds.find({"org": orgid}).sort("name", 1))
    stock = list(db.stock.find({"org": orgid, "qty": {"$gt": 0}}))
    rows = []
    for m in meds:
        name = m.get("name", "")
        strength = m.get("str", "")
        category = m.get("form", "")
        company = m.get("co", "")
        code = m.get("code", "")
        searchable = " ".join(map(str, [name, strength, category, company, code])).lower()
        if query and query not in searchable:
            continue
        batches = [b for b in stock if b.get("med") == code
                   and days(b.get("exp", "")) >= 0 and int(b.get("qty", 0)) > 0]
        available_qty = sum(int(b.get("qty", 0)) for b in batches)
        batches.sort(key=lambda b: b.get("exp", "9999-99-99"))
        price = None
        if batches:
            batch = batches[0]
            mrp = float(batch.get("mrp") or 0)
            discount = float(batch.get("disc") or 0)
            price = round(mrp * (1 - discount / 100), 2)
        rows.append({
            "id": code, "code": code, "name": name, "strength": strength,
            "category": category, "company": company, "form": category,
            "pack": m.get("pack", ""), "unit": m.get("uu", "unit"),
            "price": price, "available_qty": available_qty,
            "available": available_qty > 0, "image": m.get("image") or ""
        })
    return jsonify(hospital={
        "id": str(hospital["_id"]), "name": hospital.get("name", ""),
        "address": hospital.get("addr", ""), "district": hospital.get("dist", ""),
        "state": hospital.get("state", "")
    }, medicines=rows)


@app.post("/api/store/orders")
@customer_required
def store_create_order():
    b = request.get_json() or {}
    try:
        orgid = ObjectId(b.get("hospital_id", ""))
    except Exception:
        raise Err("Choose a valid hospital.")
    o = db.orgs.find_one({"_id": orgid})
    if not o:
        raise Err("Hospital not found.")
    items = b.get("items") or []
    prescription = b.get("prescription") or None
    if not items and not prescription:
        raise Err("Add at least one medicine to your cart or upload a prescription.")
    if b.get("delivery_type") not in ("delivery", "collection"):
        raise Err("Choose delivery or collection.")
    if b.get("delivery_type") == "delivery" and not (b.get("delivery_address") or "").strip():
        raise Err("Enter the delivery address.")
    medmap = {m["code"]: m for m in db.meds.find({"org": orgid})}
    available, unavailable, clean_items = [], [], []
    for it in items:
        code, qty = str(it.get("medicine_id", "")), int(it.get("quantity", 0))
        if qty < 1 or code not in medmap:
            continue
        m = medmap[code]
        live = sum(int(x.get("qty", 0)) for x in db.stock.find({"org": orgid, "med": code, "qty": {"$gt": 0}})
                   if days(x.get("exp", "")) >= 0)
        row = {
            "medicine_id": code,
            "name": m.get("name", ""),
            "strength": m.get("str", ""),
            "category": m.get("form", ""),
            "company": m.get("co", ""),
            "quantity": qty,
            "available_quantity": min(live, qty),
            "unit": m.get("uu", "unit")
        }
        clean_items.append(row)
        if live >= qty:
            available.append(row)
        elif live <= 0:
            unavailable.append(row)
        else:
            available.append(dict(row, quantity=live))
            unavailable.append(dict(row, quantity=qty - live))
    if not clean_items and not prescription:
        raise Err("Your cart contains no valid medicines.")
    code = "MN-" + dt.datetime.now().strftime("%y%m%d") + "-" + secrets.token_hex(3).upper()
    doc = {"order_code": code, "otp": None, "customer_id": g.customer["_id"], "customer_name": g.customer["name"],
           "customer_email": g.customer["email"], "customer_phone": g.customer.get("phone", ""),
           "org": orgid, "hospital_name": o.get("name"), "items": clean_items, "available": available,
           "unavailable": unavailable, "prescription": prescription,
           "delivery_type": b["delivery_type"], "delivery_address": (b.get("delivery_address") or "").strip(),
           "status": "Ordered", "created_at": now(), "tracking": [{"status": "Ordered", "at": now(), "by": "Customer"}]}
    db.orders.insert_one(doc)
    return jsonify(order=order_public(doc), message="Order sent to the hospital for review.")


@app.get("/api/store/orders")
@customer_required
def store_my_orders():
    return jsonify(orders=[order_public(x) for x in db.orders.find({"customer_id": g.customer["_id"]}).sort("created_at", -1)])


# ---------- customer prescription requests ----------

@app.post("/api/store/prescription-requests")
@customer_required
def store_create_prescription_request():
    b = request.get_json() or {}

    try:
        orgid = ObjectId(str(b.get("hospital_id", "")))
    except Exception:
        raise Err("Please select a valid hospital.")

    hospital = db.orgs.find_one({"_id": orgid})
    if not hospital:
        raise Err("Hospital not found.")

    prescription = b.get("prescription") or {}

    file_name = (prescription.get("name") or "").strip()
    file_type = (prescription.get("type") or "").strip().lower()
    file_data = prescription.get("data") or ""

    if not file_name or not file_data:
        raise Err("Please upload your prescription.")

    allowed_types = (
        "image/jpeg",
        "image/png",
        "image/webp",
        "application/pdf"
    )

    if file_type not in allowed_types:
        raise Err("Only JPG, PNG, WEBP and PDF files are accepted.")

    if not isinstance(file_data, str) or not file_data.startswith("data:"):
        raise Err("Invalid prescription file. Please upload it again.")

    # A 4 MB file becomes approximately 5.6 MB after Base64 encoding.
    if len(file_data) > 5_600_000:
        raise Err("Prescription file must be 4 MB or smaller.")

    expected_prefix = "data:" + file_type + ";base64,"
    if not file_data.startswith(expected_prefix):
        raise Err("Prescription file format does not match.")

    note = (b.get("note") or "").strip()[:1000]
    delivery_type = (b.get("delivery_type") or "delivery").strip().lower()
    if delivery_type not in ("delivery", "collection"):
        raise Err("Choose home delivery or hospital collection.")
    delivery_address = (b.get("delivery_address") or "").strip()[:500]
    if delivery_type == "delivery" and not delivery_address:
        raise Err("Enter the delivery address for this prescription order.")

    request_code = (
        "RX-" +
        dt.datetime.now().strftime("%y%m%d") +
        "-" +
        secrets.token_hex(3).upper()
    )

    doc = {
        "request_code": request_code,
        "customer_id": g.customer["_id"],
        "customer_name": g.customer.get("name", ""),
        "customer_email": g.customer.get("email", ""),
        "customer_phone": g.customer.get("phone", ""),
        "org": orgid,
        "hospital_name": hospital.get("name", ""),
        "prescription": {
            "name": file_name,
            "type": file_type,
            "data": file_data
        },
        "file_name": file_name,
        "note": note,
        "message": "",
        "delivery_type": delivery_type,
        "delivery_address": delivery_address,
        "packing_photo": None,
        "otp": None,
        "tracking": [{"status": "Submitted", "at": now(), "by": "Customer"}],
        "status": "Submitted",
        "created_at": now()
    }

    db.prescription_requests.insert_one(doc)

    return jsonify(
        ok=True,
        request_code=request_code,
        message="Prescription submitted successfully. The hospital will review it."
    ), 201


@app.get("/api/store/prescription-requests")
@customer_required
def store_my_prescription_requests():
    rows = []
    for x in db.prescription_requests.find({"customer_id": g.customer["_id"]}).sort("created_at", -1):
        created = x.get("created_at")
        otp_val = ensure_prescription_otp(x, generate=(x.get("status") == "Out for delivery"))
        tracking = []
        for item in (x.get("tracking") or []):
            row = dict(item)
            if isinstance(row.get("at"), dt.datetime):
                row["at"] = row["at"].isoformat() + "Z"
            tracking.append(row)
        rows.append({
            "id": str(x["_id"]), "request_code": x.get("request_code", ""),
            "hospital": x.get("hospital_name", ""), "file_name": x.get("file_name", ""),
            "prescription": {"name": x.get("file_name", "Prescription"), "type": (x.get("prescription") or {}).get("type", ""), "data": (x.get("prescription") or {}).get("data", "")},
            "status": x.get("status", "Submitted"), "message": x.get("message", ""),
            "delivery_type": x.get("delivery_type", "delivery"), "delivery_address": x.get("delivery_address", ""),
            "otp": otp_val, "packing_photo": x.get("packing_photo"), "tracking": tracking,
            "location_logs": x.get("location_logs", []),
            "created_at": created.isoformat() + "Z" if isinstance(created, dt.datetime) else created
        })
    return jsonify(requests=rows)


# ---------- hospital prescription request management ----------

@app.get("/api/prescription-requests")
@auth("admin", "inventory", "staff")
def hospital_prescription_requests():
    rows = []
    for x in db.prescription_requests.find({"org": g.u["org"]}).sort("created_at", -1):
        created = x.get("created_at")
        rows.append({
            "id": str(x["_id"]), "request_code": x.get("request_code", ""),
            "customer_name": x.get("customer_name", ""), "customer_email": x.get("customer_email", ""),
            "customer_phone": x.get("customer_phone", ""), "file_name": x.get("file_name", ""),
            "prescription": x.get("prescription", {}), "note": x.get("note", ""),
            "status": x.get("status", "Submitted"), "message": x.get("message", ""),
            "delivery_type": x.get("delivery_type", "delivery"), "delivery_address": x.get("delivery_address", ""),
            "packing_photo": x.get("packing_photo"), "delivery_user": str(x.get("delivery_user")) if x.get("delivery_user") else None,
            "created_at": created.isoformat() + "Z" if isinstance(created, dt.datetime) else created
        })
    return jsonify(requests=rows)


@app.patch("/api/prescription-requests/<rid>")
@auth("admin", "inventory", "staff")
def hospital_update_prescription_request(rid):
    try:
        request_id = ObjectId(rid)
    except Exception:
        raise Err("Invalid prescription request.")
    doc = db.prescription_requests.find_one({"_id": request_id, "org": g.u["org"]})
    if not doc:
        raise Err("Prescription request not found.", 404)
    b = request.get_json() or {}
    status = (b.get("status") or "").strip()
    message = (b.get("message") or doc.get("message") or "").strip()[:500]
    update = {"message": message, "updated_at": now()}
    if "packing_photo" in b:
        photo = b.get("packing_photo")
        if photo and (not isinstance(photo, str) or not photo.startswith("data:image/")):
            raise Err("Invalid parcel photo. Please upload an image.")
        if photo and len(photo) > 4_500_000:
            raise Err("Parcel photo must be smaller than 3 MB.")
        update["packing_photo"] = photo
    if status:
        allowed = ("Accepted", "Under Review", "Packed", "Shipped", "Rejected", "Collected", "Cancelled")
        if status not in allowed:
            raise Err("Invalid prescription order status.")
        old = doc.get("status", "Submitted")
        if status == "Accepted" and old not in ("Submitted", "Under Review", "Accepted"):
            raise Err("This prescription order cannot be accepted at its current stage.")
        if status == "Packed" and old not in ("Accepted", "Packed"):
            raise Err("Accept the prescription order before packing it.")
        if status == "Shipped":
            if str(doc.get("delivery_type") or "delivery").lower() not in ("delivery", "home", "home delivery"):
                raise Err("This prescription order is for hospital collection.")
            if old != "Packed":
                raise Err("Mark the prescription order Packed before shipping.")
            if not (b.get("packing_photo") or doc.get("packing_photo")):
                raise Err("Upload the parcel photo before marking it Shipped.")
        if status == "Collected" and str(doc.get("delivery_type") or "delivery").lower() in ("delivery", "home", "home delivery"):
            raise Err("This prescription order is for home delivery.")
        update["status"] = status
        if status == "Shipped":
            update["otp"] = None
        tracking = list(doc.get("tracking") or [])
        tracking.append({"status": status, "at": now(), "by": g.u.get("name", "Hospital")})
        update["tracking"] = tracking
    if update:
        db.prescription_requests.update_one({"_id": request_id}, {"$set": update})
    return jsonify(ok=True, message="Prescription order updated successfully.")

@app.get("/api/orders")
@auth("admin", "inventory", "staff")
def hospital_orders():
    rows = []
    for x in db.orders.find({"org": g.u["org"]}).sort("created_at", -1):
        y = order_public(x)
        y.update(
            customer_name=x.get("customer_name"),
            customer_phone=x.get("customer_phone"),
            prescription=x.get("prescription")
        )
        rows.append(y)
    return jsonify(orders=rows)


@app.patch("/api/orders/<oid>")
@auth("admin", "inventory", "staff")
def hospital_update_order(oid):
    try:
        _id = ObjectId(oid)
    except Exception:
        raise Err("Invalid order.")
    x = db.orders.find_one({"_id": _id, "org": g.u["org"]})
    if not x:
        raise Err("Order not found.", 404)
    b = request.get_json() or {}
    update = {}
    if "packing_photo" in b:
        photo = b.get("packing_photo")
        if photo and (not isinstance(photo, str) or not photo.startswith("data:image/")):
            raise Err("Invalid parcel photo. Please upload an image.")
        if photo and len(photo) > 4_500_000:
            raise Err("Parcel photo must be smaller than 3 MB.")
        update["packing_photo"] = photo
    status = b.get("status")
    if status:
        allowed = ("Accepted", "Packed", "Shipped", "Rejected", "Cancelled", "Collected")
        if status not in allowed:
            raise Err("Invalid order status.")
        old = x.get("status", "Ordered")
        if status == "Accepted" and old not in ("Ordered", "Accepted", "Partially available"):
            raise Err("This order cannot be accepted at its current stage.")
        if status == "Packed" and old not in ("Accepted", "Partially available", "Packed"):
            raise Err("Accept the order before packing it.")
        if status == "Shipped":
            if old != "Packed":
                raise Err("Mark the order Packed before shipping.")
            if not (b.get("packing_photo") or x.get("packing_photo")):
                raise Err("Upload the parcel photo before marking it Shipped.")
            if str(x.get("delivery_type") or "").lower() not in ("delivery", "home", "home delivery"):
                raise Err("Only home-delivery orders can be marked Shipped.")
        if status == "Collected" and str(x.get("delivery_type") or "").lower() in ("delivery", "home", "home delivery"):
            raise Err("This order is for home delivery.")
        update["status"] = status
        if status == "Shipped":
            update["otp"] = None
        tracking = list(x.get("tracking") or [])
        tracking.append({"status": status, "at": now(), "by": g.u.get("name", "Hospital")})
        update["tracking"] = tracking
    if "customer_choice" in b:
        if b["customer_choice"] not in ("available_only", "cancel"):
            raise Err("Invalid customer choice.")
        update["customer_choice"] = b["customer_choice"]
    if update:
        db.orders.update_one({"_id": _id}, {"$set": update})
    return jsonify(order=order_public(db.orders.find_one({"_id": _id})), message="Order updated.")


@app.get("/api/delivery/orders")
@auth("delivery")
def delivery_orders():
    rows = []
    for x in db.orders.find({"org": g.u["org"], "delivery_user": g.u["_id"]}).sort("created_at", -1):
        y = order_public(x)
        y.update(customer_name=x.get("customer_name"), customer_phone=x.get("customer_phone"), source_type="order")
        rows.append(y)
    for x in db.prescription_requests.find({"org": g.u["org"], "delivery_user": g.u["_id"]}).sort("created_at", -1):
        created = x.get("created_at")
        rows.append({
            "id": str(x["_id"]), "order_code": x.get("request_code"), "hospital": x.get("hospital_name"),
            "status": x.get("status"), "created_at": created.isoformat() + "Z" if isinstance(created, dt.datetime) else created,
            "items": [], "prescription": x.get("prescription"), "file_name": x.get("file_name", "Prescription"), "delivery_type": x.get("delivery_type", "delivery"),
            "delivery_address": x.get("delivery_address", ""), "packing_photo": x.get("packing_photo"),
            "otp": x.get("otp"), "tracking": x.get("tracking", []), "location_logs": x.get("location_logs", []),
            "customer_name": x.get("customer_name", "Customer"), "customer_phone": x.get("customer_phone", ""),
            "source_type": "prescription"
        })
    rows.sort(key=lambda row: row.get("created_at") or "", reverse=True)
    return jsonify(orders=rows, delivery_person=g.u.get("name"))


@app.post("/api/delivery/claim")
@auth("delivery")
def delivery_claim_parcel():
    b = request.get_json() or {}
    pid = (b.get("parcel_id") or "").strip()
    if not pid:
        raise Err("Enter the Order / Parcel ID.")
    query = {"org": g.u["org"], "order_code": {"$regex": "^" + re.escape(pid) + "$", "$options": "i"}}
    x = db.orders.find_one(query)
    collection = db.orders
    source = "order"
    if not x:
        x = db.prescription_requests.find_one({"org": g.u["org"], "request_code": {"$regex": "^" + re.escape(pid) + "$", "$options": "i"}})
        collection = db.prescription_requests
        source = "prescription"
    if not x:
        try:
            oid = ObjectId(pid)
            x = db.orders.find_one({"org": g.u["org"], "_id": oid})
            if x:
                collection, source = db.orders, "order"
            else:
                x = db.prescription_requests.find_one({"org": g.u["org"], "_id": oid})
                collection, source = db.prescription_requests, "prescription"
        except Exception:
            x = None
    if not x:
        raise Err("Order / Parcel ID not found in your hospital.")
    if str(x.get("delivery_type") or "").strip().lower() not in ("delivery", "home", "home delivery"):
        raise Err("This order is marked for hospital collection, not home delivery.")
    if str(x.get("status") or "").strip().lower() != "shipped":
        raise Err("The hospital must accept, pack, upload the parcel photo and mark it Shipped first.")
    if not x.get("packing_photo"):
        raise Err("The hospital has not uploaded the parcel photo yet.")
    if x.get("delivery_user") and x.get("delivery_user") != g.u["_id"]:
        raise Err("This parcel is already claimed by another delivery person.")
    update = {"delivery_user": g.u["_id"], "delivery_name": g.u.get("name"), "status": "Shipped"}
    tracking = list(x.get("tracking") or [])
    tracking.append({"status": "Shipped - parcel verified by delivery person", "at": now(), "by": g.u.get("name", "Delivery person")})
    update["tracking"] = tracking
    collection.update_one({"_id": x["_id"]}, {"$set": update})
    return jsonify(message="Order ID verified. Parcel added to your dashboard and customer status is Shipped.", source_type=source)


@app.patch("/api/delivery/orders/<oid>")
@auth("delivery")
def delivery_update_order(oid):
    try:
        _id = ObjectId(oid)
    except Exception:
        raise Err("Invalid order.")
    x = db.orders.find_one({"_id": _id, "org": g.u["org"], "delivery_user": g.u["_id"]})
    collection = db.orders
    source = "order"
    if not x:
        x = db.prescription_requests.find_one({"_id": _id, "org": g.u["org"], "delivery_user": g.u["_id"]})
        collection = db.prescription_requests
        source = "prescription"
    if not x:
        raise Err("This delivery is not linked to your account. Enter and verify its Order ID first.", 403)
    b = request.get_json() or {}
    location = (b.get("location") or "").strip()
    status = b.get("status")
    otp = (b.get("otp") or "").strip()
    if location:
        entry = {"location": location, "time": now(), "by": g.u.get("name", "Delivery person")}
        collection.update_one({"_id": _id}, {"$push": {"location_logs": entry, "tracking": {"status": "Location: " + location, "location": location, "at": now(), "by": g.u.get("name", "Delivery person")}}})
    if status:
        if status not in ("Out for delivery", "Delivered"):
            raise Err("Delivery staff can update only Out for delivery or Delivered.")
        old = x.get("status")
        if status == "Out for delivery":
            if str(old or "").strip().lower() != "shipped":
                raise Err("The parcel must be Shipped before going Out for delivery.")
            code = ensure_order_otp(x, generate=True) if source == "order" else ensure_prescription_otp(x, generate=True)
            tracking = list(x.get("tracking") or [])
            tracking.append({"status": status, "at": now(), "by": g.u.get("name", "Delivery person")})
            collection.update_one({"_id": _id}, {"$set": {"status": status, "otp": code, "tracking": tracking}})
        else:
            if str(old or "").strip().lower() != "out for delivery":
                raise Err("Mark the parcel Out for delivery before completing it.")
            expected = str(x.get("otp") or "").strip()
            if not otp or not expected or not secrets.compare_digest(otp, expected):
                raise Err("Incorrect OTP. Please check the customer's 4-digit OTP.")
            tracking = list(x.get("tracking") or [])
            tracking.append({"status": "Delivered", "at": now(), "by": g.u.get("name", "Delivery person")})
            collection.update_one({"_id": _id}, {"$set": {"status": "Delivered", "delivered_at": now(), "tracking": tracking}})
    return jsonify(message="Delivery updated successfully.")


@app.patch("/api/store/orders/<oid>/choice")
@customer_required
def store_order_choice(oid):
    try:
        _id = ObjectId(oid)
    except Exception:
        raise Err("Invalid order.")
    x = db.orders.find_one({"_id": _id, "customer_id": g.customer["_id"]})
    if not x:
        raise Err("Order not found.", 404)
    b = request.get_json() or {}
    choice = b.get("choice")
    if choice not in ("available_only", "cancel"):
        raise Err("Choose whether to order available medicines or cancel.")
    if choice == "cancel":
        db.orders.update_one({"_id": _id}, {"$set": {"status": "Cancelled", "customer_choice": "cancel"}, "$push": {"tracking": {"status": "Cancelled", "at": now(), "by": "Customer"}}})
    else:
        db.orders.update_one({"_id": _id}, {"$set": {"status": "Accepted", "customer_choice": "available_only", "items": [dict(it, quantity=it.get("available_quantity", it.get("quantity", 0))) for it in x.get("available", []) if it.get("available_quantity", 0) > 0]}, "$push": {"tracking": {"status": "Customer confirmed available medicines only", "at": now(), "by": "Customer"}}})
    return jsonify(message="Your choice has been saved.")


def start_background():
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
    port, host = int(os.getenv("PORT", 3000)), os.getenv("HOST", "127.0.0.1")
    rules = [str(r) for r in app.url_map.iter_rules()]
    ok = all(any(r.startswith(p) for r in rules) for p in ("/api/network/hospitals", "/api/password/forgot", "/api/register/start"))
    print("Medinexus build: password reset + verified registration + alerts | all routes loaded =", ok,
          "| email sending:", "ON" if email_live() else "dev mode", "| sms:", "ON" if sms_live() else "dev mode",
          "| open http://%s:%d" % ("127.0.0.1" if host == "127.0.0.1" else "<this-computer-ip>", port))
    app.run(host=host, port=port)