"""
FreelanceHub backend
====================
One Flask server that provides:
  * the website itself (serves ../frontend)
  * a JSON API (accounts, projects, requests, notifications, chat)
  * Socket.IO for live notifications, live chat and video-call signalling
  * the AI workspace helper endpoints

Run:  python app.py      ->  http://localhost:8000
Data is stored in backend/freelancehub.db (SQLite, created automatically).
"""
import difflib
import hashlib
import io
import json
import os
import re
import secrets
import sqlite3
import time
from functools import wraps

from cryptography.fernet import Fernet, InvalidToken
from flask import Flask, Response, g, jsonify, request, send_file, send_from_directory
from flask_socketio import SocketIO, emit, join_room, leave_room
from werkzeug.security import check_password_hash, generate_password_hash

import ai_engine as ai
import resume_engine as rs

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FRONTEND_DIR = os.path.abspath(os.path.join(BASE_DIR, "..", "frontend"))
DB_PATH = os.environ.get("FREELANCEHUB_DB", os.path.join(BASE_DIR, "freelancehub.db"))

app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 26 * 1024 * 1024   # 25 MB files + form overhead
STORAGE_DIR = os.environ.get("FREELANCEHUB_STORAGE", os.path.join(BASE_DIR, "storage"))
socketio = SocketIO(app, cors_allowed_origins="*", async_mode="threading")


