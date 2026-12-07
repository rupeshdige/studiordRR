"""Studio RD – quotation system for photography studios.

Run:  python app.py      (then open http://127.0.0.1:5000)
"""
import csv
import io
import json
import os
import re
import secrets
import smtplib
import time
import urllib.request
import uuid
from urllib.parse import parse_qsl, urlencode
from urllib.parse import quote as urlquote
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from functools import wraps
from pathlib import Path

import psycopg
from flask import (Flask, Response, abort, flash, g, jsonify, redirect,
                   render_template, request, session, url_for)
from markupsafe import Markup, escape
from PIL import Image, ImageOps
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = Path(__file__).resolve().parent
def _load_env():
    f = BASE_DIR / ".env"
    if not f.exists():
        return
    for line in f.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env()


ON_VERCEL = bool(os.environ.get("VERCEL"))


def _secret_key():
    key = os.environ.get("SECRET_KEY")
    if key:
        return key
    if ON_VERCEL:
        raise RuntimeError("SECRET_KEY environment variable is not set (add it in Vercel > Settings > Environment Variables).")
    return "dev-only-secret-change-me"


app = Flask(__name__, static_folder=str(BASE_DIR / "public" / "static"), static_url_path="/static",
            template_folder=str(BASE_DIR / "templates"))
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)


class VercelPathFix:
    """vercel.json rewrites every page to /api/index?__p=<original path>.
    This puts the original path back so Flask's routes (/login, /master ...) match on Vercel."""
    def __init__(self, wsgi):
        self.wsgi = wsgi

    def __call__(self, environ, start_response):
        pairs = parse_qsl(environ.get("QUERY_STRING", ""), keep_blank_values=True)
        orig, rest = None, []
        for k, v in pairs:
            if k == "__p" and orig is None:
                orig = v
            else:
                rest.append((k, v))
        if orig is not None:
            orig = "/" + orig.lstrip("/")
            environ["PATH_INFO"] = orig
            environ["RAW_URI"] = environ["REQUEST_URI"] = orig
            environ["QUERY_STRING"] = urlencode(rest)
        return self.wsgi(environ, start_response)


app.wsgi_app = VercelPathFix(app.wsgi_app)
app.secret_key = _secret_key()
app.config.update(
    MAX_CONTENT_LENGTH=4 * 1024 * 1024,  # Vercel rejects request bodies above ~4.5 MB
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=ON_VERCEL,
    SESSION_REFRESH_EACH_REQUEST=False,  # keeps image responses cookie-free so the CDN can cache them
)

# --------------------------------------------------------------------------- #
# Defaults
# --------------------------------------------------------------------------- #
DEFAULT_WELCOME = (
    "Welcome to {companies} 🤍\n"
    "With 10+ years of experience, we don’t just capture moments… "
    "we preserve emotions that last forever ✨\n"
    "Photography & Cinematic Videography for Weddings | Pre-Weddings | Engagements | "
    "Haldi | Events | Birthday & Personal Shoots\n"
    "Kindly share your event details"
)

DEFAULT_OPTIONS = {
    "event": ["Marriage", "Engagement", "Pre-Wedding", "Birthday", "Baby Shower",
              "Maternity Shoot", "Corporate Event", "Personal Shoot", "Anniversary"],
    "subevent": ["Engagement", "Haldi", "Mehendi", "Sangeet", "Cocktail Party",
                 "Baraat", "Marriage Ceremony", "Reception", "Bride Getting Ready",
                 "Groom Getting Ready", "Vidai"],
    "service": ["Traditional Photography", "Candid Photography", "Traditional Videography",
                "Cinematics", "Reels", "BTS", "Drone Videography", "Live Streaming",
                "Pre-Wedding Shoot", "Album Design"],
    "inclusion": ["100 Edited Photos", "30 Page Album", "All Photos on Drive",
                  "Cinematic Teaser", "Cinematic Highlight Video", "Full Event Video",
                  "1 Instagram Reel", "Online Gallery", "Pen Drive with Final Delivery",
                  "Mini Album / Parents Album"],
    "terms": [
        "50% of the total amount is required as advance to block the date.",
        "Balance payment must be cleared before the event date.",
        "Travel, food and accommodation for the team are to be arranged by the client for outstation events.",
        "Delivery of edited photos and videos takes 30–45 days after the event.",
        "Raw / unedited footage is not included in the package.",
        "Advance amount is non-refundable. Date changes are subject to team availability.",
        "This quotation is valid until the date mentioned above.",
        "Extra hours or additional services will be charged separately.",
    ],
}
OPTION_KINDS = [("event", "Main events"), ("subevent", "Sub events"),
                ("service", "Services"), ("inclusion", "Inclusions"),
                ("terms", "Terms & Conditions")]
STATUSES = [("quoted", "Quoted"), ("followup", "Follow-up"),
            ("booked", "Booked"), ("lost", "Lost")]
LOST_REASONS = ["Budget too high", "Chose another studio", "Date not available",
                "Event cancelled / postponed", "Not responding", "Other"]

# --- PDF formats: 3 landscape (1280x720) + 3 portrait (900x1273, A4 ratio), each in a colour theme ---
THEMES = {
    "royal": dict(label="Royal Gold", ink="#16110e", ink2="#241a15", ink3="#33261e", cream="#f8f1e6",
                  cream2="#efe4d2", gold="#c9a15b", gold2="#e7cb92", goldd="#a67c3a", rose="#c58b91", text="#2b211a"),
    "emerald": dict(label="Emerald Luxe", ink="#0e1d18", ink2="#15271f", ink3="#1f3a2f", cream="#f4f2e9",
                    cream2="#e8e5d6", gold="#c3a45f", gold2="#e6d29a", goldd="#9a7b32", rose="#8fb5a0", text="#1f2a24"),
    "rose": dict(label="Rose Blush", ink="#2a1418", ink2="#3a1c22", ink3="#4d2830", cream="#fcf2f0",
                 cream2="#f5e1de", gold="#d29a7e", gold2="#f0cdb8", goldd="#a9644d", rose="#e3a6ab", text="#3a2226"),
}
FORMATS = {}
for _o, _p in (("landscape", "land"), ("portrait", "port")):
    for _t in THEMES:
        FORMATS[f"{_p}_{_t}"] = dict(key=f"{_p}_{_t}", orient=_o, theme=_t,
                                     label=f"{_o.title()} · {THEMES[_t]['label']}")
DEFAULT_FORMAT = "land_royal"
PAGE_SIZE = {"landscape": (1280, 720), "portrait": (900, 1273)}


def theme_css(theme):
    t = THEMES[theme]
    out = []
    for k, v in t.items():
        if k == "label":
            continue
        out.append(f"--{k}:{v}")
        h = v.lstrip("#")
        out.append(f"--{k}-rgb:{int(h[0:2], 16)},{int(h[2:4], 16)},{int(h[4:6], 16)}")
    return ":root{" + ";".join(out) + "}"


SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id SERIAL PRIMARY KEY,
  mobile TEXT UNIQUE NOT NULL,
  owner_name TEXT,
  password_hash TEXT NOT NULL,
  welcome_text TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
-- Admin approval (existing accounts stay 'approved'; new sign-ups are inserted as 'pending')
ALTER TABLE users ADD COLUMN IF NOT EXISTS role TEXT NOT NULL DEFAULT 'user';
ALTER TABLE users ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'approved';
ALTER TABLE users ADD COLUMN IF NOT EXISTS company_name TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS approved_at TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS access_until TEXT;  -- last valid day (YYYY-MM-DD); NULL = unlimited
CREATE TABLE IF NOT EXISTS companies(
  id SERIAL PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL, logo TEXT, portfolio_url TEXT, phone TEXT, email TEXT,
  instagram TEXT, tagline TEXT, sort INTEGER DEFAULT 0
);
ALTER TABLE companies ADD COLUMN IF NOT EXISTS logo_bg TEXT NOT NULL DEFAULT '#ffffff';
CREATE TABLE IF NOT EXISTS contacts(
  id SERIAL PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL, mobile TEXT NOT NULL, place TEXT NOT NULL, email TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(user_id, mobile)
);
CREATE TABLE IF NOT EXISTS options(
  id SERIAL PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, text TEXT NOT NULL,
  UNIQUE(user_id, kind, text)
);
CREATE TABLE IF NOT EXISTS media(
  id SERIAL PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, filename TEXT UNIQUE NOT NULL, mime TEXT NOT NULL, data BYTEA NOT NULL
);
CREATE TABLE IF NOT EXISTS photos(
  id SERIAL PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  filename TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS quotes(
  id SERIAL PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  seq INTEGER NOT NULL, number TEXT NOT NULL,
  contact_id INTEGER REFERENCES contacts(id) ON DELETE SET NULL,
  cust_name TEXT, cust_mobile TEXT, cust_place TEXT, cust_email TEXT,
  company_ids TEXT, days TEXT,
  subtotal DOUBLE PRECISION DEFAULT 0, discount_pct DOUBLE PRECISION DEFAULT 0,
  discount_amt DOUBLE PRECISION DEFAULT 0, final_amt DOUBLE PRECISION DEFAULT 0, valid_till TEXT,
  inclusions TEXT, terms TEXT, photo_ids TEXT,
  status TEXT DEFAULT 'quoted', followup_date TEXT, followup_note TEXT,
  booked_amt DOUBLE PRECISION, mbd DOUBLE PRECISION, lost_reason TEXT,
  share_token TEXT UNIQUE,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
ALTER TABLE quotes ADD COLUMN IF NOT EXISTS pdf_format TEXT NOT NULL DEFAULT 'land_royal';
CREATE INDEX IF NOT EXISTS idx_quotes_user ON quotes(user_id);
CREATE INDEX IF NOT EXISTS idx_contacts_user ON contacts(user_id);
CREATE INDEX IF NOT EXISTS idx_photos_user ON photos(user_id);
"""

# Timestamps are stored as text in Indian time, e.g. 2026-11-23T09:18:00
IST_NOW = "to_char(timezone('Asia/Kolkata', now()), 'YYYY-MM-DD\"T\"HH24:MI:SS')"


class Row(dict):
    """A dict that also allows row[0] – so both row["id"] and row[0] work."""
    def __getitem__(self, k):
        if isinstance(k, int):
            return list(self.values())[k]
        return super().__getitem__(k)


def _row_factory(cursor):
    cols = [c.name for c in cursor.description] if cursor.description else []
    return lambda values: Row(zip(cols, values))


def database_url():
    url = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set. Put your Neon connection string in the DATABASE_URL "
                           "environment variable (see README).")
    return url


class DB:
    """Thin wrapper: keeps the '?' placeholders and gives db.insert() that returns the new id."""
    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, args=()):
        sql = sql.replace("CURRENT_TIMESTAMP", IST_NOW).replace("?", "%s")
        return self.conn.execute(sql, args)

    def insert(self, sql, args=()):
        return self.execute(sql + " RETURNING id", args).fetchone()["id"]

    def commit(self):
        self.conn.commit()

    def close(self):
        self.conn.close()


_schema_ready = False

# The admin account. Mobile = login ID. The PASSWORD is never stored in the code:
# set ADMIN_PASSWORD (and optionally ADMIN_MOBILE / ADMIN_NAME) in the environment.
ADMIN_DEFAULT_MOBILE = "7397918997"


def seed_admin(db):
    """Create the admin account if missing (never overwrites an existing password)."""
    mobile = normalize_mobile(os.environ.get("ADMIN_MOBILE") or ADMIN_DEFAULT_MOBILE)
    pw = os.environ.get("ADMIN_PASSWORD")
    if not mobile:
        return
    row = db.execute("SELECT id FROM users WHERE mobile=?", (mobile,)).fetchone()
    if row:
        db.execute("UPDATE users SET role='admin', status='approved' WHERE id=?", (row["id"],))
        return
    if not pw:
        print("WARNING: ADMIN_PASSWORD is not set - admin account was not created.")
        return
    name = os.environ.get("ADMIN_NAME") or "Admin"
    uid = db.insert(
        "INSERT INTO users(mobile,owner_name,password_hash,welcome_text,role,status,company_name) "
        "VALUES (?,?,?,?,'admin','approved',?)",
        (mobile, name, generate_password_hash(pw), DEFAULT_WELCOME, "Studio RD"))
    db.execute("INSERT INTO companies(user_id,name,phone) VALUES (?,?,?)", (uid, "Studio RD", mobile))
    seed_options(db, uid)


def ensure_schema():
    """Create / upgrade the tables and the admin account on first use (safe to run many times)."""
    global _schema_ready
    if _schema_ready:
        return
    with psycopg.connect(database_url(), row_factory=_row_factory, prepare_threshold=None,
                         connect_timeout=15) as con:
        con.execute("SELECT pg_advisory_xact_lock(727201)")
        con.execute(SCHEMA.replace("CURRENT_TIMESTAMP", "(" + IST_NOW + ")"))
        seed_admin(DB(con))
    _schema_ready = True


def get_db():
    if "db" not in g:
        ensure_schema()
        # prepare_threshold=None -> works with Neon's pooled (pgbouncer) connection string
        g.db = DB(psycopg.connect(database_url(), row_factory=_row_factory, prepare_threshold=None,
                                  connect_timeout=15))
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def normalize_mobile(s):
    d = re.sub(r"\D", "", s or "")
    if len(d) == 12 and d.startswith("91"):
        d = d[2:]
    if len(d) == 11 and d.startswith("0"):
        d = d[1:]
    return d if len(d) == 10 else None


def valid_email(s):
    return bool(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", s or ""))


def to_num(v, default=0.0):
    try:
        if v is None or v == "":
            return default
        return float(str(v).replace(",", "").strip())
    except ValueError:
        return default


def fmt_inr(v):
    try:
        v = float(v or 0)
    except (TypeError, ValueError):
        v = 0.0
    neg = v < 0
    paise = int(round(abs(v) * 100))
    whole, frac = divmod(paise, 100)
    s = str(whole)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts + [tail])
    if frac:
        s += f".{frac:02d}"
    return ("-" if neg else "") + s


def parse_date(s):
    try:
        return date.fromisoformat(s)
    except (TypeError, ValueError):
        return None


@app.template_filter("inr")
def inr_filter(v):
    return "₹" + fmt_inr(v)


@app.template_filter("dshort")
def dshort(s):
    d = parse_date(s)
    return d.strftime("%d %b %Y") if d else (s or "")


@app.template_filter("dfull")
def dfull(s):
    d = parse_date(s)
    return d.strftime("%A, %d %B %Y") if d else (s or "")


@app.template_filter("dtime")
def dtime(s):
    try:
        return datetime.fromisoformat(s).strftime("%d %b %Y")
    except (TypeError, ValueError):
        return s or ""


@app.template_filter("tojson_attr")
def tojson_attr(v):
    return Markup(escape(json.dumps(v, ensure_ascii=False)))


EMOJI_RE = re.compile(
    "((?:[\U0001F300-\U0001FAFF☀-➿⭐❤])"
    "(?:️|‍[\U0001F300-\U0001FAFF☀-➿]️?|[\U0001F3FB-\U0001F3FF])*)")


try:
    EMOJI_CODES = set(json.loads((BASE_DIR / "templates" / "_emoji_codes.json").read_text()))
except (OSError, ValueError):
    EMOJI_CODES = set()


def make_emo(asset):
    """Return a function turning text into HTML where emoji are bundled SVG images
    (so they show correctly in the PDF on any computer)."""
    def emo(text):
        text = text or ""
        out, pos = [], 0
        for m in EMOJI_RE.finditer(text):
            out.append(str(escape(text[pos:m.start()])))
            ch = m.group(1)
            code = "-".join(f"{ord(c):x}" for c in ch if c != "️")
            if code in EMOJI_CODES:
                out.append(f'<img class="emoji" alt="" src="{asset("static", f"emoji/{code}.svg")}">')
            else:
                out.append(str(escape(ch)))
            pos = m.end()
        out.append(str(escape(text[pos:])))
        return Markup("".join(out))
    return emo


def jload(s, default):
    try:
        return json.loads(s) if s else default
    except (TypeError, ValueError):
        return default


ACCESS_PERIODS = [("7", "7 days (trial)"), ("30", "1 month"), ("90", "3 months"),
                  ("180", "6 months"), ("365", "1 year"), ("0", "Unlimited")]


def today_ist():
    return (datetime.utcnow() + timedelta(hours=5, minutes=30)).date()


def access_expired(u):
    """True when a (non-admin) account's access period has ended."""
    if u["role"] == "admin" or not u["access_until"]:
        return False
    return u["access_until"] < today_ist().isoformat()


def new_access_until(days, current=None):
    """Last valid day after granting `days` (0 = unlimited). Extends from today or the current end date."""
    days = int(days)
    if days == 0:
        return None
    base = today_ist()
    if current and current >= base.isoformat():
        base = date.fromisoformat(current)
    return (base + timedelta(days=days)).isoformat()


def current_user():
    uid = session.get("uid")
    if not uid:
        return None
    if not hasattr(g, "_user"):
        g._user = get_db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if g._user is None or g._user["status"] != "approved" or access_expired(g._user):
            g._user = None
            session.clear()
    return g._user


def login_required(f):
    @wraps(f)
    def wrapper(*a, **kw):
        if not current_user():
            if request.path.startswith("/api/"):
                return jsonify(ok=False, errors=["Please log in again."]), 401
            return redirect(url_for("login", next=request.path))
        return f(*a, **kw)
    return wrapper


def admin_required(f):
    @wraps(f)
    def wrapper(*a, **kw):
        u = current_user()
        if not u:
            return redirect(url_for("login", next=request.path))
        if u["role"] != "admin":
            abort(404)
        return f(*a, **kw)
    return wrapper


@app.before_request
def csrf_protect():
    if request.endpoint in ("media", "static"):
        return
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        tok = request.headers.get("X-CSRF-Token") or request.form.get("_csrf") or ""
        if not secrets.compare_digest(tok, session["csrf"]):
            abort(400, "Session expired. Please refresh the page and try again.")


@app.context_processor
def inject_globals():
    user = current_user()
    companies = []
    if user:
        companies = get_db().execute(
            "SELECT * FROM companies WHERE user_id=? ORDER BY sort, id", (user["id"],)).fetchall()
    return dict(csrf_token=session.get("csrf", ""), me=user, my_companies=companies,
                STATUSES=STATUSES, status_label=dict(STATUSES), today=date.today().isoformat())


def seed_options(db, uid):
    rows = [(uid, kind, t) for kind, items in DEFAULT_OPTIONS.items() for t in items]
    ph = ",".join(["(?,?,?)"] * len(rows))
    db.execute(f"INSERT INTO options(user_id,kind,text) VALUES {ph} ON CONFLICT DO NOTHING",
               [x for r in rows for x in r])


def get_options(db, uid):
    out = {k: [] for k, _ in OPTION_KINDS}
    for r in db.execute("SELECT kind,text FROM options WHERE user_id=? ORDER BY id", (uid,)):
        if r["kind"] in out:
            out[r["kind"]].append(r["text"])
    return out


def add_option(db, uid, kind, text):
    text = (text or "").strip()
    if kind in dict(OPTION_KINDS) and text:
        db.execute("INSERT INTO options(user_id,kind,text) VALUES (?,?,?) ON CONFLICT DO NOTHING", (uid, kind, text))


def save_image(db, uid, file_storage, kind):
    """Validate + re-encode an uploaded image and keep it in the database. Returns its file name or None."""
    try:
        img = Image.open(file_storage.stream)
        img = ImageOps.exif_transpose(img)
        buf = io.BytesIO()
        if kind == "logos":
            img.thumbnail((700, 700))
            name, mime = uuid.uuid4().hex + ".png", "image/png"
            img.convert("RGBA").save(buf, "PNG", optimize=True)
        else:
            img.thumbnail((1800, 1800))
            name, mime = uuid.uuid4().hex + ".jpg", "image/jpeg"
            img.convert("RGB").save(buf, "JPEG", quality=80, optimize=True)
        db.execute("INSERT INTO media(user_id,kind,filename,mime,data) VALUES (?,?,?,?,?)",
                   (uid, kind, name, mime, buf.getvalue()))
        return name
    except Exception:
        return None


def remove_media(kind, filename):
    if filename:
        db = get_db()
        db.execute("DELETE FROM media WHERE kind=? AND filename=?", (kind, Path(filename).name))
        db.commit()


@app.route("/media/<kind>/<filename>")
def media(kind, filename):
    if kind not in ("logos", "photos"):
        abort(404)
    r = get_db().execute("SELECT mime, data FROM media WHERE kind=? AND filename=?", (kind, filename)).fetchone()
    if not r:
        abort(404)
    resp = Response(bytes(r["data"]), mimetype=r["mime"])
    resp.headers["Cache-Control"] = "public, max-age=31536000, s-maxage=31536000, immutable"
    return resp


# --------------------------------------------------------------------------- #
# Auth
# --------------------------------------------------------------------------- #
@app.route("/signup", methods=["GET", "POST"])
def signup():
    if current_user():
        return redirect(url_for("master"))
    if request.method == "POST":
        f = request.form
        company = (f.get("company") or "").strip()
        owner = (f.get("owner_name") or "").strip()
        mobile = normalize_mobile(f.get("mobile"))
        pw = f.get("password") or ""
        errors = []
        if not company:
            errors.append("Photography company name is required.")
        if not mobile:
            errors.append("Enter a valid 10-digit mobile number – it will be your login ID.")
        if len(pw) < 6:
            errors.append("Password must be at least 6 characters.")
        if pw != f.get("password2"):
            errors.append("Passwords do not match.")
        db = get_db()
        if mobile and db.execute("SELECT 1 FROM users WHERE mobile=?", (mobile,)).fetchone():
            errors.append("This mobile number is already registered. Please log in.")
        if errors:
            for e in errors:
                flash(e, "error")
            return render_template("signup.html", form=f)
        uid = db.insert(
            "INSERT INTO users(mobile,owner_name,password_hash,welcome_text,role,status,company_name) "
            "VALUES (?,?,?,?,'user','pending',?)",
            (mobile, owner, generate_password_hash(pw), DEFAULT_WELCOME, company))
        logo = None
        if request.files.get("logo") and request.files["logo"].filename:
            logo = save_image(db, uid, request.files["logo"], "logos")
        db.execute("INSERT INTO companies(user_id,name,logo,phone) VALUES (?,?,?,?)",
                   (uid, company, logo, mobile))
        seed_options(db, uid)
        db.commit()
        session.clear()
        flash("Thank you! Your request has been sent to the admin. "
              "You can log in after the admin approves your account.", "ok")
        return redirect(url_for("login"))
    return render_template("signup.html", form={})


@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user():
        return redirect(url_for("master"))
    if request.method == "POST":
        mobile = normalize_mobile(request.form.get("mobile"))
        u = get_db().execute("SELECT * FROM users WHERE mobile=?", (mobile,)).fetchone() if mobile else None
        if u and check_password_hash(u["password_hash"], request.form.get("password") or ""):
            if u["status"] != "approved":
                msg = {"pending": "Your account is waiting for admin approval. Please try again after it is approved.",
                       "rejected": "Your request was not approved. Please contact the admin.",
                       "suspended": "Your account is disabled. Please contact the admin."}
                flash(msg.get(u["status"], "Your account is not active."), "warn")
                return render_template("login.html")
            if access_expired(u):
                flash("Your access period ended on " + u["access_until"] + ". Please contact the admin to renew it.", "warn")
                return render_template("login.html")
            session.clear()
            session["uid"] = u["id"]
            session.permanent = True
            nxt = request.args.get("next") or ""
            return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("master"))
        time.sleep(0.6)
        flash("Mobile number or password is incorrect.", "error")
    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/healthz")
def healthz():
    return jsonify(ok=True, path=request.path, on_vercel=ON_VERCEL, db_configured=bool(
        os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")),
        admin_password_set=bool(os.environ.get("ADMIN_PASSWORD")))


@app.route("/")
def index():
    return redirect(url_for("master" if current_user() else "login"))


# --------------------------------------------------------------------------- #
# Admin – approve / reject / disable accounts
# --------------------------------------------------------------------------- #
@app.route("/admin")
@admin_required
def admin():
    db = get_db()
    users = db.execute(
        "SELECT u.id,u.mobile,u.owner_name,u.company_name,u.status,u.role,u.created_at,u.approved_at,u.access_until,"
        "(SELECT COUNT(*) FROM quotes WHERE user_id=u.id) AS quote_count "
        "FROM users u WHERE u.role<>'admin' ORDER BY u.id DESC").fetchall()
    today = today_ist().isoformat()
    users = [dict(u, days_left=((date.fromisoformat(u["access_until"]) - today_ist()).days
                                if u["access_until"] else None)) for u in users]
    groups = {
        "pending": [u for u in users if u["status"] == "pending"],
        "approved": [u for u in users if u["status"] == "approved"
                     and not (u["access_until"] and u["access_until"] < today)],
        "expired": [u for u in users if u["status"] == "approved"
                    and u["access_until"] and u["access_until"] < today],
        "rejected": [u for u in users if u["status"] == "rejected"],
        "suspended": [u for u in users if u["status"] == "suspended"],
    }
    return render_template("admin.html", groups=groups, periods=ACCESS_PERIODS, active="admin")


@app.route("/admin/users/<int:uid>/<action>", methods=["POST"])
@admin_required
def admin_user_action(uid, action):
    db = get_db()
    target = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not target or target["role"] == "admin":
        abort(404)
    label = target["company_name"] or target["owner_name"] or target["mobile"]
    period = request.form.get("period", "30")
    if period not in dict(ACCESS_PERIODS):
        period = "30"
    if action == "delete":
        db.execute("DELETE FROM users WHERE id=?", (uid,))
        flash(f"{label} was deleted with all their data.", "ok")
    elif action in ("approve", "extend"):
        # approve: access starts today; extend: adds time to the current end date (or to today if already over)
        until = new_access_until(period, target["access_until"] if action == "extend" else None)
        db.execute("UPDATE users SET status='approved', access_until=?, approved_at=CURRENT_TIMESTAMP WHERE id=?",
                   (until, uid))
        when = "unlimited access" if until is None else "access until " + until
        flash(f"{label}: {'approved' if action == 'approve' else 'extended'} – {when}.", "ok")
    elif action == "reject":
        db.execute("UPDATE users SET status='rejected' WHERE id=?", (uid,))
        flash(f"{label} was rejected.", "ok")
    elif action == "suspend":
        db.execute("UPDATE users SET status='suspended' WHERE id=?", (uid,))
        flash(f"{label} was disabled.", "ok")
    else:
        abort(404)
    db.commit()
    return redirect(url_for("admin"))


# --------------------------------------------------------------------------- #
# Contacts
# --------------------------------------------------------------------------- #
@app.route("/contacts")
@login_required
def contacts():
    db, uid = get_db(), current_user()["id"]
    q = (request.args.get("q") or "").strip()
    sql = ("SELECT c.*, (SELECT COUNT(*) FROM quotes WHERE contact_id=c.id) AS quote_count "
           "FROM contacts c WHERE c.user_id=?")
    args = [uid]
    if q:
        sql += " AND (c.name ILIKE ? OR c.mobile ILIKE ? OR c.place ILIKE ?)"
        args += [f"%{q}%"] * 3
    rows = db.execute(sql + " ORDER BY lower(c.name)", args).fetchall()
    return render_template("contacts.html", contacts=rows, q=q, active="contacts")


def _contact_form_errors(f, uid, exclude_id=None):
    name = (f.get("name") or "").strip()
    place = (f.get("place") or "").strip()
    email = (f.get("email") or "").strip()
    mobile = normalize_mobile(f.get("mobile"))
    errs = []
    if not name:
        errs.append("Customer name is required.")
    if not mobile:
        errs.append("Enter a valid 10-digit mobile number.")
    if not place:
        errs.append("Place is required.")
    if email and not valid_email(email):
        errs.append("Email address looks incorrect.")
    if mobile:
        r = get_db().execute("SELECT id FROM contacts WHERE user_id=? AND mobile=?", (uid, mobile)).fetchone()
        if r and r["id"] != exclude_id:
            errs.append("A contact with this mobile number already exists.")
    return errs, name, mobile, place, email


@app.route("/contacts", methods=["POST"])
@login_required
def contact_create():
    uid = current_user()["id"]
    errs, name, mobile, place, email = _contact_form_errors(request.form, uid)
    if errs:
        for e in errs:
            flash(e, "error")
        return redirect(url_for("contacts"))
    db = get_db()
    db.execute("INSERT INTO contacts(user_id,name,mobile,place,email) VALUES (?,?,?,?,?)",
               (uid, name, mobile, place, email))
    db.commit()
    flash(f"Contact “{name}” saved.", "ok")
    return redirect(url_for("contacts"))


@app.route("/contacts/<int:cid>", methods=["POST"])
@login_required
def contact_update(cid):
    uid = current_user()["id"]
    db = get_db()
    if not db.execute("SELECT 1 FROM contacts WHERE id=? AND user_id=?", (cid, uid)).fetchone():
        abort(404)
    errs, name, mobile, place, email = _contact_form_errors(request.form, uid, cid)
    if errs:
        for e in errs:
            flash(e, "error")
        return redirect(url_for("contacts"))
    db.execute("UPDATE contacts SET name=?,mobile=?,place=?,email=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
               (name, mobile, place, email, cid))
    db.execute("UPDATE quotes SET cust_name=?,cust_mobile=?,cust_place=?,cust_email=? WHERE contact_id=? AND user_id=?",
               (name, mobile, place, email, cid, uid))
    db.commit()
    flash("Contact updated.", "ok")
    return redirect(url_for("contacts"))


@app.route("/contacts/<int:cid>/delete", methods=["POST"])
@login_required
def contact_delete(cid):
    db = get_db()
    db.execute("DELETE FROM contacts WHERE id=? AND user_id=?", (cid, current_user()["id"]))
    db.commit()
    flash("Contact deleted (existing quotes are kept).", "ok")
    return redirect(url_for("contacts"))


@app.route("/api/contact")
@login_required
def api_contact():
    mobile = normalize_mobile(request.args.get("mobile"))
    if not mobile:
        return jsonify(found=False)
    r = get_db().execute("SELECT * FROM contacts WHERE user_id=? AND mobile=?",
                         (current_user()["id"], mobile)).fetchone()
    if not r:
        return jsonify(found=False, mobile=mobile)
    return jsonify(found=True, id=r["id"], name=r["name"], mobile=r["mobile"],
                   place=r["place"], email=r["email"] or "")


# --------------------------------------------------------------------------- #
# Quote create / edit
# --------------------------------------------------------------------------- #
def load_quote(qid, uid=None, token=None):
    db = get_db()
    if token:
        r = db.execute("SELECT * FROM quotes WHERE share_token=?", (token,)).fetchone()
    else:
        r = db.execute("SELECT * FROM quotes WHERE id=? AND user_id=?", (qid, uid)).fetchone()
    if not r:
        return None
    q = dict(r)
    q["company_ids"] = jload(q["company_ids"], [])
    q["days"] = jload(q["days"], [])
    q["inclusions"] = jload(q["inclusions"], [])
    q["terms"] = jload(q["terms"], [])
    q["photo_ids"] = jload(q["photo_ids"], [])
    return q


def quote_editor_state(q):
    return {
        "id": q["id"], "companies": q["company_ids"], "mobile": q["cust_mobile"],
        "name": q["cust_name"], "place": q["cust_place"], "email": q["cust_email"] or "",
        "days": q["days"], "discount_pct": q["discount_pct"], "valid_till": q["valid_till"] or "",
        "inclusions": q["inclusions"], "terms": q["terms"], "photo_ids": q["photo_ids"],
        "pdf_format": q.get("pdf_format") or DEFAULT_FORMAT,
    }


def blank_state(user_companies):
    return {
        "id": None, "companies": [user_companies[0]["id"]] if user_companies else [],
        "mobile": "", "name": "", "place": "", "email": "",
        "days": [{"main_event": "", "date": "", "subs": [
            {"name": "", "rows": [{"service": "", "cost": "", "profit": "", "amount": "", "note": ""}]}]}],
        "discount_pct": 0, "valid_till": (date.today() + timedelta(days=15)).isoformat(),
        "inclusions": [], "terms": list(DEFAULT_OPTIONS["terms"][:6]), "photo_ids": [],
        "pdf_format": DEFAULT_FORMAT,
    }


def format_cards():
    return [dict(f, colors=THEMES[f["theme"]]) for f in FORMATS.values()]


def editor_page(state):
    db, uid = get_db(), current_user()["id"]
    photos = db.execute("SELECT id, filename FROM photos WHERE user_id=? ORDER BY id DESC", (uid,)).fetchall()
    contacts_ = db.execute("SELECT mobile,name FROM contacts WHERE user_id=? ORDER BY lower(name)", (uid,)).fetchall()
    return render_template(
        "quote_form.html", active="quote", state=state, options=get_options(db, uid),
        photos=[{"id": p["id"], "url": url_for("media", kind="photos", filename=p["filename"])} for p in photos],
        contact_list=[{"mobile": c["mobile"], "name": c["name"]} for c in contacts_],
        formats=format_cards())


@app.route("/quotes/new")
@login_required
def quote_new():
    return editor_page(blank_state(g_companies()))


def g_companies():
    return get_db().execute("SELECT * FROM companies WHERE user_id=? ORDER BY sort,id",
                            (current_user()["id"],)).fetchall()


@app.route("/quotes/<int:qid>/edit")
@login_required
def quote_edit(qid):
    q = load_quote(qid, current_user()["id"])
    if not q:
        abort(404)
    return editor_page(quote_editor_state(q))


def parse_quote_payload(data, uid):
    db = get_db()
    errors = []
    valid_companies = {r["id"] for r in db.execute("SELECT id FROM companies WHERE user_id=?", (uid,))}
    comps = []
    for c in data.get("companies") or []:
        try:
            c = int(c)
        except (TypeError, ValueError):
            continue
        if c in valid_companies and c not in comps:
            comps.append(c)
    if not comps:
        errors.append("Select at least one company.")

    mobile = normalize_mobile(data.get("mobile"))
    name = (data.get("name") or "").strip()
    place = (data.get("place") or "").strip()
    email = (data.get("email") or "").strip()
    if not mobile:
        errors.append("Enter the customer's 10-digit mobile number.")
    if not name:
        errors.append("Customer name is required.")
    if not place:
        errors.append("Customer place is required.")
    if email and not valid_email(email):
        errors.append("Customer email looks incorrect.")

    days = []
    for i, d in enumerate(data.get("days") or [], 1):
        main = (d.get("main_event") or "").strip()
        dt = (d.get("date") or "").strip()
        if not main:
            errors.append(f"Day {i}: choose the main event.")
        if not parse_date(dt):
            errors.append(f"Day {i}: choose the event date.")
        subs = []
        for s in d.get("subs") or []:
            rows = []
            for r in s.get("rows") or []:
                svc = (r.get("service") or "").strip()
                if r.get("cost") in (None, "") and r.get("amount") not in (None, ""):
                    cost, profit = max(0.0, to_num(r.get("amount"))), 0.0      # older quotes: amount only
                else:
                    cost = max(0.0, to_num(r.get("cost")))
                    profit = min(1000.0, max(0.0, to_num(r.get("profit"))))
                amt = round(cost * (1 + profit / 100), 2)                      # final service value
                if not svc and not cost:
                    continue
                if not svc:
                    errors.append(f"Day {i}: a cost is entered without a service name.")
                    continue
                rows.append({"service": svc, "cost": round(cost, 2), "profit": profit, "amount": amt,
                             "note": (r.get("note") or "").strip()})
            if rows:
                subs.append({"name": (s.get("name") or "").strip(), "rows": rows})
        if not subs:
            errors.append(f"Day {i}: add at least one service with an amount.")
        days.append({"main_event": main, "date": dt, "subs": subs})
    if not days:
        errors.append("Add at least one event day.")

    subtotal = sum(r["amount"] for d in days for s in d["subs"] for r in s["rows"])
    pct = min(100.0, max(0.0, to_num(data.get("discount_pct"))))
    disc = round(subtotal * pct / 100, 2)
    final = round(subtotal - disc, 2)

    def clean_list(v):
        seen, out = set(), []
        for x in v or []:
            x = str(x).strip()
            if x and x not in seen:
                seen.add(x)
                out.append(x)
        return out

    valid_photos = {r["id"] for r in db.execute("SELECT id FROM photos WHERE user_id=?", (uid,))}
    photo_ids = []
    for p in data.get("photo_ids") or []:
        try:
            p = int(p)
        except (TypeError, ValueError):
            continue
        if p in valid_photos and p not in photo_ids:
            photo_ids.append(p)

    valid_till = (data.get("valid_till") or "").strip()
    if valid_till and not parse_date(valid_till):
        valid_till = ""
    pdf_format = data.get("pdf_format")
    if pdf_format not in FORMATS:
        pdf_format = DEFAULT_FORMAT
    return errors, dict(
        pdf_format=pdf_format, comps=comps, mobile=mobile, name=name, place=place, email=email, days=days,
        subtotal=round(subtotal, 2), pct=pct, disc=disc, final=final, valid_till=valid_till,
        inclusions=clean_list(data.get("inclusions")), terms=clean_list(data.get("terms")),
        photo_ids=photo_ids)


def save_quote(data, qid=None):
    uid = current_user()["id"]
    db = get_db()
    errors, p = parse_quote_payload(data, uid)
    if errors:
        return None, errors
    existing = None
    if qid:
        existing = db.execute("SELECT * FROM quotes WHERE id=? AND user_id=?", (qid, uid)).fetchone()
        if not existing:
            return None, ["Quote not found."]

    # contact: reuse by mobile, create if new, update details if edited
    c = db.execute("SELECT * FROM contacts WHERE user_id=? AND mobile=?", (uid, p["mobile"])).fetchone()
    if c:
        cid = c["id"]
        if (c["name"], c["place"], c["email"] or "") != (p["name"], p["place"], p["email"]):
            db.execute("UPDATE contacts SET name=?,place=?,email=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                       (p["name"], p["place"], p["email"], cid))
    else:
        cid = db.insert("INSERT INTO contacts(user_id,name,mobile,place,email) VALUES (?,?,?,?,?)",
                        (uid, p["name"], p["mobile"], p["place"], p["email"]))

    for d in p["days"]:
        add_option(db, uid, "event", d["main_event"])
        for s in d["subs"]:
            add_option(db, uid, "subevent", s["name"])
            for r in s["rows"]:
                add_option(db, uid, "service", r["service"])
    for t in p["inclusions"]:
        add_option(db, uid, "inclusion", t)
    for t in p["terms"]:
        add_option(db, uid, "terms", t)

    vals = (cid, p["name"], p["mobile"], p["place"], p["email"],
            json.dumps(p["comps"]), json.dumps(p["days"], ensure_ascii=False),
            p["subtotal"], p["pct"], p["disc"], p["final"], p["valid_till"],
            json.dumps(p["inclusions"], ensure_ascii=False), json.dumps(p["terms"], ensure_ascii=False),
            json.dumps(p["photo_ids"]), p["pdf_format"])
    if existing:
        db.execute("""UPDATE quotes SET contact_id=?,cust_name=?,cust_mobile=?,cust_place=?,cust_email=?,
                      company_ids=?,days=?,subtotal=?,discount_pct=?,discount_amt=?,final_amt=?,valid_till=?,
                      inclusions=?,terms=?,photo_ids=?,pdf_format=?,updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                   vals + (qid,))
        new_id = qid
    else:
        seq = (db.execute("SELECT COALESCE(MAX(seq),0) FROM quotes WHERE user_id=?", (uid,)).fetchone()[0]) + 1
        number = f"QT-{date.today().year}-{seq:04d}"
        new_id = db.insert("""INSERT INTO quotes(user_id,seq,number,contact_id,cust_name,cust_mobile,cust_place,
                      cust_email,company_ids,days,subtotal,discount_pct,discount_amt,final_amt,valid_till,
                      inclusions,terms,photo_ids,pdf_format,share_token) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (uid, seq, number) + vals + (secrets.token_urlsafe(16),))
    db.commit()
    return new_id, []


@app.route("/api/quotes", methods=["POST"])
@login_required
def api_quote_create():
    qid, errors = save_quote(request.get_json(silent=True) or {})
    if errors:
        return jsonify(ok=False, errors=errors), 400
    return jsonify(ok=True, id=qid, url=url_for("quote_view", qid=qid))


@app.route("/api/quotes/<int:qid>", methods=["PUT"])
@login_required
def api_quote_update(qid):
    new_id, errors = save_quote(request.get_json(silent=True) or {}, qid)
    if errors:
        return jsonify(ok=False, errors=errors), 400
    return jsonify(ok=True, id=new_id, url=url_for("quote_view", qid=new_id))


@app.route("/api/options", methods=["POST"])
@login_required
def api_option_add():
    d = request.get_json(silent=True) or {}
    db = get_db()
    add_option(db, current_user()["id"], d.get("kind"), d.get("text"))
    db.commit()
    return jsonify(ok=True)


@app.route("/api/photos", methods=["POST"])
@login_required
def api_photo_upload():
    db, uid = get_db(), current_user()["id"]
    out = []
    for f in request.files.getlist("photos"):
        if not f.filename:
            continue
        name = save_image(db, uid, f, "photos")
        if name:
            pid = db.insert("INSERT INTO photos(user_id,filename) VALUES (?,?)", (uid, name))
            out.append({"id": pid, "url": url_for("media", kind="photos", filename=name)})
    db.commit()
    if not out:
        return jsonify(ok=False, errors=["No valid image found. Use JPG, PNG or WEBP."]), 400
    return jsonify(ok=True, photos=out)


@app.route("/api/photos/<int:pid>/delete", methods=["POST"])
@login_required
def api_photo_delete(pid):
    db, uid = get_db(), current_user()["id"]
    r = db.execute("SELECT filename FROM photos WHERE id=? AND user_id=?", (pid, uid)).fetchone()
    if r:
        db.execute("DELETE FROM photos WHERE id=?", (pid,))
        db.commit()
        remove_media("photos", r["filename"])
    return jsonify(ok=True)


@app.route("/quotes/<int:qid>/delete", methods=["POST"])
@login_required
def quote_delete(qid):
    db = get_db()
    db.execute("DELETE FROM quotes WHERE id=? AND user_id=?", (qid, current_user()["id"]))
    db.commit()
    flash("Quote deleted.", "ok")
    return redirect(url_for("master"))


@app.route("/quotes/<int:qid>/duplicate", methods=["POST"])
@login_required
def quote_duplicate(qid):
    q = load_quote(qid, current_user()["id"])
    if not q:
        abort(404)
    st = quote_editor_state(q)
    st["id"] = None
    new_id, errors = save_quote({**st, "mobile": q["cust_mobile"]})
    if errors:
        flash("; ".join(errors), "error")
        return redirect(url_for("master"))
    flash("Quote duplicated – you can now edit the copy.", "ok")
    return redirect(url_for("quote_edit", qid=new_id))


# --------------------------------------------------------------------------- #
# Designed quote (HTML + PDF)
# --------------------------------------------------------------------------- #
def make_asset(mode):
    def asset(kind, name):
        if kind == "static":
            return url_for("static", filename=name)
        return url_for("media", kind=kind, filename=name)
    return asset


def _initials(name):
    w = [x for x in re.split(r"\W+", name) if x]
    return ("".join(x[0] for x in w[:2]) or "S").upper()


def build_pages(q, photos_n, row_cap=10.3):
    """Split the quote into fixed-size presentation pages."""
    pages = []
    ROW_CAP = row_cap

    for di, day in enumerate(q["days"]):
        day_total = sum(r["amount"] for s in day["subs"] for r in s["rows"])
        chunks, cur, w = [], [], 0.0

        def flush():
            nonlocal cur, w
            if cur:
                chunks.append(cur)
            cur, w = [], 0.0

        for s in day["subs"]:
            head_w = 1.7 if s["name"] else 0.0
            first_w = 1.0 + (0.5 if s["rows"][0]["note"] else 0) + (0.55 if len(s["rows"][0]["service"]) > 64 else 0)
            if cur and w + head_w + first_w > ROW_CAP:
                flush()
            if s["name"]:
                cur.append({"kind": "sub", "name": s["name"], "contd": False})
            w += head_w
            for r in s["rows"]:
                rw = 1.0 + (0.5 if r["note"] else 0) + (0.55 if len(r["service"]) > 64 else 0)
                if w + rw > ROW_CAP:
                    flush()
                    if s["name"]:
                        cur.append({"kind": "sub", "name": s["name"], "contd": True})
                        w += 1.7
                cur.append({"kind": "row", **r})
                w += rw
        flush()
        for ci, ch in enumerate(chunks):
            pages.append({"type": "event", "day_index": di, "day": day, "entries": ch,
                          "part": ci, "parts": len(chunks), "day_total": day_total,
                          "last": ci == len(chunks) - 1})
    return pages


def chunk_weighted(items, cap, weight):
    pages, cur, w = [], [], 0.0
    for it in items:
        x = weight(it)
        if cur and w + x > cap:
            pages.append(cur)
            cur, w = [], 0.0
        cur.append(it)
        w += x
    if cur:
        pages.append(cur)
    return pages


def quote_context(q, mode="web"):
    db = get_db()
    asset = make_asset(mode)
    user = db.execute("SELECT * FROM users WHERE id=?", (q["user_id"],)).fetchone()
    comps = []
    for cid in q["company_ids"]:
        r = db.execute("SELECT * FROM companies WHERE id=? AND user_id=?", (cid, q["user_id"])).fetchone()
        if r:
            c = dict(r)
            c["logo_url"] = asset("logos", c["logo"]) if c["logo"] else None
            c["initials"] = _initials(c["name"])
            comps.append(c)
    if not comps:  # company deleted later – fall back to the first one
        r = db.execute("SELECT * FROM companies WHERE user_id=? ORDER BY sort,id", (q["user_id"],)).fetchone()
        if r:
            c = dict(r)
            c["logo_url"] = asset("logos", c["logo"]) if c["logo"] else None
            c["initials"] = _initials(c["name"])
            comps.append(c)
    photos = []
    for pid in q["photo_ids"]:
        r = db.execute("SELECT filename FROM photos WHERE id=? AND user_id=?", (pid, q["user_id"])).fetchone()
        if r:
            photos.append(asset("photos", r["filename"]))

    names = " & ".join(c["name"] for c in comps)
    welcome = (user["welcome_text"] or DEFAULT_WELCOME).replace("{companies}", names)
    lines = [l.strip() for l in welcome.splitlines() if l.strip()]
    headline_pre, headline = "", ""
    if lines:
        m = re.match(r"(?i)^(welcome to)\s+(.*)$", lines[0])
        headline_pre, headline = (m.group(1), m.group(2)) if m else ("", lines[0])
    tagline = lines[1] if len(lines) > 1 else ""
    services = [s.strip() for s in lines[2].split("|") if s.strip()] if len(lines) > 2 else []
    extra = lines[3:]

    fmt = FORMATS.get(q.get("pdf_format")) or FORMATS[DEFAULT_FORMAT]
    portrait = fmt["orient"] == "portrait"
    pages = build_pages(q, len(photos), 14.0 if portrait else 10.3)
    event_pages = list(pages)
    layout = [{"type": "cover"}, {"type": "intro"}] + event_pages + [{"type": "summary"}]
    for ch in chunk_weighted(q["inclusions"], 14, lambda x: 1.0):
        layout.append({"type": "inclusions", "entries": ch, "first": not any(p["type"] == "inclusions" for p in layout)})
    start = 1
    if portrait:
        term_chunks = chunk_weighted(q["terms"], 44, lambda t: -(-len(t) // 88) + 0.7)
    else:
        term_chunks = chunk_weighted(q["terms"], 30, lambda t: len(t) / 62.0 + 1.3)
    for ch in term_chunks:
        layout.append({"type": "terms", "entries": ch, "start": start,
                       "first": not any(p["type"] == "terms" for p in layout)})
        start += len(ch)
    layout.append({"type": "thanks"})
    for i, p in enumerate(layout, 1):
        p["n"] = i
        p["total"] = len(layout)

    def pick(i):
        return photos[i % len(photos)] if photos else None

    days_summary = [{"main_event": d["main_event"], "date": d["date"],
                     "total": sum(r["amount"] for s in d["subs"] for r in s["rows"])} for d in q["days"]]
    asset_fn = asset
    return dict(
        q=q, comps=comps, names=names, photos=photos, pick=pick, layout=layout,
        asset=asset_fn, emo=make_emo(asset_fn), mode=mode, days_summary=days_summary,
        headline_pre=headline_pre, headline=headline, tagline=tagline, services=services,
        extra=extra, owner=user, brand_name=names, fmt=fmt, orient=fmt["orient"],
        theme_style=theme_css(fmt["theme"]), theme=THEMES[fmt["theme"]],
        page_w=PAGE_SIZE[fmt["orient"]][0], page_h=PAGE_SIZE[fmt["orient"]][1])


def render_quote_html(q, mode):
    return render_template("quote_render.html", **quote_context(q, mode))


def _local_pdf(url):
    """Local development only: print the page with Playwright/Chrome (pip install playwright).
    On Vercel the PDF is made by the Node function in api/pdf.js instead."""
    from playwright.sync_api import sync_playwright
    args = ["--no-sandbox", "--disable-gpu"]
    with sync_playwright() as p:
        exe = os.environ.get("CHROME_PATH")
        attempts = ([dict(executable_path=exe)] if exe else []) + [dict(channel="chrome"), dict(channel="msedge"), dict()]
        browser, last = None, None
        for kw in attempts:
            try:
                browser = p.chromium.launch(args=args, **kw)
                break
            except Exception as e:  # noqa: BLE001
                last = e
        if browser is None:
            raise RuntimeError(f"No Chrome found for local PDF creation: {last}")
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            page.goto(url, wait_until="networkidle")
            page.evaluate("() => document.fonts.ready.then(() => true)")
            page.wait_for_timeout(250)
            w, h = page.evaluate("() => { const r = document.querySelector('.page').getBoundingClientRect();"
                                 " return [Math.round(r.width), Math.round(r.height)]; }")
            return page.pdf(width=f"{w}px", height=f"{h}px", print_background=True,
                            margin=dict(top="0", right="0", bottom="0", left="0"), prefer_css_page_size=True)
        finally:
            browser.close()


def fetch_pdf(token):
    """Get the PDF of a quote (used for the e-mail attachment) from our own /pdf/<token> address."""
    req = urllib.request.Request(f"{public_base()}/pdf/{token}", headers={"User-Agent": "StudioRD"})
    with urllib.request.urlopen(req, timeout=58) as r:
        data = r.read()
    if data[:4] != b"%PDF":
        raise RuntimeError("PDF service did not return a PDF")
    return data


def pdf_filename(q):
    base = f"{q['number']} - {q['cust_name']}"
    return re.sub(r"\s+", " ", re.sub(r"[^\w\- .]", "", base)).strip() + ".pdf"


def is_public_host():
    base = os.environ.get("BASE_URL")
    host = (base or request.host_url).split("//")[-1].split("/")[0].split(":")[0]
    return not (host in ("localhost", "127.0.0.1", "0.0.0.0") or host.startswith("192.168.")
                or host.startswith("10.") or host.endswith(".local"))


def public_base():
    return (os.environ.get("BASE_URL") or request.host_url).rstrip("/")


@app.route("/quotes/<int:qid>")
@login_required
def quote_view(qid):
    q = load_quote(qid, current_user()["id"])
    if not q:
        abort(404)
    ctx = quote_context(q, "web")
    comps = ctx["comps"]
    brand = ctx["names"]
    owner_phone = next((c["phone"] for c in comps if c.get("phone")), current_user()["mobile"])
    link = f"{public_base()}{url_for('public_quote', token=q['share_token'])}" if is_public_host() else ""
    first_name = (q["cust_name"] or "").split(" ")[0]
    wa_msg = (f"Hello {first_name} 🤍\n\nThank you for your enquiry! Please find your photography & "
              f"cinematography quotation *{q['number']}* from *{brand}*.\n\n"
              f"Total: ₹{fmt_inr(q['final_amt'])}"
              + (f"\nValid till: {dshort(q['valid_till'])}" if q["valid_till"] else "")
              + (f"\n\nView online: {link}" if link else "")
              + f"\n\nFor any questions, call {owner_phone}.\n— {brand}")
    mail_body = (f"Dear {q['cust_name']},\n\nGreetings from {brand}!\n\n"
                 f"Please find attached your photography & cinematography quotation {q['number']}.\n"
                 f"Total investment: ₹{fmt_inr(q['final_amt'])}"
                 + (f"\nValid till: {dshort(q['valid_till'])}" if q["valid_till"] else "")
                 + (f"\n\nView online: {link}" if link else "")
                 + f"\n\nWarm regards,\n{brand}\n{owner_phone}")
    share = dict(
        wa_phone="91" + q["cust_mobile"], wa_msg=wa_msg, email=q["cust_email"] or "",
        subject=f"Quotation {q['number']} – {brand}", mail_body=mail_body,
        pdf_url=f"/pdf/{q['share_token']}?name={urlquote(pdf_filename(q))}", filename=pdf_filename(q),
        smtp_ready=bool(os.environ.get("SMTP_HOST") and os.environ.get("SMTP_USER")))
    return render_template("quote_view.html", q=q, active="quote", share=share, brand=brand,
                           pages=len(ctx["layout"]), fmt=ctx["fmt"], formats=format_cards())


@app.route("/quotes/<int:qid>/render")
@login_required
def quote_render(qid):
    q = load_quote(qid, current_user()["id"])
    if not q:
        abort(404)
    return render_quote_html(q, "web")


@app.route("/quotes/<int:qid>/format", methods=["POST"])
@login_required
def quote_set_format(qid):
    fmt = request.form.get("pdf_format")
    if fmt not in FORMATS:
        abort(400, "Unknown format.")
    db = get_db()
    db.execute("UPDATE quotes SET pdf_format=?, updated_at=CURRENT_TIMESTAMP WHERE id=? AND user_id=?",
               (fmt, qid, current_user()["id"]))
    db.commit()
    flash(f"Format changed to {FORMATS[fmt]['label']}.", "ok")
    return redirect(url_for("quote_view", qid=qid))


@app.route("/quotes/<int:qid>/pdf")
@login_required
def quote_pdf(qid):
    q = load_quote(qid, current_user()["id"])
    if not q:
        abort(404)
    return redirect(f"/pdf/{q['share_token']}?name={urlquote(pdf_filename(q))}")


@app.route("/pdf/<token>")
def pdf_local(token):
    """Used when running locally. On Vercel this address is handled by api/pdf.js (see vercel.json)."""
    q = load_quote(None, token=token)
    if not q:
        abort(404)
    try:
        pdf = _local_pdf(f"{request.host_url.rstrip('/')}/s/{token}?print=1")
    except Exception as e:  # noqa: BLE001
        return Response(f"PDF could not be created: {e}", status=500, mimetype="text/plain")
    disp = "inline" if request.args.get("inline") else "attachment"
    return Response(pdf, mimetype="application/pdf",
                    headers={"Content-Disposition": f'{disp}; filename="{pdf_filename(q)}"'})


@app.route("/s/<token>")
def public_quote(token):
    q = load_quote(None, token=token)
    if not q:
        abort(404)
    return render_quote_html(q, "pdf" if request.args.get("print") else "web")


@app.route("/quotes/<int:qid>/email", methods=["POST"])
@login_required
def quote_email(qid):
    q = load_quote(qid, current_user()["id"])
    if not q:
        abort(404)
    d = request.get_json(silent=True) or {}
    to = (d.get("to") or "").strip()
    if not valid_email(to):
        return jsonify(ok=False, error="Enter a valid email address."), 400
    host, user_ = os.environ.get("SMTP_HOST"), os.environ.get("SMTP_USER")
    if not host or not user_:
        return jsonify(ok=False, error="Email is not set up yet. Add SMTP details in the .env file."), 400
    try:
        pdf = fetch_pdf(q["share_token"])
        msg = EmailMessage()
        msg["From"] = os.environ.get("SMTP_FROM") or user_
        msg["To"] = to
        msg["Subject"] = d.get("subject") or f"Quotation {q['number']}"
        msg.set_content(d.get("body") or "Please find the quotation attached.")
        msg.add_attachment(pdf, maintype="application", subtype="pdf", filename=pdf_filename(q))
        port = int(os.environ.get("SMTP_PORT") or 587)
        if port == 465:
            s = smtplib.SMTP_SSL(host, port, timeout=30)
        else:
            s = smtplib.SMTP(host, port, timeout=30)
            s.starttls()
        s.login(user_, os.environ.get("SMTP_PASS", ""))
        s.send_message(msg)
        s.quit()
    except Exception as e:  # noqa: BLE001
        return jsonify(ok=False, error=f"Could not send email: {e}"), 500
    return jsonify(ok=True)


# --------------------------------------------------------------------------- #
# Master (tracking)
# --------------------------------------------------------------------------- #
def master_rows(uid):
    db = get_db()
    comp_names = {r["id"]: r["name"] for r in db.execute("SELECT id,name FROM companies WHERE user_id=?", (uid,))}
    rows = []
    for r in db.execute("SELECT * FROM quotes WHERE user_id=? ORDER BY id DESC", (uid,)):
        q = dict(r)
        days = jload(q["days"], [])
        q["company_names"] = [comp_names[c] for c in jload(q["company_ids"], []) if c in comp_names]
        q["events"] = ", ".join(dict.fromkeys(d["main_event"] for d in days))
        dates = sorted(d["date"] for d in days if d.get("date"))
        q["event_date"] = dates[0] if dates else ""
        q["event_dates_n"] = len(dates)
        booked = q["booked_amt"] or 0
        q["outstanding"] = max(0.0, booked - (q["mbd"] or 0)) if q["status"] == "booked" else None
        rows.append(q)
    return rows


@app.route("/master")
@login_required
def master():
    uid = current_user()["id"]
    rows = master_rows(uid)
    today_s = date.today().isoformat()
    stats = dict(
        total=len(rows),
        open_n=sum(1 for r in rows if r["status"] in ("quoted", "followup")),
        open_v=sum(r["final_amt"] or 0 for r in rows if r["status"] in ("quoted", "followup")),
        booked_n=sum(1 for r in rows if r["status"] == "booked"),
        booked_v=sum(r["booked_amt"] or 0 for r in rows if r["status"] == "booked"),
        collected=sum(r["mbd"] or 0 for r in rows if r["status"] == "booked"),
        outstanding=sum(r["outstanding"] or 0 for r in rows if r["status"] == "booked"),
        lost_n=sum(1 for r in rows if r["status"] == "lost"),
        lost_v=sum(r["final_amt"] or 0 for r in rows if r["status"] == "lost"),
        due=sum(1 for r in rows if r["status"] in ("quoted", "followup") and r["followup_date"]
                and r["followup_date"] <= today_s),
    )
    decided = stats["booked_n"] + stats["lost_n"]
    stats["conv"] = round(100 * stats["booked_n"] / decided) if decided else None

    flt = request.args.get("status") or "all"
    q = (request.args.get("q") or "").strip().lower()
    shown = rows
    if flt == "due":
        shown = [r for r in shown if r["status"] in ("quoted", "followup") and r["followup_date"]
                 and r["followup_date"] <= today_s]
    elif flt in dict(STATUSES):
        shown = [r for r in shown if r["status"] == flt]
    if q:
        shown = [r for r in shown if q in " ".join(str(r.get(k) or "") for k in
                 ("number", "cust_name", "cust_mobile", "cust_place", "events")).lower()]
    counts = {k: sum(1 for r in rows if r["status"] == k) for k, _ in STATUSES}
    return render_template("master.html", rows=shown, stats=stats, flt=flt, q=q, counts=counts,
                           all_n=len(rows), lost_reasons=LOST_REASONS, active="master")


@app.route("/api/quotes/<int:qid>/status", methods=["POST"])
@login_required
def api_quote_status(qid):
    uid = current_user()["id"]
    db = get_db()
    r = db.execute("SELECT * FROM quotes WHERE id=? AND user_id=?", (qid, uid)).fetchone()
    if not r:
        return jsonify(ok=False, errors=["Quote not found."]), 404
    d = request.get_json(silent=True) or {}
    status = d.get("status")
    if status not in dict(STATUSES):
        return jsonify(ok=False, errors=["Invalid status."]), 400
    fdate = (d.get("followup_date") or "").strip()
    fnote = (d.get("followup_note") or "").strip()
    booked, mbd = to_num(d.get("booked_amt"), None), to_num(d.get("mbd"), 0.0)
    lost = (d.get("lost_reason") or "").strip()
    errors = []
    if fdate and not parse_date(fdate):
        errors.append("Call-back date is not valid.")
    if status == "followup" and not fdate:
        errors.append("Pick the call-back date.")
    if status == "booked":
        if not booked or booked <= 0:
            errors.append("Enter the final booked amount.")
        elif mbd > booked:
            errors.append("Booking deposit cannot be more than the booked amount.")
    if status == "lost" and not lost:
        errors.append("Please add the reason for losing this quote.")
    if errors:
        return jsonify(ok=False, errors=errors), 400
    if status == "booked":
        fdate = ""
    db.execute("""UPDATE quotes SET status=?, followup_date=?, followup_note=?, booked_amt=?, mbd=?,
                  lost_reason=?, updated_at=CURRENT_TIMESTAMP WHERE id=?""",
               (status, fdate or None, fnote, booked if status == "booked" else r["booked_amt"],
                mbd if status == "booked" else r["mbd"],
                lost if status == "lost" else r["lost_reason"], qid))
    db.commit()
    return jsonify(ok=True)


@app.route("/master.csv")
@login_required
def master_csv():
    rows = master_rows(current_user()["id"])
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Quote No", "Created", "Customer", "Mobile", "Place", "Companies", "Events", "First event date",
                "Quoted amount", "Status", "Call-back date", "Note", "Booked amount", "Deposit (MBD)",
                "Outstanding", "Lost reason"])
    for r in rows:
        w.writerow([r["number"], (r["created_at"] or "")[:10], r["cust_name"], r["cust_mobile"], r["cust_place"],
                    " & ".join(r["company_names"]), r["events"], r["event_date"], r["final_amt"],
                    dict(STATUSES)[r["status"]], r["followup_date"] or "", r["followup_note"] or "",
                    r["booked_amt"] if r["status"] == "booked" else "",
                    r["mbd"] if r["status"] == "booked" else "",
                    r["outstanding"] if r["outstanding"] is not None else "", r["lost_reason"] or ""])
    return Response("﻿" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=studio-rd-master.csv"})


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #
@app.route("/settings")
@login_required
def settings():
    db, uid = get_db(), current_user()["id"]
    return render_template("settings.html", active="settings", options=get_options(db, uid),
                           option_rows=db.execute("SELECT * FROM options WHERE user_id=? ORDER BY id", (uid,)).fetchall(),
                           option_kinds=OPTION_KINDS, welcome=current_user()["welcome_text"] or DEFAULT_WELCOME,
                           default_welcome=DEFAULT_WELCOME)


def _clean_url(u):
    u = (u or "").strip()
    if u and not re.match(r"^https?://", u, re.I):
        u = "https://" + u
    return u


LOGO_BG_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def clean_logo_bg(f):
    v = (f.get("logo_bg") or "#ffffff").strip()
    if v == "custom":
        v = (f.get("logo_bg_custom") or "").strip()
    return v.lower() if (v == "transparent" or LOGO_BG_RE.match(v)) else "#ffffff"


@app.route("/settings/company", methods=["POST"])
@login_required
def settings_company():
    db, uid = get_db(), current_user()["id"]
    f = request.form
    name = (f.get("name") or "").strip()
    if not name:
        flash("Company name is required.", "error")
        return redirect(url_for("settings") + "#companies")
    fields = dict(name=name, portfolio_url=_clean_url(f.get("portfolio_url")),
                  phone=(f.get("phone") or "").strip(), email=(f.get("email") or "").strip(),
                  instagram=(f.get("instagram") or "").strip(), tagline=(f.get("tagline") or "").strip(),
                  logo_bg=clean_logo_bg(f))
    logo_file = request.files.get("logo")
    cid = int(f.get("id") or 0) or None
    if cid:
        row = db.execute("SELECT * FROM companies WHERE id=? AND user_id=?", (cid, uid)).fetchone()
        if not row:
            abort(404)
        logo = row["logo"]
        if f.get("remove_logo"):
            remove_media("logos", logo)
            logo = None
        if logo_file and logo_file.filename:
            new = save_image(db, uid, logo_file, "logos")
            if new:
                remove_media("logos", logo)
                logo = new
            else:
                flash("Logo could not be read. Use a PNG / JPG image.", "error")
        db.execute("""UPDATE companies SET name=?,portfolio_url=?,phone=?,email=?,instagram=?,tagline=?,logo_bg=?,logo=?
                      WHERE id=?""", (*fields.values(), logo, cid))
        flash("Company updated.", "ok")
    else:
        logo = None
        if logo_file and logo_file.filename:
            logo = save_image(db, uid, logo_file, "logos")
        n = db.execute("SELECT COALESCE(MAX(sort),0)+1 FROM companies WHERE user_id=?", (uid,)).fetchone()[0]
        db.execute("""INSERT INTO companies(user_id,name,portfolio_url,phone,email,instagram,tagline,logo_bg,logo,sort)
                      VALUES (?,?,?,?,?,?,?,?,?,?)""", (uid, *fields.values(), logo, n))
        flash("Company added – you can now select it in new quotes.", "ok")
    db.commit()
    return redirect(url_for("settings") + "#companies")


@app.route("/settings/company/<int:cid>/delete", methods=["POST"])
@login_required
def settings_company_delete(cid):
    db, uid = get_db(), current_user()["id"]
    if db.execute("SELECT COUNT(*) FROM companies WHERE user_id=?", (uid,)).fetchone()[0] <= 1:
        flash("You need at least one company.", "error")
    else:
        row = db.execute("SELECT logo FROM companies WHERE id=? AND user_id=?", (cid, uid)).fetchone()
        if row:
            remove_media("logos", row["logo"])
            db.execute("DELETE FROM companies WHERE id=?", (cid,))
            db.commit()
            flash("Company removed.", "ok")
    return redirect(url_for("settings") + "#companies")


@app.route("/settings/welcome", methods=["POST"])
@login_required
def settings_welcome():
    db = get_db()
    text = (request.form.get("welcome") or "").strip() or DEFAULT_WELCOME
    db.execute("UPDATE users SET welcome_text=? WHERE id=?", (text, current_user()["id"]))
    db.commit()
    flash("Cover message saved.", "ok")
    return redirect(url_for("settings") + "#cover")


@app.route("/settings/option", methods=["POST"])
@login_required
def settings_option_add():
    db = get_db()
    add_option(db, current_user()["id"], request.form.get("kind"), request.form.get("text"))
    db.commit()
    return redirect(url_for("settings") + "#lists")


@app.route("/settings/option/<int:oid>/delete", methods=["POST"])
@login_required
def settings_option_delete(oid):
    db = get_db()
    db.execute("DELETE FROM options WHERE id=? AND user_id=?", (oid, current_user()["id"]))
    db.commit()
    return redirect(url_for("settings") + "#lists")


@app.route("/settings/account", methods=["POST"])
@login_required
def settings_account():
    db, u = get_db(), current_user()
    f = request.form
    db.execute("UPDATE users SET owner_name=? WHERE id=?", ((f.get("owner_name") or "").strip(), u["id"]))
    if f.get("new_password"):
        if not check_password_hash(u["password_hash"], f.get("old_password") or ""):
            flash("Current password is incorrect.", "error")
            return redirect(url_for("settings") + "#account")
        if len(f["new_password"]) < 6:
            flash("New password must be at least 6 characters.", "error")
            return redirect(url_for("settings") + "#account")
        db.execute("UPDATE users SET password_hash=? WHERE id=?", (generate_password_hash(f["new_password"]), u["id"]))
    db.commit()
    flash("Account updated.", "ok")
    return redirect(url_for("settings") + "#account")


@app.errorhandler(400)
def bad_request(e):
    if request.path.startswith("/api/"):
        return jsonify(ok=False, errors=[getattr(e, "description", "Bad request")]), 400
    return render_template("error.html", code=400, msg=getattr(e, "description", "Bad request")), 400


@app.errorhandler(413)
def too_large(_e):
    msg = "That file is too large. Please use a smaller image (under 4 MB)."
    if request.path.startswith("/api/"):
        return jsonify(ok=False, errors=[msg]), 413
    return render_template("error.html", code=413, msg=msg), 413


@app.errorhandler(404)
def not_found(_e):
    return render_template("error.html", code=404, msg="This page could not be found."), 404


if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", 5000))
    print(f"\n  Studio RD is running ->  http://localhost:{port}\n")
    app.run(host=host, port=port, threaded=True, debug=bool(os.environ.get("FLASK_DEBUG")))