# ============================================================
# DATABASE
# ============================================================
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    signup_role TEXT DEFAULT 'client',
    headline TEXT DEFAULT '',
    skills TEXT DEFAULT '',
    bio TEXT DEFAULT '',
    company TEXT DEFAULT '',
    location TEXT DEFAULT '',
    phone TEXT DEFAULT '',
    rate INTEGER DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    category TEXT DEFAULT '',
    skills TEXT DEFAULT '',
    budget INTEGER DEFAULT 0,
    deadline TEXT DEFAULT '',
    experience TEXT DEFAULT 'any',
    status TEXT DEFAULT 'open',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    freelancer_id INTEGER NOT NULL,
    message TEXT DEFAULT '',
    bid INTEGER DEFAULT 0,
    status TEXT DEFAULT 'pending',
    created_at REAL NOT NULL,
    UNIQUE(project_id, freelancer_id)
);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    type TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT DEFAULT '',
    link TEXT DEFAULT '',
    is_read INTEGER DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sender_id INTEGER NOT NULL,
    receiver_id INTEGER NOT NULL,
    body TEXT NOT NULL,
    kind TEXT DEFAULT 'text',
    is_read INTEGER DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    description TEXT DEFAULT '',
    status TEXT DEFAULT 'todo',
    priority TEXT DEFAULT 'medium',
    due_date TEXT DEFAULT '',
    assignee_id INTEGER,
    created_by INTEGER NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    completed_at REAL
);
CREATE TABLE IF NOT EXISTS activity (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    detail TEXT DEFAULT '',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    created_by INTEGER NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS file_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id INTEGER NOT NULL,
    version INTEGER NOT NULL,
    stored_name TEXT NOT NULL,
    size INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    uploader_id INTEGER NOT NULL,
    note TEXT DEFAULT '',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS resumes (
    user_id INTEGER PRIMARY KEY,
    filename TEXT NOT NULL,
    stored_name TEXT NOT NULL,
    size INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    pages INTEGER DEFAULT 1,
    text TEXT DEFAULT '',
    analysis TEXT DEFAULT '{}',
    uploaded_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS portfolio_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    description TEXT DEFAULT '',
    project_url TEXT DEFAULT '',
    github_url TEXT DEFAULT '',
    tags TEXT DEFAULT '',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS portfolio_images (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL,
    stored_name TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_project ON tasks(project_id);
CREATE INDEX IF NOT EXISTS idx_msg_pair ON messages(sender_id, receiver_id);
CREATE INDEX IF NOT EXISTS idx_notif_user ON notifications(user_id, is_read);
"""


def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def standalone_db():
    """DB connection for socket handlers (outside a normal request context)."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.executescript(SCHEMA)
    for table, column, ddl in (("requests", "decided_at", "REAL"), ("projects", "risk_level", "TEXT DEFAULT ''"),
                               ("messages", "file_name", "TEXT DEFAULT ''"), ("messages", "file_stored", "TEXT DEFAULT ''"),
                               ("messages", "file_size", "INTEGER DEFAULT 0"), ("messages", "file_type", "TEXT DEFAULT ''")):
        cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
        if column not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
    conn.commit()
    conn.close()


def rows(cursor):
    return [dict(r) for r in cursor.fetchall()]


# ============================================================
# HELPERS
# ============================================================
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def now():
    return time.time()


def clean(value, limit=2000):
    return str(value or "").strip()[:limit]


def to_int(value, default=0):
    try:
        return max(0, int(float(value)))
    except (TypeError, ValueError):
        return default


def user_from_token(token, conn=None):
    if not token:
        return None
    conn = conn or db()
    return conn.execute(
        "SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token = ?",
        (token,),
    ).fetchone()


def current_user():
    if hasattr(g, "user"):
        return g.user
    header = request.headers.get("Authorization", "")
    token = header[7:] if header.startswith("Bearer ") else ""
    g.user = user_from_token(token)
    return g.user


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not current_user():
            return jsonify({"error": "Please log in."}), 401
        return fn(*args, **kwargs)
    return wrapper


def is_connected(conn, a, b):
    """Two users may chat / see full profiles only after an ACCEPTED request between them."""
    row = conn.execute(
        """SELECT 1 FROM requests r JOIN projects p ON p.id = r.project_id
           WHERE r.status = 'accepted'
             AND ((p.owner_id = ? AND r.freelancer_id = ?) OR (p.owner_id = ? AND r.freelancer_id = ?))
           LIMIT 1""",
        (a, b, b, a),
    ).fetchone()
    return row is not None


def public_user(u):
    """Basic info — safe to show before a request is accepted."""
    return {
        "id": u["id"], "name": u["name"], "headline": u["headline"],
        "skills": u["skills"], "rate": u["rate"], "company": u["company"],
    }


def full_user(u):
    d = public_user(u)
    d.update({"email": u["email"], "phone": u["phone"], "bio": u["bio"],
              "location": u["location"], "member_since": u["created_at"]})
    return d


def own_user(u):
    d = full_user(u)
    d["signup_role"] = u["signup_role"]
    return d


def push_notification(conn, user_id, ntype, title, body="", link=""):
    cur = conn.execute(
        "INSERT INTO notifications(user_id,type,title,body,link,created_at) VALUES (?,?,?,?,?,?)",
        (user_id, ntype, title, body, link, now()),
    )
    note = {"id": cur.lastrowid, "type": ntype, "title": title, "body": body,
            "link": link, "is_read": 0, "created_at": now()}
    socketio.emit("notification", note, to=f"user-{user_id}")
    return note



# ============================================================
# AI HELPERS (data access for ai_engine)
# ============================================================
def person_dict(u):
    return {"headline": u["headline"], "skills": u["skills"], "bio": u["bio"], "rate": u["rate"]}


def person_stats(conn, uid):
    accepted = conn.execute("SELECT COUNT(*) FROM requests WHERE freelancer_id=? AND status='accepted'", (uid,)).fetchone()[0]
    active = conn.execute(
        """SELECT COUNT(*) FROM requests r JOIN projects p ON p.id=r.project_id
           WHERE r.freelancer_id=? AND r.status='accepted' AND p.status='open'""", (uid,)).fetchone()[0]
    return accepted, active


def profile_corpus(conn):
    return [ai.tokenize(f"{u['headline']} {u['skills']} {u['bio']}") for u in conn.execute("SELECT * FROM users").fetchall()]


def enriched_person(conn, person_row):
    """Profile + resume skills/text + portfolio tags: the richest picture of a freelancer we have."""
    person = person_dict(person_row)
    r = conn.execute("SELECT text, analysis FROM resumes WHERE user_id=?", (person_row["id"],)).fetchone()
    extra = []
    if r:
        try:
            extra += json.loads(r["analysis"]).get("skill_names", [])
        except ValueError:
            pass
        person["bio"] = (person["bio"] or "") + " " + (r["text"] or "")[:1500]
    for t in conn.execute("SELECT tags FROM portfolio_items WHERE user_id=?", (person_row["id"],)):
        extra += ai.skill_list(t["tags"])
    if extra:
        person["skills"] = ", ".join(dict.fromkeys(ai.skill_list(person["skills"]) + extra))
    return person


def match_for(conn, project, person_row, corpus=None):
    accepted, active = person_stats(conn, person_row["id"])
    return ai.match_score(dict(project), enriched_person(conn, person_row),
                          corpus if corpus is not None else profile_corpus(conn), accepted, active)


# ============================================================
# STATIC SITE
# ============================================================
@app.route("/")
def home():
    return send_from_directory(FRONTEND_DIR, "index.html")


@app.route("/<path:path>")
def static_files(path):
    if path.startswith("api/"):
        return jsonify({"error": "Not found"}), 404
    return send_from_directory(FRONTEND_DIR, path)


@app.after_request
def no_cache_for_api(resp):
    if request.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


# ============================================================
# AUTH
# ============================================================
def new_session(conn, user_id):
    token = secrets.token_urlsafe(32)
    conn.execute("INSERT INTO sessions(token,user_id,created_at) VALUES (?,?,?)", (token, user_id, now()))
    return token


@app.post("/api/register")
def register():
    data = request.get_json(silent=True) or {}
    name = clean(data.get("name"), 80)
    email = clean(data.get("email"), 120).lower()
    password = str(data.get("password") or "")
    role = "freelancer" if data.get("role") == "freelancer" else "client"
    if not name:
        return jsonify({"error": "Please enter your full name."}), 400
    if not EMAIL_RE.match(email):
        return jsonify({"error": "Please enter a valid email address."}), 400
    if len(password) < 6:
        return jsonify({"error": "Password must be at least 6 characters."}), 400
    conn = db()
    if conn.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
        return jsonify({"error": "An account with this email already exists. Please log in."}), 409
    cur = conn.execute(
        """INSERT INTO users(name,email,password_hash,signup_role,headline,skills,bio,company,location,phone,rate,created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (name, email, generate_password_hash(password), role,
         clean(data.get("headline"), 120), clean(data.get("skills"), 300), clean(data.get("bio"), 1500),
         clean(data.get("company"), 120), clean(data.get("location"), 120), clean(data.get("phone"), 40),
         to_int(data.get("rate")), now()),
    )
    token = new_session(conn, cur.lastrowid)
    conn.commit()
    user = conn.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
    return jsonify({"token": token, "user": own_user(user)}), 201


@app.post("/api/login")
def login():
    data = request.get_json(silent=True) or {}
    email = clean(data.get("email"), 120).lower()
    conn = db()
    user = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    if not user or not check_password_hash(user["password_hash"], str(data.get("password") or "")):
        return jsonify({"error": "Incorrect email or password."}), 401
    token = new_session(conn, user["id"])
    conn.commit()
    return jsonify({"token": token, "user": own_user(user)})


@app.post("/api/logout")
@login_required
def logout():
    header = request.headers.get("Authorization", "")
    conn = db()
    conn.execute("DELETE FROM sessions WHERE token = ?", (header[7:],))
    conn.commit()
    return jsonify({"ok": True})


@app.get("/api/me")
@login_required
def me():
    return jsonify({"user": own_user(current_user())})


@app.put("/api/me")
@login_required
def update_me():
    data = request.get_json(silent=True) or {}
    name = clean(data.get("name"), 80)
    if not name:
        return jsonify({"error": "Name cannot be empty."}), 400
    conn = db()
    conn.execute(
        """UPDATE users SET name=?, headline=?, skills=?, bio=?, company=?, location=?, phone=?, rate=? WHERE id=?""",
        (name, clean(data.get("headline"), 120), clean(data.get("skills"), 300), clean(data.get("bio"), 1500),
         clean(data.get("company"), 120), clean(data.get("location"), 120), clean(data.get("phone"), 40),
         to_int(data.get("rate")), current_user()["id"]),
    )
    conn.commit()
    user = conn.execute("SELECT * FROM users WHERE id = ?", (current_user()["id"],)).fetchone()
    return jsonify({"user": own_user(user)})


@app.get("/api/users/<int:uid>")
@login_required
def get_user(uid):
    conn = db()
    target = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    if not target:
        return jsonify({"error": "User not found."}), 404
    me_id = current_user()["id"]
    if uid == me_id or is_connected(conn, me_id, uid):
        return jsonify({"user": full_user(target), "full": True})
    return jsonify({"user": public_user(target), "full": False})


# ============================================================
# PROJECTS
# ============================================================
def project_row(conn, p, viewer_id=None):
    owner = conn.execute("SELECT id,name,headline,company FROM users WHERE id = ?", (p["owner_id"],)).fetchone()
    d = dict(p)
    d["owner"] = dict(owner) if owner else None
    d["request_count"] = conn.execute("SELECT COUNT(*) FROM requests WHERE project_id = ?", (p["id"],)).fetchone()[0]
    d["my_request"] = None
    if viewer_id:
        mine = conn.execute("SELECT id,status FROM requests WHERE project_id=? AND freelancer_id=?",
                            (p["id"], viewer_id)).fetchone()
        d["my_request"] = dict(mine) if mine else None
    return d


@app.get("/api/public/projects")
def public_projects():
    conn = db()
    items = conn.execute("SELECT * FROM projects WHERE status='open' ORDER BY created_at DESC LIMIT 6").fetchall()
    return jsonify({"projects": [project_row(conn, p) for p in items]})


@app.get("/api/projects")
@login_required
def list_projects():
    """scope=browse (open projects by other people) | mine (projects I posted)"""
    conn = db()
    uid = current_user()["id"]
    scope = request.args.get("scope", "browse")
    q = clean(request.args.get("q"), 80).lower()
    category = clean(request.args.get("category"), 60)
    if scope == "mine":
        items = conn.execute("SELECT * FROM projects WHERE owner_id=? ORDER BY created_at DESC", (uid,)).fetchall()
    else:
        items = conn.execute("SELECT * FROM projects WHERE owner_id<>? AND status='open' ORDER BY created_at DESC",
                             (uid,)).fetchall()
    corpus = profile_corpus(conn) if scope != "mine" else None
    out = []
    for p in items:
        if category and p["category"] != category:
            continue
        if q and q not in (p["title"] + " " + p["description"] + " " + p["skills"]).lower():
            continue
        row = project_row(conn, p, uid)
        if scope != "mine":
            row["match"] = match_for(conn, p, current_user(), corpus)
        out.append(row)
    if scope != "mine" and request.args.get("sort") == "match":
        out.sort(key=lambda r: -r["match"]["score"])
    return jsonify({"projects": out})


@app.get("/api/projects/<int:pid>")
@login_required
def get_project(pid):
    conn = db()
    p = conn.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
    if not p:
        return jsonify({"error": "Project not found."}), 404
    return jsonify({"project": project_row(conn, p, current_user()["id"])})


@app.post("/api/projects")
@login_required
def create_project():
    data = request.get_json(silent=True) or {}
    title, description = clean(data.get("title"), 140), clean(data.get("description"), 4000)
    if not title or not description:
        return jsonify({"error": "Title and description are required."}), 400
    user = current_user()
    conn = db()
    cur = conn.execute(
        """INSERT INTO projects(owner_id,title,description,category,skills,budget,deadline,experience,created_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (user["id"], title, description, clean(data.get("category"), 60), clean(data.get("skills"), 300),
         to_int(data.get("budget")), clean(data.get("deadline"), 20),
         clean(data.get("experience"), 20) or "any", now()),
    )
    pid = cur.lastrowid
    # Tell every other user that a new project is available.
    others = conn.execute("SELECT id FROM users WHERE id <> ?", (user["id"],)).fetchall()
    for o in others:
        push_notification(conn, o["id"], "new_project", f"New project: {title}",
                          f"Posted by {user['name']}" + (f" · budget ₹{to_int(data.get('budget')):,}" if data.get("budget") else ""),
                          f"browse.html?project={pid}")
    conn.commit()
    p = conn.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
    return jsonify({"project": project_row(conn, p, user["id"])}), 201


@app.patch("/api/projects/<int:pid>")
@login_required
def update_project(pid):
    conn = db()
    p = conn.execute("SELECT * FROM projects WHERE id=? AND owner_id=?", (pid, current_user()["id"])).fetchone()
    if not p:
        return jsonify({"error": "Project not found."}), 404
    status = (request.get_json(silent=True) or {}).get("status")
    if status not in ("open", "closed"):
        return jsonify({"error": "Invalid status."}), 400
    conn.execute("UPDATE projects SET status=? WHERE id=?", (status, pid))
    conn.commit()
    return jsonify({"ok": True})


@app.delete("/api/projects/<int:pid>")
@login_required
def delete_project(pid):
    conn = db()
    p = conn.execute("SELECT * FROM projects WHERE id=? AND owner_id=?", (pid, current_user()["id"])).fetchone()
    if not p:
        return jsonify({"error": "Project not found."}), 404
    conn.execute("DELETE FROM requests WHERE project_id=?", (pid,))
    conn.execute("DELETE FROM projects WHERE id=?", (pid,))
    conn.commit()
    return jsonify({"ok": True})


# ============================================================
# REQUESTS (freelancer -> project)
# ============================================================
@app.post("/api/projects/<int:pid>/requests")
@login_required
def send_request(pid):
    user = current_user()
    conn = db()
    p = conn.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
    if not p:
        return jsonify({"error": "Project not found."}), 404
    if p["owner_id"] == user["id"]:
        return jsonify({"error": "You cannot request your own project."}), 400
    if p["status"] != "open":
        return jsonify({"error": "This project is no longer open."}), 400
    if conn.execute("SELECT 1 FROM requests WHERE project_id=? AND freelancer_id=?", (pid, user["id"])).fetchone():
        return jsonify({"error": "You have already requested this project."}), 409
    data = request.get_json(silent=True) or {}
    cur = conn.execute(
        "INSERT INTO requests(project_id,freelancer_id,message,bid,created_at) VALUES (?,?,?,?,?)",
        (pid, user["id"], clean(data.get("message"), 2000), to_int(data.get("bid")), now()),
    )
    push_notification(conn, p["owner_id"], "request_received", f"{user['name']} requested your project",
                      f"“{p['title']}”", "my-projects.html?project=%d" % pid)
    conn.commit()
    return jsonify({"request_id": cur.lastrowid}), 201


def request_with_people(conn, r, viewer_id):
    p = conn.execute("SELECT * FROM projects WHERE id = ?", (r["project_id"],)).fetchone()
    freelancer = conn.execute("SELECT * FROM users WHERE id = ?", (r["freelancer_id"],)).fetchone()
    owner = conn.execute("SELECT * FROM users WHERE id = ?", (p["owner_id"],)).fetchone()
    d = dict(r)
    d["project"] = {"id": p["id"], "title": p["title"], "budget": p["budget"], "status": p["status"]}
    accepted = r["status"] == "accepted"
    d["freelancer"] = full_user(freelancer) if accepted else public_user(freelancer)
    d["owner"] = full_user(owner) if accepted else {"id": owner["id"], "name": owner["name"],
                                                    "headline": owner["headline"], "company": owner["company"]}
    d["has_resume"] = bool(conn.execute("SELECT 1 FROM resumes WHERE user_id=?", (r["freelancer_id"],)).fetchone())
    if viewer_id == p["owner_id"]:
        m = match_for(conn, p, freelancer)
        d["match"] = m
        d["analysis"] = ai.analyze_proposal(dict(p), r["message"], r["bid"], m)
    return d


@app.get("/api/requests/received")
@login_required
def requests_received():
    conn = db()
    uid = current_user()["id"]
    pid = request.args.get("project")
    sql = """SELECT r.* FROM requests r JOIN projects p ON p.id = r.project_id WHERE p.owner_id = ?"""
    args = [uid]
    if pid:
        sql += " AND p.id = ?"
        args.append(pid)
    sql += " ORDER BY r.created_at DESC"
    items = conn.execute(sql, args).fetchall()
    return jsonify({"requests": [request_with_people(conn, r, uid) for r in items]})


@app.get("/api/requests/sent")
@login_required
def requests_sent():
    conn = db()
    uid = current_user()["id"]
    items = conn.execute("SELECT * FROM requests WHERE freelancer_id=? ORDER BY created_at DESC", (uid,)).fetchall()
    return jsonify({"requests": [request_with_people(conn, r, uid) for r in items]})


def decide(rid, decision):
    conn = db()
    user = current_user()
    r = conn.execute(
        """SELECT r.* FROM requests r JOIN projects p ON p.id=r.project_id WHERE r.id=? AND p.owner_id=?""",
        (rid, user["id"])).fetchone()
    if not r:
        return jsonify({"error": "Request not found."}), 404
    if r["status"] != "pending":
        return jsonify({"error": "This request was already answered."}), 400
    p = conn.execute("SELECT * FROM projects WHERE id=?", (r["project_id"],)).fetchone()
    conn.execute("UPDATE requests SET status=?, decided_at=? WHERE id=?", (decision, now(), rid))
    if decision == "accepted":
        push_notification(conn, r["freelancer_id"], "request_accepted",
                          f"{user['name']} accepted your request",
                          f"“{p['title']}” — you can now see each other's profile and chat.",
                          f"chat.html?with={user['id']}")
    else:
        push_notification(conn, r["freelancer_id"], "request_rejected",
                          f"Your request for “{p['title']}” was declined", f"By {user['name']}", "my-requests.html")
    conn.commit()
    r = conn.execute("SELECT * FROM requests WHERE id=?", (rid,)).fetchone()
    return jsonify({"request": request_with_people(conn, r, user["id"])})


@app.post("/api/requests/<int:rid>/accept")
@login_required
def accept_request(rid):
    return decide(rid, "accepted")


@app.post("/api/requests/<int:rid>/reject")
@login_required
def reject_request(rid):
    return decide(rid, "rejected")


@app.delete("/api/requests/<int:rid>")
@login_required
def withdraw_request(rid):
    conn = db()
    r = conn.execute("SELECT * FROM requests WHERE id=? AND freelancer_id=? AND status='pending'",
                     (rid, current_user()["id"])).fetchone()
    if not r:
        return jsonify({"error": "Only pending requests can be withdrawn."}), 404
    conn.execute("DELETE FROM requests WHERE id=?", (rid,))
    conn.commit()
    return jsonify({"ok": True})


# ============================================================
# NOTIFICATIONS
# ============================================================
@app.get("/api/notifications")
@login_required
def notifications():
    conn = db()
    uid = current_user()["id"]
    items = rows(conn.execute("SELECT * FROM notifications WHERE user_id=? ORDER BY id DESC LIMIT 80", (uid,)))
    unread = conn.execute("SELECT COUNT(*) FROM notifications WHERE user_id=? AND is_read=0", (uid,)).fetchone()[0]
    return jsonify({"notifications": items, "unread": unread})


@app.post("/api/notifications/read")
@login_required
def notifications_read():
    conn = db()
    uid = current_user()["id"]
    ids = (request.get_json(silent=True) or {}).get("ids")
    if ids:
        for i in ids:
            conn.execute("UPDATE notifications SET is_read=1 WHERE id=? AND user_id=?", (to_int(i), uid))
    else:
        conn.execute("UPDATE notifications SET is_read=1 WHERE user_id=?", (uid,))
    conn.commit()
    return jsonify({"ok": True})


# ============================================================
# CHAT  (only between users with an accepted request)
# ============================================================
def message_dict(m):
    out = {"id": m["id"], "sender_id": m["sender_id"], "receiver_id": m["receiver_id"], "body": m["body"],
           "kind": m["kind"], "is_read": m["is_read"], "created_at": m["created_at"]}
    if m["kind"] == "file":
        out["file"] = {"name": m["file_name"], "size": m["file_size"], "is_image": m["file_type"].startswith("image/")}
    return out


@app.get("/api/chats")
@login_required
def chats():
    conn = db()
    uid = current_user()["id"]
    pairs = conn.execute(
        """SELECT DISTINCT CASE WHEN p.owner_id = ? THEN r.freelancer_id ELSE p.owner_id END AS other_id
           FROM requests r JOIN projects p ON p.id = r.project_id
           WHERE r.status='accepted' AND (p.owner_id = ? OR r.freelancer_id = ?)""",
        (uid, uid, uid)).fetchall()
    out = []
    for pr in pairs:
        other = conn.execute("SELECT * FROM users WHERE id=?", (pr["other_id"],)).fetchone()
        if not other:
            continue
        last = conn.execute(
            """SELECT * FROM messages WHERE (sender_id=? AND receiver_id=?) OR (sender_id=? AND receiver_id=?)
               ORDER BY id DESC LIMIT 1""", (uid, other["id"], other["id"], uid)).fetchone()
        unread = conn.execute("SELECT COUNT(*) FROM messages WHERE sender_id=? AND receiver_id=? AND is_read=0",
                              (other["id"], uid)).fetchone()[0]
        projects = [r["title"] for r in conn.execute(
            """SELECT p.title FROM requests r JOIN projects p ON p.id=r.project_id
               WHERE r.status='accepted' AND ((p.owner_id=? AND r.freelancer_id=?) OR (p.owner_id=? AND r.freelancer_id=?))""",
            (uid, other["id"], other["id"], uid)).fetchall()]
        out.append({"user": public_user(other), "last": message_dict(last) if last else None,
                    "unread": unread, "projects": projects})
    out.sort(key=lambda c: c["last"]["created_at"] if c["last"] else 0, reverse=True)
    return jsonify({"chats": out})


@app.get("/api/chats/<int:other>/messages")
@login_required
def chat_messages(other):
    conn = db()
    uid = current_user()["id"]
    if not is_connected(conn, uid, other):
        return jsonify({"error": "Chat is enabled only after a request is accepted."}), 403
    items = conn.execute(
        """SELECT * FROM messages WHERE (sender_id=? AND receiver_id=?) OR (sender_id=? AND receiver_id=?)
           ORDER BY id ASC""", (uid, other, other, uid)).fetchall()
    conn.execute("UPDATE messages SET is_read=1 WHERE sender_id=? AND receiver_id=?", (other, uid))
    conn.commit()
    socketio.emit("messages-read", {"by": uid}, to=f"user-{other}")
    return jsonify({"messages": [message_dict(m) for m in items]})


@app.post("/api/chats/<int:other>/read")
@login_required
def mark_chat_read(other):
    conn = db()
    uid = current_user()["id"]
    conn.execute("UPDATE messages SET is_read=1 WHERE sender_id=? AND receiver_id=?", (other, uid))
    conn.commit()
    socketio.emit("messages-read", {"by": uid}, to=f"user-{other}")
    return jsonify({"ok": True})


def store_message(conn, sender, receiver, body, kind="text"):
    cur = conn.execute("INSERT INTO messages(sender_id,receiver_id,body,kind,created_at) VALUES (?,?,?,?,?)",
                       (sender, receiver, body, kind, now()))
    m = conn.execute("SELECT * FROM messages WHERE id=?", (cur.lastrowid,)).fetchone()
    payload = message_dict(m)
    socketio.emit("message", payload, to=f"user-{receiver}")
    socketio.emit("message", payload, to=f"user-{sender}")
    return payload


@app.post("/api/chats/<int:other>/messages")
@login_required
def send_message(other):
    conn = db()
    uid = current_user()["id"]
    if not is_connected(conn, uid, other):
        return jsonify({"error": "Chat is enabled only after a request is accepted."}), 403
    body = clean((request.get_json(silent=True) or {}).get("body"), 4000)
    if not body:
        return jsonify({"error": "Message is empty."}), 400
    payload = store_message(conn, uid, other, body)
    conn.commit()
    return jsonify({"message": payload}), 201


IMAGE_MAGIC = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"), (b"GIF8", "image/gif"))
CHAT_FILE_LIMIT = 25 * 1024 * 1024


def sniff_image(data):
    for magic, mime in IMAGE_MAGIC:
        if data.startswith(magic):
            return mime
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return ""


@app.post("/api/chats/<int:other>/files")
@login_required
def send_chat_file(other):
    """Share a file inside a chat. Stored encrypted; only the two people in the chat can open it."""
    conn = db()
    uid = current_user()["id"]
    if not is_connected(conn, uid, other):
        return jsonify({"error": "Chat is enabled only after a request is accepted."}), 403
    up = request.files.get("file")
    if not up or not up.filename:
        return jsonify({"error": "Choose a file to send."}), 400
    name = safe_name(up.filename)
    if "." in name and name.rsplit(".", 1)[-1].lower() in BLOCKED_EXT:
        return jsonify({"error": "This file type is blocked for security."}), 400
    data = up.read()
    if not data:
        return jsonify({"error": "The file is empty."}), 400
    if len(data) > CHAT_FILE_LIMIT:
        return jsonify({"error": "Files in chat can be up to 25 MB."}), 413
    os.makedirs(os.path.join(STORAGE_DIR, "chat"), exist_ok=True)
    stored = f"chat/{secrets.token_hex(16)}.enc"
    with open(os.path.join(STORAGE_DIR, stored), "wb") as fh:
        fh.write(get_fernet().encrypt(data))
    caption = clean(request.form.get("body"), 1000)
    cur = conn.execute(
        "INSERT INTO messages(sender_id,receiver_id,body,kind,created_at,file_name,file_stored,file_size,file_type) VALUES (?,?,?,?,?,?,?,?,?)",
        (uid, other, caption, "file", now(), name, stored, len(data), sniff_image(data)))
    m = conn.execute("SELECT * FROM messages WHERE id=?", (cur.lastrowid,)).fetchone()
    payload = message_dict(m)
    conn.commit()
    socketio.emit("message", payload, to=f"user-{other}")
    socketio.emit("message", payload, to=f"user-{uid}")
    return jsonify({"message": payload}), 201


@app.get("/api/chat-files/<int:mid>")
@login_required
def get_chat_file(mid):
    conn = db()
    uid = current_user()["id"]
    m = conn.execute("SELECT * FROM messages WHERE id=? AND kind='file'", (mid,)).fetchone()
    if not m or uid not in (m["sender_id"], m["receiver_id"]):
        return jsonify({"error": "File not found."}), 404
    try:
        with open(os.path.join(STORAGE_DIR, m["file_stored"]), "rb") as fh:
            data = get_fernet().decrypt(fh.read())
    except (OSError, InvalidToken):
        return jsonify({"error": "Stored file is missing or corrupted."}), 500
    inline = bool(m["file_type"]) and request.args.get("inline") == "1"
    resp = Response(data, mimetype=m["file_type"] if inline else "application/octet-stream")
    from urllib.parse import quote
    resp.headers["Content-Disposition"] = f"{'inline' if inline else 'attachment'}; filename*=UTF-8''{quote(m['file_name'])}"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@app.get("/api/unread-count")
@login_required
def unread_count():
    conn = db()
    uid = current_user()["id"]
    n = conn.execute("SELECT COUNT(*) FROM messages WHERE receiver_id=? AND is_read=0", (uid,)).fetchone()[0]
    return jsonify({"messages": n})


# ============================================================
# DASHBOARD
# ============================================================
@app.get("/api/dashboard")
@login_required
def dashboard():
    conn = db()
    uid = current_user()["id"]
    one = lambda sql, *a: conn.execute(sql, a).fetchone()[0]
    stats = {
        "projects_posted": one("SELECT COUNT(*) FROM projects WHERE owner_id=?", uid),
        "requests_received": one("""SELECT COUNT(*) FROM requests r JOIN projects p ON p.id=r.project_id
                                    WHERE p.owner_id=? AND r.status='pending'""", uid),
        "requests_sent": one("SELECT COUNT(*) FROM requests WHERE freelancer_id=?", uid),
        "accepted": one("""SELECT COUNT(*) FROM requests r JOIN projects p ON p.id=r.project_id
                           WHERE r.status='accepted' AND (p.owner_id=? OR r.freelancer_id=?)""", uid, uid),
        "open_projects": one("SELECT COUNT(*) FROM projects WHERE owner_id<>? AND status='open'", uid),
    }
    latest = conn.execute("SELECT * FROM projects WHERE owner_id<>? AND status='open' ORDER BY created_at DESC LIMIT 4",
                          (uid,)).fetchall()
    return jsonify({"stats": stats, "latest": [project_row(conn, p, uid) for p in latest]})


# ============================================================
# PART 6: RESUME & PORTFOLIO
#   resume upload (PDF) · preview/download · portfolio with images + GitHub links
#   AI skill extraction · resume-to-project matching · missing-skill recommendations
# ============================================================
RESUME_DIR = lambda: os.path.join(STORAGE_DIR, "resumes")
PORTFOLIO_DIR = lambda: os.path.join(STORAGE_DIR, "portfolio")
IMAGE_TYPES = {b"\x89PNG\r\n\x1a\n": "png", b"\xff\xd8\xff": "jpg", b"GIF87a": "gif", b"GIF89a": "gif"}
GITHUB_RE = re.compile(r"^https?://(www\.)?github\.com/[\w.\-]+(/[\w.\-]+)*/?$", re.I)
URL_RE = re.compile(r"^https?://[^\s<>\"']+$", re.I)


def image_ext(data):
    for magic, ext in IMAGE_TYPES.items():
        if data.startswith(magic):
            return ext
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def resume_access(conn, viewer_id, owner_id):
    """Self, connected collaborators, or a client whose project this freelancer requested may open the resume."""
    if viewer_id == owner_id or is_connected(conn, viewer_id, owner_id):
        return True
    return conn.execute(
        """SELECT 1 FROM requests r JOIN projects p ON p.id=r.project_id
           WHERE p.owner_id=? AND r.freelancer_id=? LIMIT 1""", (viewer_id, owner_id)).fetchone() is not None


def portfolio_tags(conn, uid):
    return ", ".join(t["tags"] for t in conn.execute("SELECT tags FROM portfolio_items WHERE user_id=?", (uid,)) if t["tags"])


def resume_meta(r, own=True):
    a = json.loads(r["analysis"] or "{}")
    meta = {"filename": r["filename"], "size": r["size"], "pages": r["pages"], "uploaded_at": r["uploaded_at"],
            "sha256": r["sha256"], "skills": a.get("skills", []), "years": a.get("years"), "years_note": a.get("years_note", "")}
    if own:
        meta["analysis"] = a
    return meta


def profile_skill_set(conn, uid):
    u = conn.execute("SELECT skills FROM users WHERE id=?", (uid,)).fetchone()
    have = ai.skill_list(u["skills"]) if u else []
    r = conn.execute("SELECT analysis FROM resumes WHERE user_id=?", (uid,)).fetchone()
    if r:
        have += json.loads(r["analysis"] or "{}").get("skill_names", [])
    have += ai.skill_list(portfolio_tags(conn, uid))
    return list(dict.fromkeys(have))


@app.get("/api/resume")
@login_required
def my_resume():
    r = db().execute("SELECT * FROM resumes WHERE user_id=?", (current_user()["id"],)).fetchone()
    return jsonify({"resume": resume_meta(r) if r else None})


@app.post("/api/resume")
@login_required
def upload_resume():
    conn, user = db(), current_user()
    up = request.files.get("file")
    if not up or not up.filename:
        return jsonify({"error": "Choose a PDF file to upload."}), 400
    data = up.read()
    if len(data) > 10 * 1024 * 1024:
        return jsonify({"error": "Resume must be 10 MB or smaller."}), 413
    if not up.filename.lower().endswith(".pdf"):
        return jsonify({"error": "Only PDF resumes are supported."}), 400
    try:
        text, pages = rs.pdf_to_text(data)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    analysis = rs.analyze_resume(text, portfolio_tags(conn, user["id"]), pages)
    os.makedirs(RESUME_DIR(), exist_ok=True)
    old = conn.execute("SELECT stored_name FROM resumes WHERE user_id=?", (user["id"],)).fetchone()
    stored = f"resumes/{user['id']}-{secrets.token_hex(12)}.enc"
    with open(os.path.join(STORAGE_DIR, stored), "wb") as fh:
        fh.write(get_fernet().encrypt(data))
    conn.execute(
        """INSERT INTO resumes(user_id,filename,stored_name,size,sha256,pages,text,analysis,uploaded_at) VALUES (?,?,?,?,?,?,?,?,?)
           ON CONFLICT(user_id) DO UPDATE SET filename=excluded.filename, stored_name=excluded.stored_name, size=excluded.size,
             sha256=excluded.sha256, pages=excluded.pages, text=excluded.text, analysis=excluded.analysis, uploaded_at=excluded.uploaded_at""",
        (user["id"], safe_name(up.filename), stored, len(data), hashlib.sha256(data).hexdigest(), pages, text[:30000],
         json.dumps(analysis), now()))
    conn.commit()
    if old:
        try:
            os.remove(os.path.join(STORAGE_DIR, old["stored_name"]))
        except OSError:
            pass
    return jsonify({"resume": resume_meta(conn.execute("SELECT * FROM resumes WHERE user_id=?", (user["id"],)).fetchone())}), 201


@app.delete("/api/resume")
@login_required
def delete_resume():
    conn, uid = db(), current_user()["id"]
    r = conn.execute("SELECT stored_name FROM resumes WHERE user_id=?", (uid,)).fetchone()
    if r:
        try:
            os.remove(os.path.join(STORAGE_DIR, r["stored_name"]))
        except OSError:
            pass
        conn.execute("DELETE FROM resumes WHERE user_id=?", (uid,))
        conn.commit()
    return jsonify({"ok": True})


@app.get("/api/users/<int:uid>/resume")
@login_required
def user_resume(uid):
    conn, me_id = db(), current_user()["id"]
    r = conn.execute("SELECT * FROM resumes WHERE user_id=?", (uid,)).fetchone()
    allowed = resume_access(conn, me_id, uid)
    out = {"exists": bool(r), "allowed": allowed, "own": uid == me_id}
    if r and allowed:
        out["resume"] = resume_meta(r, own=(uid == me_id))
    return jsonify(out)


@app.get("/api/users/<int:uid>/resume/file")
@login_required
def user_resume_file(uid):
    conn = db()
    r = conn.execute("SELECT * FROM resumes WHERE user_id=?", (uid,)).fetchone()
    if not r:
        return jsonify({"error": "No resume uploaded."}), 404
    if not resume_access(conn, current_user()["id"], uid):
        return jsonify({"error": "The resume is shared with project owners you request, and with accepted collaborators."}), 403
    try:
        with open(os.path.join(STORAGE_DIR, r["stored_name"]), "rb") as fh:
            data = get_fernet().decrypt(fh.read())
    except (OSError, InvalidToken):
        return jsonify({"error": "Stored resume is missing or corrupted."}), 500
    if hashlib.sha256(data).hexdigest() != r["sha256"]:
        return jsonify({"error": "Integrity check failed."}), 500
    download = request.args.get("download") == "1"
    resp = send_file(io.BytesIO(data), mimetype="application/pdf", as_attachment=download, download_name=r["filename"])
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/me/resume/apply-skills")
@login_required
def apply_resume_skills():
    conn, uid = db(), current_user()["id"]
    chosen = (request.get_json(silent=True) or {}).get("skills") or []
    r = conn.execute("SELECT analysis FROM resumes WHERE user_id=?", (uid,)).fetchone()
    allowed = set(json.loads(r["analysis"] or "{}").get("skill_names", [])) if r else set()
    wanted = [str(x).lower() for x in chosen if str(x).lower() in allowed]
    u = conn.execute("SELECT skills FROM users WHERE id=?", (uid,)).fetchone()
    current = [x.strip() for x in re.split(r"[,;]", u["skills"] or "") if x.strip()]
    seen = {ai.skill_list(c)[0] for c in current if ai.skill_list(c)}
    for w in wanted:
        if w not in seen:
            current.append(rs.pretty_skill(w))
            seen.add(w)
    conn.execute("UPDATE users SET skills=? WHERE id=?", (", ".join(current)[:300], uid))
    conn.commit()
    return jsonify({"skills": ", ".join(current)[:300]})


# ---------------------------------------------------------------- matching + gaps
def open_projects_for(conn, uid):
    return conn.execute("SELECT * FROM projects WHERE owner_id<>? AND status='open'", (uid,)).fetchall()


def required_skills_of(p):
    req = ai.skill_list(p["skills"])
    return req or [s["skill"] for s in rs.extract_skills(f"{p['title']} {p['description']}")]


def demand_map(conn, uid):
    demand = {}
    for p in open_projects_for(conn, uid):
        for sk in required_skills_of(p):
            demand[sk] = demand.get(sk, 0) + 1
    return demand


@app.post("/api/resume/match")
@login_required
def resume_match_route():
    """Match MY resume + profile against an open project or any pasted job description."""
    conn, user = db(), current_user()
    data = request.get_json(silent=True) or {}
    pid, job = to_int(data.get("project_id")), clean(data.get("job_text"), 6000)
    if pid:
        p = conn.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
        if not p:
            return jsonify({"error": "Project not found."}), 404
        project, title = dict(p), p["title"]
    elif job:
        skills = ", ".join(s["skill"] for s in rs.extract_skills(job))
        project, title = {"title": "", "description": job, "skills": skills, "budget": 0, "experience": "any"}, "Pasted job description"
    else:
        return jsonify({"error": "Choose a project or paste a job description."}), 400
    r = conn.execute("SELECT * FROM resumes WHERE user_id=?", (user["id"],)).fetchone()
    a = json.loads(r["analysis"]) if r else {}
    result = rs.resume_match(project, person_dict(user), a.get("skill_names", []) + ai.skill_list(portfolio_tags(conn, user["id"])),
                             r["text"] if r else "", a.get("years"), profile_corpus(conn), demand_map(conn, user["id"]))
    result["title"] = title
    result["has_resume"] = bool(r)
    return jsonify(result)


@app.get("/api/me/skill-gaps")
@login_required
def skill_gaps():
    """Which skills would unlock the most open projects for me?"""
    conn, uid = db(), current_user()["id"]
    have = profile_skill_set(conn, uid)
    demand_all, missing_demand, fits = {}, {}, []
    projects = open_projects_for(conn, uid)
    for p in projects:
        req = required_skills_of(p)
        matched, missing = ai.skills_overlap(req, have)
        for sk in req:
            demand_all[sk] = demand_all.get(sk, 0) + 1
        for sk in missing:
            missing_demand[sk] = missing_demand.get(sk, 0) + 1
        if req:
            fits.append(len(matched) / len(req))
    ranked = sorted(missing_demand, key=lambda k: -missing_demand[k])
    recs = rs.skill_recommendations(ranked, have, missing_demand, limit=10)
    top_have = sorted([s for s in have if demand_all.get(s)], key=lambda s: -demand_all[s])[:8]
    return jsonify({
        "have": [{"skill": s, "pretty": rs.pretty_skill(s), "demand": demand_all.get(s, 0)} for s in have],
        "in_demand_you_have": [{"skill": rs.pretty_skill(s), "demand": demand_all[s]} for s in top_have],
        "recommendations": recs, "open_projects": len(projects),
        "strong_fits": sum(1 for f in fits if f >= 0.67), "avg_coverage": round(100 * sum(fits) / len(fits)) if fits else 0,
    })


# ---------------------------------------------------------------- portfolio
def portfolio_item_dict(conn, it):
    imgs = [{"id": i["id"], "url": "/api/portfolio-images/" + i["stored_name"]}
            for i in conn.execute("SELECT * FROM portfolio_images WHERE item_id=? ORDER BY id", (it["id"],))]
    d = dict(it)
    d["images"] = imgs
    return d


def validate_portfolio_form(form):
    title = clean(form.get("title"), 120)
    if not title:
        return None, "Give the project a title."
    gh, url = clean(form.get("github_url"), 300), clean(form.get("project_url"), 300)
    if gh and not GITHUB_RE.match(gh):
        return None, "GitHub link must look like https://github.com/username/repository"
    if url and not URL_RE.match(url):
        return None, "Live project link must start with http:// or https://"
    return {"title": title, "description": clean(form.get("description"), 1500), "github_url": gh, "project_url": url,
            "tags": clean(form.get("tags"), 200)}, None


def save_images(conn, item_id, files):
    existing = conn.execute("SELECT COUNT(*) FROM portfolio_images WHERE item_id=?", (item_id,)).fetchone()[0]
    saved = 0
    os.makedirs(PORTFOLIO_DIR(), exist_ok=True)
    for f in files:
        if not f or not f.filename:
            continue
        if existing + saved >= 4:
            return "Up to 4 images per project — extra images were skipped."
        data = f.read()
        if len(data) > 3 * 1024 * 1024:
            return f"{safe_name(f.filename)} is larger than 3 MB."
        ext = image_ext(data)
        if not ext:
            return f"{safe_name(f.filename)} is not a PNG, JPG, GIF or WebP image."
        name = f"{secrets.token_hex(16)}.{ext}"
        with open(os.path.join(PORTFOLIO_DIR(), name), "wb") as fh:
            fh.write(data)
        conn.execute("INSERT INTO portfolio_images(item_id,stored_name,created_at) VALUES (?,?,?)", (item_id, name, now()))
        saved += 1
    return None


@app.get("/api/portfolio")
@login_required
def list_portfolio():
    conn = db()
    uid = to_int(request.args.get("user")) or current_user()["id"]
    items = conn.execute("SELECT * FROM portfolio_items WHERE user_id=? ORDER BY id DESC", (uid,)).fetchall()
    return jsonify({"items": [portfolio_item_dict(conn, i) for i in items]})


@app.post("/api/portfolio")
@login_required
def add_portfolio():
    conn, user = db(), current_user()
    data, err = validate_portfolio_form(request.form)
    if err:
        return jsonify({"error": err}), 400
    if conn.execute("SELECT COUNT(*) FROM portfolio_items WHERE user_id=?", (user["id"],)).fetchone()[0] >= 20:
        return jsonify({"error": "You can add up to 20 portfolio projects."}), 400
    cur = conn.execute("INSERT INTO portfolio_items(user_id,title,description,project_url,github_url,tags,created_at) VALUES (?,?,?,?,?,?,?)",
                       (user["id"], data["title"], data["description"], data["project_url"], data["github_url"], data["tags"], now()))
    warn = save_images(conn, cur.lastrowid, request.files.getlist("images"))
    conn.commit()
    it = conn.execute("SELECT * FROM portfolio_items WHERE id=?", (cur.lastrowid,)).fetchone()
    return jsonify({"item": portfolio_item_dict(conn, it), "warning": warn}), 201


def own_item(conn, iid):
    return conn.execute("SELECT * FROM portfolio_items WHERE id=? AND user_id=?", (iid, current_user()["id"])).fetchone()


@app.post("/api/portfolio/<int:iid>")
@login_required
def edit_portfolio(iid):
    conn = db()
    if not own_item(conn, iid):
        return jsonify({"error": "Project not found."}), 404
    data, err = validate_portfolio_form(request.form)
    if err:
        return jsonify({"error": err}), 400
    conn.execute("UPDATE portfolio_items SET title=?, description=?, project_url=?, github_url=?, tags=? WHERE id=?",
                 (data["title"], data["description"], data["project_url"], data["github_url"], data["tags"], iid))
    warn = save_images(conn, iid, request.files.getlist("images"))
    conn.commit()
    return jsonify({"item": portfolio_item_dict(conn, conn.execute("SELECT * FROM portfolio_items WHERE id=?", (iid,)).fetchone()),
                    "warning": warn})


def remove_image_file(name):
    try:
        os.remove(os.path.join(PORTFOLIO_DIR(), name))
    except OSError:
        pass


@app.delete("/api/portfolio/<int:iid>")
@login_required
def delete_portfolio(iid):
    conn = db()
    if not own_item(conn, iid):
        return jsonify({"error": "Project not found."}), 404
    for i in conn.execute("SELECT stored_name FROM portfolio_images WHERE item_id=?", (iid,)).fetchall():
        remove_image_file(i["stored_name"])
    conn.execute("DELETE FROM portfolio_images WHERE item_id=?", (iid,))
    conn.execute("DELETE FROM portfolio_items WHERE id=?", (iid,))
    conn.commit()
    return jsonify({"ok": True})


@app.delete("/api/portfolio-image/<int:img_id>")
@login_required
def delete_portfolio_image(img_id):
    conn = db()
    row = conn.execute("""SELECT i.* FROM portfolio_images i JOIN portfolio_items p ON p.id=i.item_id
                          WHERE i.id=? AND p.user_id=?""", (img_id, current_user()["id"])).fetchone()
    if not row:
        return jsonify({"error": "Image not found."}), 404
    remove_image_file(row["stored_name"])
    conn.execute("DELETE FROM portfolio_images WHERE id=?", (img_id,))
    conn.commit()
    return jsonify({"ok": True})


@app.get("/api/portfolio-images/<name>")
def portfolio_image(name):
    """Portfolio images are a public showcase (random, unguessable names; PNG/JPG/GIF/WebP only — never SVG/HTML)."""
    if not re.fullmatch(r"[0-9a-f]{32}\.(png|jpg|gif|webp)", name):
        return jsonify({"error": "Not found"}), 404
    path = os.path.join(PORTFOLIO_DIR(), name)
    if not os.path.exists(path):
        return jsonify({"error": "Not found"}), 404
    resp = send_file(path, mimetype={"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}[name.rsplit(".", 1)[1]])
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


# ============================================================
# PROJECT WORKSPACE  (accepted collaborators only)
#   Part 3: tasks, progress & risk prediction
#   Part 4: secure file sharing with version control
# ============================================================
def workspace_access(conn, pid, uid):
    """Return (project, role) if uid is the owner or an accepted freelancer of a project that has a team, else (None, None)."""
    p = conn.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    if not p:
        return None, None
    accepted = [r["freelancer_id"] for r in conn.execute(
        "SELECT freelancer_id FROM requests WHERE project_id=? AND status='accepted'", (pid,))]
    if not accepted:
        return None, None
    if p["owner_id"] == uid:
        return p, "owner"
    if uid in accepted:
        return p, "freelancer"
    return None, None


def team_ids(conn, p):
    ids = [p["owner_id"]] + [r["freelancer_id"] for r in conn.execute(
        "SELECT freelancer_id FROM requests WHERE project_id=? AND status='accepted'", (p["id"],))]
    return ids


def team_members(conn, p):
    out = []
    for i, uid in enumerate(team_ids(conn, p)):
        u = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if u:
            d = full_user(u)
            d["role"] = "owner" if i == 0 else "freelancer"
            out.append(d)
    return out


def guard_workspace(pid):
    """Returns (conn, project, role, error_response)."""
    conn = db()
    p, role = workspace_access(conn, pid, current_user()["id"])
    if not p:
        return conn, None, None, (jsonify({"error": "Workspace not available. It opens once a freelancer is accepted."}), 403)
    return conn, p, role, None


def log_activity(conn, pid, uid, action, detail=""):
    conn.execute("INSERT INTO activity(project_id,user_id,action,detail,created_at) VALUES (?,?,?,?,?)",
                 (pid, uid, action, detail, now()))


def notify_team(conn, p, actor, ntype, title, body="", link=None):
    for uid in team_ids(conn, p):
        if uid != actor["id"]:
            push_notification(conn, uid, ntype, title, body, link or f"workspace.html?project={p['id']}")


def ws_changed(conn, p, actor):
    """Live-refresh the workspace for the other collaborators."""
    for uid in team_ids(conn, p):
        if uid != actor["id"]:
            socketio.emit("workspace-update", {"project_id": p["id"]}, to=f"user-{uid}")


def compute_insights(conn, p, today=None):
    tasks = rows(conn.execute("SELECT * FROM tasks WHERE project_id=? ORDER BY id", (p["id"],)))
    row = conn.execute("SELECT MIN(decided_at) FROM requests WHERE project_id=? AND status='accepted'", (p["id"],)).fetchone()
    start_ts = (row[0] if row and row[0] else p["created_at"])
    ids = team_ids(conn, p)
    msg = conn.execute(
        f"SELECT MAX(created_at) FROM messages WHERE kind='text' AND sender_id IN ({','.join('?'*len(ids))}) AND receiver_id IN ({','.join('?'*len(ids))})",
        ids + ids).fetchone()
    return ai.project_insights(dict(p), tasks, start_ts, msg[0] if msg and msg[0] else None, today)


def check_risk(conn, p, insights, actor=None):
    """Alert the team once when the predicted risk level escalates to HIGH."""
    prev = p["risk_level"] or ""
    level = insights["risk_level"]
    if level != prev:
        conn.execute("UPDATE projects SET risk_level=? WHERE id=?", (level, p["id"]))
        if level == "high":
            top = insights["factors"][0]["title"] if insights["factors"] else "multiple warning signs"
            for uid in team_ids(conn, p):
                push_notification(conn, uid, "risk_alert", f"“{p['title']}” is now at risk",
                                  f"AI risk score {insights['risk_score']}/100 — {top}.", f"workspace.html?project={p['id']}")


def task_dict(t):
    return dict(t)


@app.get("/api/workspaces")
@login_required
def list_workspaces():
    conn = db()
    uid = current_user()["id"]
    ids = {r[0] for r in conn.execute(
        """SELECT p.id FROM projects p WHERE p.owner_id=? AND EXISTS
           (SELECT 1 FROM requests r WHERE r.project_id=p.id AND r.status='accepted')""", (uid,))}
    ids |= {r[0] for r in conn.execute("SELECT project_id FROM requests WHERE freelancer_id=? AND status='accepted'", (uid,))}
    out = []
    for pid in sorted(ids, reverse=True):
        p, role = workspace_access(conn, pid, uid)
        if not p:
            continue
        ins = compute_insights(conn, p)
        files = conn.execute("SELECT COUNT(*) FROM files WHERE project_id=?", (pid,)).fetchone()[0]
        out.append({"project": {"id": p["id"], "title": p["title"], "deadline": p["deadline"], "budget": p["budget"],
                                "status": p["status"]},
                    "role": role, "team": [{"id": m["id"], "name": m["name"], "role": m["role"]} for m in team_members(conn, p)],
                    "insights": {k: ins[k] for k in ("progress", "total", "done", "risk_level", "risk_score", "headline",
                                                     "days_left", "predicted_completion")},
                    "files": files})
    return jsonify({"workspaces": out})


@app.get("/api/projects/<int:pid>/workspace")
@login_required
def get_workspace(pid):
    conn, p, role, err = guard_workspace(pid)
    if err:
        return err
    ins = compute_insights(conn, p)
    check_risk(conn, p, ins)
    conn.commit()
    tasks = [task_dict(t) for t in conn.execute("SELECT * FROM tasks WHERE project_id=? ORDER BY id", (pid,))]
    act = rows(conn.execute(
        """SELECT a.*, u.name AS user_name FROM activity a JOIN users u ON u.id=a.user_id
           WHERE a.project_id=? ORDER BY a.id DESC LIMIT 25""", (pid,)))
    return jsonify({"project": dict(p), "role": role, "team": team_members(conn, p), "tasks": tasks,
                    "insights": ins, "activity": act})


def task_payload(conn, p, data, existing=None):
    title = clean(data.get("title", existing["title"] if existing else ""), 140)
    if not title:
        return None, "Task title is required."
    status = data.get("status", existing["status"] if existing else "todo")
    priority = data.get("priority", existing["priority"] if existing else "medium")
    if status not in ("todo", "doing", "done") or priority not in ("low", "medium", "high"):
        return None, "Invalid status or priority."
    due = clean(data.get("due_date", existing["due_date"] if existing else ""), 10)
    if due and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", due):
        return None, "Due date must look like YYYY-MM-DD."
    assignee = data.get("assignee_id", existing["assignee_id"] if existing else None)
    assignee = to_int(assignee) or None
    if assignee and assignee not in team_ids(conn, p):
        return None, "Assignee must be a member of this project."
    return {"title": title, "description": clean(data.get("description", existing["description"] if existing else ""), 1500),
            "status": status, "priority": priority, "due_date": due, "assignee_id": assignee}, None


@app.post("/api/projects/<int:pid>/tasks")
@login_required
def create_task(pid):
    conn, p, role, err = guard_workspace(pid)
    if err:
        return err
    data, msg = task_payload(conn, p, request.get_json(silent=True) or {})
    if msg:
        return jsonify({"error": msg}), 400
    user = current_user()
    t = now()
    cur = conn.execute(
        """INSERT INTO tasks(project_id,title,description,status,priority,due_date,assignee_id,created_by,created_at,updated_at,completed_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (pid, data["title"], data["description"], data["status"], data["priority"], data["due_date"], data["assignee_id"],
         user["id"], t, t, t if data["status"] == "done" else None))
    log_activity(conn, pid, user["id"], "task_created", data["title"])
    check_risk(conn, p, compute_insights(conn, p))
    conn.commit()
    ws_changed(conn, p, user)
    return jsonify({"task": task_dict(conn.execute("SELECT * FROM tasks WHERE id=?", (cur.lastrowid,)).fetchone())}), 201


def task_for_user(conn, tid):
    t = conn.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
    if not t:
        return None, None, None
    p, role = workspace_access(conn, t["project_id"], current_user()["id"])
    return (t, p, role) if p else (None, None, None)


@app.patch("/api/tasks/<int:tid>")
@login_required
def update_task(tid):
    conn = db()
    t, p, role = task_for_user(conn, tid)
    if not t:
        return jsonify({"error": "Task not found."}), 404
    data, msg = task_payload(conn, p, request.get_json(silent=True) or {}, t)
    if msg:
        return jsonify({"error": msg}), 400
    user = current_user()
    completed = t["completed_at"]
    if data["status"] == "done" and t["status"] != "done":
        completed = now()
        log_activity(conn, p["id"], user["id"], "task_done", data["title"])
        notify_team(conn, p, user, "task_update", f"{user['name']} completed a task", f"“{data['title']}” in {p['title']}")
    elif data["status"] != "done":
        completed = None
        if data["status"] != t["status"]:
            log_activity(conn, p["id"], user["id"], "task_moved", f"{data['title']} → {data['status']}")
    conn.execute("""UPDATE tasks SET title=?,description=?,status=?,priority=?,due_date=?,assignee_id=?,updated_at=?,completed_at=? WHERE id=?""",
                 (data["title"], data["description"], data["status"], data["priority"], data["due_date"], data["assignee_id"],
                  now(), completed, tid))
    check_risk(conn, p, compute_insights(conn, p))
    conn.commit()
    ws_changed(conn, p, user)
    return jsonify({"task": task_dict(conn.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone())})


@app.delete("/api/tasks/<int:tid>")
@login_required
def delete_task(tid):
    conn = db()
    t, p, role = task_for_user(conn, tid)
    if not t:
        return jsonify({"error": "Task not found."}), 404
    if role != "owner" and t["created_by"] != current_user()["id"]:
        return jsonify({"error": "Only the project owner or the task creator can delete it."}), 403
    conn.execute("DELETE FROM tasks WHERE id=?", (tid,))
    log_activity(conn, p["id"], current_user()["id"], "task_deleted", t["title"])
    conn.commit()
    ws_changed(conn, p, current_user())
    return jsonify({"ok": True})


@app.get("/api/projects/<int:pid>/insights")
@login_required
def project_insights_route(pid):
    conn, p, role, err = guard_workspace(pid)
    if err:
        return err
    return jsonify({"insights": compute_insights(conn, p)})


# ------------------------------------------------------------ Part 4: secure files
BLOCKED_EXT = {"exe", "dll", "bat", "cmd", "msi", "scr", "com", "vbs", "ps1", "jar", "apk", "app", "pif", "cpl", "lnk"}
_fernet = None


def get_fernet():
    """Files are encrypted at rest (Fernet = AES-128-CBC + HMAC). The key lives in storage/.key or FREELANCEHUB_KEY."""
    global _fernet
    if _fernet:
        return _fernet
    key = os.environ.get("FREELANCEHUB_KEY", "").encode()
    if not key:
        os.makedirs(STORAGE_DIR, exist_ok=True)
        path = os.path.join(STORAGE_DIR, ".key")
        if os.path.exists(path):
            key = open(path, "rb").read().strip()
        else:
            key = Fernet.generate_key()
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(key)
    _fernet = Fernet(key)
    return _fernet


def safe_name(name):
    name = os.path.basename(str(name or "").replace("\\", "/")).strip().strip(".")
    name = re.sub(r'[\x00-\x1f<>:"|?*]+', "_", name)[:120]
    return name or "file"


def version_dict(v, names):
    return {"id": v["id"], "version": v["version"], "size": v["size"], "sha256": v["sha256"], "note": v["note"],
            "uploader": names.get(v["uploader_id"], "Unknown"), "uploader_id": v["uploader_id"], "created_at": v["created_at"]}


def files_payload(conn, pid):
    names = {u["id"]: u["name"] for u in conn.execute("SELECT id,name FROM users")}
    out = []
    for f in conn.execute("SELECT * FROM files WHERE project_id=? ORDER BY id DESC", (pid,)):
        vs = [version_dict(v, names) for v in conn.execute(
            "SELECT * FROM file_versions WHERE file_id=? ORDER BY version DESC", (f["id"],))]
        out.append({"id": f["id"], "name": f["name"], "created_by": f["created_by"], "created_at": f["created_at"],
                    "latest": vs[0] if vs else None, "versions": vs})
    return out


@app.get("/api/projects/<int:pid>/files")
@login_required
def list_files(pid):
    conn, p, role, err = guard_workspace(pid)
    if err:
        return err
    files = files_payload(conn, pid)
    return jsonify({"files": files, "total_size": sum(f["latest"]["size"] for f in files if f["latest"]),
                    "encryption": "AES (Fernet) at rest · SHA-256 integrity check on every download"})


@app.post("/api/projects/<int:pid>/files")
@login_required
def upload_file(pid):
    conn, p, role, err = guard_workspace(pid)
    if err:
        return err
    user = current_user()
    up = request.files.get("file")
    if not up or not up.filename:
        return jsonify({"error": "Choose a file to upload."}), 400
    name = safe_name(up.filename)
    if name.rsplit(".", 1)[-1].lower() in BLOCKED_EXT and "." in name:
        return jsonify({"error": "Executable file types are blocked for security."}), 400
    data = up.read()
    if not data:
        return jsonify({"error": "The file is empty."}), 400
    if len(data) > 25 * 1024 * 1024:
        return jsonify({"error": "File is larger than 25 MB."}), 413
    note = clean(request.form.get("note"), 300)
    fid = to_int(request.form.get("file_id"))
    f = None
    if fid:
        f = conn.execute("SELECT * FROM files WHERE id=? AND project_id=?", (fid, pid)).fetchone()
        if not f:
            return jsonify({"error": "File not found."}), 404
    else:
        f = conn.execute("SELECT * FROM files WHERE project_id=? AND lower(name)=lower(?)", (pid, name)).fetchone()
    sha = hashlib.sha256(data).hexdigest()
    if f:
        last = conn.execute("SELECT * FROM file_versions WHERE file_id=? ORDER BY version DESC LIMIT 1", (f["id"],)).fetchone()
        if last and last["sha256"] == sha:
            return jsonify({"error": f"Identical to the current version (v{last['version']}) — nothing to upload."}), 409
        version = (last["version"] if last else 0) + 1
    else:
        cur = conn.execute("INSERT INTO files(project_id,name,created_by,created_at) VALUES (?,?,?,?)", (pid, name, user["id"], now()))
        f = conn.execute("SELECT * FROM files WHERE id=?", (cur.lastrowid,)).fetchone()
        version = 1
    os.makedirs(os.path.join(STORAGE_DIR, str(pid)), exist_ok=True)
    stored = f"{pid}/{secrets.token_hex(16)}.enc"
    with open(os.path.join(STORAGE_DIR, stored), "wb") as fh:
        fh.write(get_fernet().encrypt(data))
    conn.execute("INSERT INTO file_versions(file_id,version,stored_name,size,sha256,uploader_id,note,created_at) VALUES (?,?,?,?,?,?,?,?)",
                 (f["id"], version, stored, len(data), sha, user["id"], note, now()))
    log_activity(conn, pid, user["id"], "file_uploaded" if version == 1 else "file_version", f"{f['name']} (v{version})")
    notify_team(conn, p, user, "file_update",
                f"{user['name']} {'uploaded' if version == 1 else 'uploaded v%d of' % version} {f['name']}", f"in “{p['title']}”")
    conn.commit()
    ws_changed(conn, p, user)
    return jsonify({"file": next(x for x in files_payload(conn, pid) if x["id"] == f["id"]), "version": version}), 201


def read_version(conn, vid, uid):
    """Load + decrypt + verify a stored version the user is allowed to see."""
    v = conn.execute("SELECT * FROM file_versions WHERE id=?", (vid,)).fetchone()
    if not v:
        return None, None, None, (jsonify({"error": "Version not found."}), 404)
    f = conn.execute("SELECT * FROM files WHERE id=?", (v["file_id"],)).fetchone()
    p, role = workspace_access(conn, f["project_id"], uid)
    if not p:
        return None, None, None, (jsonify({"error": "You do not have access to this file."}), 403)
    try:
        with open(os.path.join(STORAGE_DIR, v["stored_name"]), "rb") as fh:
            data = get_fernet().decrypt(fh.read())
    except (OSError, InvalidToken):
        return None, None, None, (jsonify({"error": "Stored file is missing or corrupted."}), 500)
    if hashlib.sha256(data).hexdigest() != v["sha256"]:
        return None, None, None, (jsonify({"error": "Integrity check failed — file was modified."}), 500)
    return f, v, data, None


@app.get("/api/file-versions/<int:vid>/download")
@login_required
def download_version(vid):
    conn = db()
    f, v, data, err = read_version(conn, vid, current_user()["id"])
    if err:
        return err
    log_activity(conn, f["project_id"], current_user()["id"], "file_downloaded", f"{f['name']} (v{v['version']})")
    conn.commit()
    base, _, ext = f["name"].rpartition(".")
    dl = f["name"] if v["version"] == 1 or not base else f"{base}_v{v['version']}.{ext}"
    resp = send_file(io.BytesIO(data), mimetype="application/octet-stream", as_attachment=True, download_name=dl)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-File-SHA256"] = v["sha256"]
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/api/files/<int:fid>/diff")
@login_required
def diff_versions(fid):
    conn = db()
    a, b = to_int(request.args.get("a")), to_int(request.args.get("b"))
    vs = {v["version"]: v for v in conn.execute("SELECT * FROM file_versions WHERE file_id=?", (fid,))}
    if a not in vs or b not in vs:
        return jsonify({"error": "Pick two existing versions."}), 400
    texts = []
    for n in (a, b):
        f, v, data, err = read_version(conn, vs[n]["id"], current_user()["id"])
        if err:
            return err
        if len(data) > 512 * 1024:
            return jsonify({"error": "File is too large to compare (max 512 KB)."}), 400
        try:
            texts.append(data.decode("utf-8").splitlines())
        except UnicodeDecodeError:
            return jsonify({"error": "Only text files (code, txt, md, csv, json…) can be compared."}), 400
    lines, added, removed = [], 0, 0
    for ln in difflib.unified_diff(texts[0], texts[1], f"v{a}", f"v{b}", lineterm="", n=2):
        kind = "meta" if ln.startswith(("---", "+++", "@@")) else "add" if ln.startswith("+") else "del" if ln.startswith("-") else "ctx"
        added += kind == "add"
        removed += kind == "del"
        lines.append({"type": kind, "text": ln})
    return jsonify({"lines": lines, "added": added, "removed": removed, "a": a, "b": b})


@app.post("/api/files/<int:fid>/restore")
@login_required
def restore_version(fid):
    conn = db()
    user = current_user()
    ver = to_int((request.get_json(silent=True) or {}).get("version"))
    row = conn.execute("SELECT * FROM file_versions WHERE file_id=? AND version=?", (fid, ver)).fetchone()
    if not row:
        return jsonify({"error": "Version not found."}), 404
    f, v, data, err = read_version(conn, row["id"], user["id"])
    if err:
        return err
    last = conn.execute("SELECT MAX(version) FROM file_versions WHERE file_id=?", (fid,)).fetchone()[0]
    if last == ver:
        return jsonify({"error": "That is already the current version."}), 400
    stored = f"{f['project_id']}/{secrets.token_hex(16)}.enc"
    with open(os.path.join(STORAGE_DIR, stored), "wb") as fh:
        fh.write(get_fernet().encrypt(data))
    conn.execute("INSERT INTO file_versions(file_id,version,stored_name,size,sha256,uploader_id,note,created_at) VALUES (?,?,?,?,?,?,?,?)",
                 (fid, last + 1, stored, len(data), v["sha256"], user["id"], f"Restored from v{ver}", now()))
    p, _ = workspace_access(conn, f["project_id"], user["id"])
    log_activity(conn, f["project_id"], user["id"], "file_restored", f"{f['name']}: v{ver} → v{last + 1}")
    notify_team(conn, p, user, "file_update", f"{user['name']} restored {f['name']} to v{ver}", f"in “{p['title']}”")
    conn.commit()
    ws_changed(conn, p, user)
    return jsonify({"file": next(x for x in files_payload(conn, f["project_id"]) if x["id"] == fid)})


@app.delete("/api/files/<int:fid>")
@login_required
def delete_file(fid):
    conn = db()
    f = conn.execute("SELECT * FROM files WHERE id=?", (fid,)).fetchone()
    if not f:
        return jsonify({"error": "File not found."}), 404
    p, role = workspace_access(conn, f["project_id"], current_user()["id"])
    if not p:
        return jsonify({"error": "You do not have access to this file."}), 403
    if role != "owner" and f["created_by"] != current_user()["id"]:
        return jsonify({"error": "Only the project owner or the uploader can delete a file."}), 403
    for v in conn.execute("SELECT * FROM file_versions WHERE file_id=?", (fid,)).fetchall():
        try:
            os.remove(os.path.join(STORAGE_DIR, v["stored_name"]))
        except OSError:
            pass
    conn.execute("DELETE FROM file_versions WHERE file_id=?", (fid,))
    conn.execute("DELETE FROM files WHERE id=?", (fid,))
    log_activity(conn, f["project_id"], current_user()["id"], "file_deleted", f["name"])
    conn.commit()
    return jsonify({"ok": True})


@app.errorhandler(Exception)
def on_any_error(e):
    """Always answer API calls with JSON so the UI can show the real reason."""
    from werkzeug.exceptions import HTTPException
    if isinstance(e, HTTPException):
        if request.path.startswith("/api/"):
            return jsonify({"error": e.description or e.name}), e.code
        return e
    app.logger.exception("Unhandled error on %s", request.path)
    if request.path.startswith("/api/"):
        return jsonify({"error": f"Server error: {type(e).__name__}: {e}"}), 500
    return "Server error", 500


@app.errorhandler(413)
def too_large(_e):
    return jsonify({"error": "File is larger than 25 MB."}), 413


# ============================================================
# SOCKET.IO  — live notifications, chat and video-call signalling
# ============================================================
sid_user = {}       # socket id -> user id
rooms = {}          # call room -> [socket ids]
user_rooms = {}     # socket id -> call room


@socketio.on("connect")
def on_connect(auth):
    token = (auth or {}).get("token") if isinstance(auth, dict) else None
    conn = standalone_db()
    try:
        user = user_from_token(token, conn)
    finally:
        conn.close()
    if not user:
        return False  # reject unauthenticated sockets
    sid_user[request.sid] = user["id"]
    join_room(f"user-{user['id']}")


def socket_user():
    return sid_user.get(request.sid)


def call_room_for(a, b):
    return f"call-{min(a, b)}-{max(a, b)}"


@socketio.on("call-invite")
def on_call_invite(data):
    uid = socket_user()
    target = to_int((data or {}).get("to"))
    conn = standalone_db()
    try:
        if not uid or not is_connected(conn, uid, target):
            emit("call-error", {"message": "You can only call people whose request was accepted."})
            return
        caller = conn.execute("SELECT id,name FROM users WHERE id=?", (uid,)).fetchone()
        room = call_room_for(uid, target)
        store_message(conn, uid, target, "Video call", "call")
        conn.commit()
    finally:
        conn.close()
    emit("incoming-call", {"from": {"id": caller["id"], "name": caller["name"]}, "room": room}, to=f"user-{target}")
    emit("call-ringing", {"room": room})


@socketio.on("call-decline")
def on_call_decline(data):
    uid = socket_user()
    target = to_int((data or {}).get("to"))
    if uid:
        emit("call-declined", {"by": uid}, to=f"user-{target}")


@socketio.on("call-cancel")
def on_call_cancel(data):
    uid = socket_user()
    target = to_int((data or {}).get("to"))
    if uid:
        emit("call-cancelled", {"by": uid}, to=f"user-{target}")


def allowed_in_room(uid, room):
    m = re.fullmatch(r"call-(\d+)-(\d+)", room or "")
    if not uid or not m:
        return False
    a, b = int(m.group(1)), int(m.group(2))
    if uid not in (a, b):
        return False
    conn = standalone_db()
    try:
        return is_connected(conn, a, b)
    finally:
        conn.close()


def leave_call_room(sid):
    room = user_rooms.pop(sid, None)
    if not room:
        return
    leave_room(room, sid=sid)
    if room in rooms:
        if sid in rooms[room]:
            rooms[room].remove(sid)
        emit("user-left", {"sid": sid}, to=room, include_self=False)
        if not rooms[room]:
            del rooms[room]


@socketio.on("join-room")
def on_join_room(data):
    room = (data or {}).get("room")
    uid = socket_user()
    if not allowed_in_room(uid, room):
        emit("room-error", {"message": "You are not allowed in this call."})
        return
    sid = request.sid
    if user_rooms.get(sid) == room:
        return
    leave_call_room(sid)
    members = rooms.setdefault(room, [])
    # drop stale sockets of the same user (e.g. page refresh)
    for old in list(members):
        if sid_user.get(old) == uid:
            members.remove(old)
            user_rooms.pop(old, None)
    if len(members) >= 2:
        emit("room-full", {"message": "This call already has two participants."})
        return
    join_room(room)
    members.append(sid)
    user_rooms[sid] = room
    role = "caller" if len(members) == 1 else "receiver"
    emit("room-joined", {"role": role, "users": len(members), "room": room, "sid": sid})
    if len(members) == 2:
        first, second = members
        emit("user-joined", {"sid": second}, to=first)
        emit("user-joined", {"sid": first}, to=second)


def relay(event, key):
    def handler(data):
        target = (data or {}).get("target")
        if not target or not (data or {}).get(key):
            return
        emit(event, {key: data[key], "sender": request.sid}, to=target)
    socketio.on_event(event, handler)


relay("offer", "offer")
relay("answer", "answer")
relay("ice-candidate", "candidate")


@socketio.on("call-state")
def on_call_state(data):
    """Tell the other participant about mic / camera / screen-share changes."""
    data = data or {}
    room, target = data.get("room"), data.get("target")
    if target and user_rooms.get(request.sid) == room:
        emit("call-state", {"sharing": bool(data.get("sharing")), "mic": data.get("mic", True),
                            "cam": data.get("cam", True), "sender": request.sid}, to=target)


@socketio.on("end-call")
def on_end_call(data):
    room = (data or {}).get("room")
    if room and user_rooms.get(request.sid) == room:
        emit("call-ended", {"sender": request.sid}, to=room, include_self=False)


@socketio.on("leave-call")
def on_leave_call():
    leave_call_room(request.sid)


@socketio.on("disconnect")
def on_disconnect():
    leave_call_room(request.sid)
    sid_user.pop(request.sid, None)


# ============================================================
# AI FEATURES (see ai_engine.py for the algorithms)
# ============================================================
DEMO_PROFILES = [
    {"name": "Aarav Sharma", "headline": "Full-stack developer", "skills": "python, flask, javascript, react, mongodb, api development", "bio": "6 years building web products", "rate": 1800},
    {"name": "Meera Iyer", "headline": "Backend & API engineer", "skills": "python, flask, django, rest api, mongodb, sql", "bio": "3 years of backend work", "rate": 1100},
    {"name": "Rohan Das", "headline": "Frontend developer", "skills": "javascript, react, html, css, ui development", "bio": "4 years of frontend work", "rate": 1250},
    {"name": "Ananya Rao", "headline": "Python & data specialist", "skills": "python, pandas, machine learning, data analysis", "bio": "1 year of data work", "rate": 650},
]


@app.get("/api/projects/<int:pid>/matches")
@login_required
def project_matches(pid):
    """AI freelancer matching for a project the current user owns."""
    conn = db()
    p = conn.execute("SELECT * FROM projects WHERE id=? AND owner_id=?", (pid, current_user()["id"])).fetchone()
    if not p:
        return jsonify({"error": "Project not found."}), 404
    corpus = profile_corpus(conn)
    existing = {r["freelancer_id"]: r["status"] for r in conn.execute("SELECT * FROM requests WHERE project_id=?", (pid,))}
    invited = {n["user_id"] for n in conn.execute(
        "SELECT user_id FROM notifications WHERE type='invite' AND link=?", (f"browse.html?project={pid}",))}
    out = []
    for u in conn.execute("SELECT * FROM users WHERE id<>?", (p["owner_id"],)).fetchall():
        m = match_for(conn, p, u, corpus)
        out.append({"user": public_user(u), "match": m, "request_status": existing.get(u["id"]),
                    "invited": u["id"] in invited})
    out.sort(key=lambda r: -r["match"]["score"])
    return jsonify({"matches": out[:10], "method": "55% skills · 20% TF-IDF text similarity · 10% budget fit · 10% track record · 5% availability"})


@app.post("/api/projects/<int:pid>/invite/<int:uid>")
@login_required
def invite_freelancer(pid, uid):
    conn = db()
    me_ = current_user()
    p = conn.execute("SELECT * FROM projects WHERE id=? AND owner_id=?", (pid, me_["id"])).fetchone()
    if not p or uid == me_["id"] or not conn.execute("SELECT 1 FROM users WHERE id=?", (uid,)).fetchone():
        return jsonify({"error": "Project or user not found."}), 404
    link = f"browse.html?project={pid}"
    if conn.execute("SELECT 1 FROM notifications WHERE type='invite' AND user_id=? AND link=?", (uid, link)).fetchone():
        return jsonify({"error": "Already invited."}), 409
    push_notification(conn, uid, "invite", f"{me_['name']} invited you to apply",
                      f"“{p['title']}” looks like a great match for your skills.", link)
    conn.commit()
    return jsonify({"ok": True})


@app.post("/api/projects/<int:pid>/analyze-draft")
@login_required
def analyze_draft(pid):
    """Freelancer previews AI feedback on a proposal before sending it."""
    conn = db()
    p = conn.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    if not p:
        return jsonify({"error": "Project not found."}), 404
    data = request.get_json(silent=True) or {}
    m = match_for(conn, p, current_user())
    return jsonify({"analysis": ai.analyze_proposal(dict(p), data.get("message"), to_int(data.get("bid")), m), "match": m})


@app.get("/api/health")
def api_health():
    return jsonify({"status": "ok", "service": "FreelanceHub API"})


@app.post("/api/ai/match")
def ai_match():
    """Skill-based talent search over real FreelanceHub members (falls back to sample profiles if few exist)."""
    data = request.get_json(silent=True) or {}
    skills = str(data.get("skills", "")).strip()
    if not ai.skill_list(skills):
        return jsonify({"error": "Please provide at least one skill."}), 400
    budget = to_int(data.get("budget"))
    conn = db()
    viewer = None
    header = request.headers.get("Authorization", "")
    if header.startswith("Bearer "):
        viewer = user_from_token(header[7:], conn)
    project = {"title": "", "description": data.get("description", ""), "skills": skills, "budget": budget}
    corpus = profile_corpus(conn)
    candidates = []
    for u in conn.execute("SELECT * FROM users").fetchall():
        if viewer and u["id"] == viewer["id"]:
            continue
        m = match_for(conn, project, u, corpus)
        if m["matched"]:
            candidates.append({"id": u["id"], "name": u["name"], "title": u["headline"] or "FreelanceHub member",
                               "rate": u["rate"], "real": True, **m})
    if len(candidates) < 3:  # sample profiles so the tool is useful on a fresh install
        for d in DEMO_PROFILES:
            m = ai.match_score(project, d, corpus, 0, 0)
            if m["matched"]:
                candidates.append({"id": None, "name": d["name"], "title": d["headline"], "rate": d["rate"], "real": False, **m})
    exp = str(data.get("experience", "any")).lower()
    for c in candidates:  # optional experience preference nudges the ranking only
        text = f"{c['title']}".lower()
        if exp != "any" and exp in text:
            c["score"] = min(99, c["score"] + 4)
    candidates.sort(key=lambda c: -c["score"])
    return jsonify({"matches": candidates[:8], "method": "55% skills · 20% TF-IDF text similarity · 10% budget fit · 10% track record · 5% availability",
                    "notice": "Rankings are explainable heuristics based on profile data — always review a profile before deciding."})


@app.post("/api/ai/analyze-proposal")
def ai_analyze_proposal():
    data = request.get_json(silent=True) or {}
    requirements, proposal = str(data.get("requirements", "")).strip(), str(data.get("proposal", "")).strip()
    if not requirements or not proposal:
        return jsonify({"error": "Both project requirements and proposal are required."}), 400
    project = {"title": "", "description": requirements, "skills": data.get("skills", ""), "budget": to_int(data.get("budget"))}
    a = ai.analyze_proposal(project, proposal, to_int(data.get("bid")))
    a["notice"] = "Decision support only — it checks wording and price, not the freelancer's real ability."
    a["summary"] = a["verdict"]
    return jsonify(a)


@app.post("/api/ai/estimate-budget")
def ai_estimate_budget():
    data = request.get_json(silent=True) or {}
    weeks, team = to_int(data.get("weeks")), to_int(data.get("team_size"), 1) or 1
    if weeks > 52 or team > 20:
        return jsonify({"error": "Duration must be 1–52 weeks and team size 1–20."}), 400
    category = str(data.get("category", "web"))
    cat_key = category
    conn = db()
    label_match = [c for c in ai.CATEGORY_MAP if ai.CATEGORY_MAP[c] == ai.CATEGORY_MAP.get(category.lower(), category.lower())]
    history = []
    if label_match:
        q = ",".join("?" * len(label_match))
        history = [r[0] for r in conn.execute(
            f"SELECT budget FROM projects WHERE budget>0 AND lower(category) IN ({q})", [c for c in label_match]).fetchall()]
    result = ai.estimate_budget(cat_key, str(data.get("complexity", "auto")).lower(), weeks, team,
                                data.get("description", ""), data.get("skills", ""), data.get("title", ""), history)
    return jsonify(result)


# ============================================================
# START
# ============================================================
init_db()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    print("=" * 46)
    print(" FreelanceHub is running")
    print(f" Open  http://localhost:{port}")
    print("=" * 46)
    socketio.run(app, host="0.0.0.0", port=port, debug=False, allow_unsafe_werkzeug=True)
