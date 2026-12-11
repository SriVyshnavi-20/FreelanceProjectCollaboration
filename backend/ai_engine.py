"""
FreelanceHub AI engine
======================
Transparent, explainable algorithms (no external model or API key needed).
Every score comes with the reasons that produced it, so users can see *why*.

  1. match_score()        – freelancer <-> project matching (skills, TF-IDF text similarity, budget fit, track record)
  2. analyze_proposal()   – requirement coverage, detail checklist, price fit
  3. estimate_budget()    – complexity detection + category rates + market history
  4. project_insights()   – progress, velocity, completion forecast and risk prediction
"""
import math
import re
from collections import Counter
from datetime import date, datetime, timedelta

# ------------------------------------------------------------------ text utils
STOP = set("""a an the and or but if then than that this these those with without for from into onto over under about
above below to of in on at by as is are was were be been being it its we you your our their they them he she his her i me my
can could should would will shall may might must do does did done have has had having not no yes all any each every per also
very more most some such only own same so too just get got make made need needs want wants looking build create using use
used able etc new good great best help project work working""".split())

SYNONYMS = {
    "js": "javascript", "node": "nodejs", "node.js": "nodejs", "reactjs": "react", "react.js": "react",
    "vue.js": "vue", "vuejs": "vue", "py": "python", "postgres": "postgresql", "mongo": "mongodb",
    "ml": "machine learning", "ai": "machine learning", "ui": "ui/ux", "ux": "ui/ux", "ui/ux design": "ui/ux",
    "restful": "rest api", "rest": "rest api", "api": "rest api", "apis": "rest api", "html5": "html", "css3": "css",
    "ts": "typescript", "golang": "go", "k8s": "kubernetes", "wordpress": "wordpress", "frontend": "front-end",
    "front end": "front-end", "backend": "back-end", "back end": "back-end", "fullstack": "full-stack",
    "full stack": "full-stack",
}


def tokenize(text):
    words = re.findall(r"[a-zA-Z][a-zA-Z0-9+#./-]*", str(text or "").lower())
    out = []
    for w in words:
        w = w.strip("./-")
        w = SYNONYMS.get(w, w)
        if len(w) >= 2 and w not in STOP:
            out.append(w)
    return out


def skill_list(csv):
    seen, out = set(), []
    for raw in re.split(r"[,;\n]", str(csv or "")):
        s = raw.strip().lower()
        s = SYNONYMS.get(s, s)
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def skills_overlap(required, have):
    """Return (matched, missing). Handles near matches such as 'react' vs 'react native'."""
    matched, missing = [], []
    for r in required:
        hit = any(r == h or (len(r) > 3 and (r in h or h in r)) for h in have)
        (matched if hit else missing).append(r)
    return matched, missing


def tfidf_cosine(a_tokens, b_tokens, corpus_docs):
    if not a_tokens or not b_tokens:
        return 0.0
    n = len(corpus_docs) + 2
    df = Counter()
    for d in corpus_docs:
        df.update(set(d))
    df.update(set(a_tokens))
    df.update(set(b_tokens))

    def vec(tokens):
        tf = Counter(tokens)
        return {t: (1 + math.log(c)) * (math.log(n / (1 + df[t])) + 1) for t, c in tf.items()}

    va, vb = vec(a_tokens), vec(b_tokens)
    dot = sum(va[t] * vb.get(t, 0) for t in va)
    na = math.sqrt(sum(v * v for v in va.values()))
    nb = math.sqrt(sum(v * v for v in vb.values()))
    return dot / (na * nb) if na and nb else 0.0


def label_for(score):
    return "Excellent" if score >= 80 else "Good" if score >= 60 else "Fair" if score >= 40 else "Low"


# ------------------------------------------------------------------ 1. matching
def match_score(project, person, corpus=None, accepted_count=0, active_count=0):
    """
    project: dict(title, description, skills, budget)
    person : dict(headline, skills, bio, rate)
    Weights: skills 55 · text similarity 20 · budget fit 10 · track record 10 · availability 5
    """
    required = skill_list(project.get("skills"))
    have = skill_list(person.get("skills"))
    matched, missing = skills_overlap(required, have)
    reasons = []

    # Skills (55) – if the project lists no skills, fall back to words found in the description
    if required:
        skill_pts = 55 * len(matched) / len(required)
        if matched:
            reasons.append(f"Has {len(matched)} of {len(required)} required skills ({', '.join(matched[:4])})")
        else:
            reasons.append("None of the required skills are listed on the profile")
    else:
        skill_pts = 0

    # Text similarity (20) – TF-IDF cosine between project text and profile text
    p_tokens = tokenize(f"{project.get('title','')} {project.get('description','')} {project.get('skills','')}")
    f_tokens = tokenize(f"{person.get('headline','')} {person.get('skills','')} {person.get('skills','')} {person.get('bio','')}")
    sim = tfidf_cosine(p_tokens, f_tokens, corpus or [])
    text_pts = 20 * min(1.0, sim * 2.2)
    if not required:
        # no explicit skills: let similarity carry the skills weight too
        skill_pts = 55 * min(1.0, sim * 2.2)
    if sim > 0.18:
        reasons.append("Profile wording closely matches the project description")

    # Budget fit (10)
    budget, rate = project.get("budget") or 0, person.get("rate") or 0
    if budget and rate:
        hours = budget / rate
        budget_pts = 10 if hours >= 40 else 10 * hours / 40
        reasons.append(f"Rate ₹{rate:,}/hr fits ≈{int(hours)} hours of work in the budget" if hours >= 20
                       else f"Rate ₹{rate:,}/hr leaves only ≈{int(hours)} hours in the budget")
    else:
        budget_pts = 6  # neutral when unknown

    # Track record (10): accepted projects + profile completeness
    complete = sum(bool(person.get(k)) for k in ("headline", "skills", "bio")) / 3
    track_pts = min(10, accepted_count * 3 + complete * 4)
    if accepted_count:
        reasons.append(f"{accepted_count} accepted project(s) on FreelanceHub")
    if complete < 0.67:
        reasons.append("Profile is incomplete — adding title/skills/bio improves visibility")

    # Availability (5)
    avail_pts = max(0, 5 - active_count)
    if active_count >= 3:
        reasons.append(f"Currently busy with {active_count} active projects")

    score = round(min(99, skill_pts + text_pts + budget_pts + track_pts + avail_pts))
    if not matched and required:
        score = min(score, 45)
    return {
        "score": score, "label": label_for(score), "matched": matched, "missing": missing,
        "breakdown": {"skills": round(skill_pts), "similarity": round(text_pts), "budget": round(budget_pts),
                      "track_record": round(track_pts), "availability": round(avail_pts)},
        "reasons": reasons,
    }


# ------------------------------------------------------------------ 2. proposal analysis
TIMELINE_RE = re.compile(r"\b(\d+|one|two|three|four|five|six)\s*[- ]?(day|days|week|weeks|month|months|hour|hours)\b|deadline|timeline|milestone|by\s+\w+day", re.I)
CHECKS = [
    ("timeline", "Mentions a timeline or milestones", TIMELINE_RE, "Ask for a clear delivery timeline or milestones."),
    ("deliverables", "Describes concrete deliverables",
     re.compile(r"\b(deliver|build|implement|develop|design|create|set ?up|integrate|test|deploy|launch|provide)\w*", re.I),
     "Ask exactly what will be delivered at the end."),
    ("experience", "Shows relevant experience",
     re.compile(r"\b(experience|years?|built|worked|portfolio|previous|similar|past|expert|certified|delivered)\b", re.I),
     "Ask for similar past work or a portfolio link."),
    ("communication", "Explains how they will communicate",
     re.compile(r"\b(update|updates|report|weekly|daily|communicat|available|call|meeting|feedback)\w*", re.I),
     "Agree on how often you will get progress updates."),
    ("testing", "Mentions testing / quality",
     re.compile(r"\b(test|testing|qa|quality|bug|review|revision|revisions|support|maintenance)\w*", re.I),
     "Ask about testing, revisions and post-delivery support."),
]


def analyze_proposal(project, message, bid=0, match=None):
    """Score a proposal against a project. Returns explainable strengths / concerns / follow-up questions."""
    message = str(message or "").strip()
    words = re.findall(r"\w+", message)
    required_skills = skill_list(project.get("skills"))
    p_terms = list(dict.fromkeys(tokenize(f"{project.get('title','')} {project.get('description','')}")))
    msg_tokens = set(tokenize(message))
    msg_low = message.lower()

    # --- requirement coverage (35)
    covered = [t for t in p_terms if t in msg_tokens or t in msg_low]
    missing_terms = [t for t in p_terms if t not in covered]
    term_cov = len(covered) / max(1, len(p_terms))
    sk_hit = [s for s in required_skills if s in msg_low or s in msg_tokens]
    sk_miss = [s for s in required_skills if s not in sk_hit]
    skill_cov = len(sk_hit) / len(required_skills) if required_skills else term_cov
    coverage = round(100 * (0.5 * skill_cov + 0.5 * min(1.0, term_cov * 1.8)))
    cov_pts = 35 * coverage / 100

    # --- detail checklist (30)
    strengths, concerns, questions = [], [], []
    passed = 0
    for key, text, rx, ask in CHECKS:
        if rx.search(message):
            passed += 1
            strengths.append(text)
        else:
            questions.append(ask)
    detail_pts = 30 * passed / len(CHECKS)
    n = len(words)
    if n < 20:
        concerns.append(f"Very short proposal ({n} words) — little detail to judge")
        detail_pts *= 0.5
    elif n >= 60:
        strengths.append("Detailed, well-explained proposal")

    # --- price fit (20)
    budget = project.get("budget") or 0
    price = {"status": "unknown", "text": "No price given — ask for a quote.", "ratio": None}
    price_pts = 8
    if bid and budget:
        ratio = bid / budget
        price["ratio"] = round(ratio, 2)
        if ratio < 0.5:
            price.update(status="very_low", text=f"Bid is {round((1-ratio)*100)}% below budget — verify the scope is understood.")
            price_pts = 9
            concerns.append("Price is far below the budget; check for misunderstood scope or quality risk")
        elif ratio < 0.85:
            price.update(status="below", text=f"Bid is {round((1-ratio)*100)}% below your budget — good value.")
            price_pts = 20
            strengths.append("Competitive price under budget")
        elif ratio <= 1.05:
            price.update(status="on_budget", text="Bid matches your budget.")
            price_pts = 18
        elif ratio <= 1.25:
            price.update(status="above", text=f"Bid is {round((ratio-1)*100)}% above budget.")
            price_pts = 9
            concerns.append("Price is above the stated budget")
        else:
            price.update(status="far_above", text=f"Bid is {round((ratio-1)*100)}% above budget.")
            price_pts = 3
            concerns.append("Price is well above the stated budget")
    elif bid:
        price.update(status="no_budget", text=f"Bid ₹{bid:,}; project has no fixed budget.")
        price_pts = 12

    # --- freelancer fit (15)
    fit_pts = 15 * ((match or {}).get("score", 50) / 100)

    score = round(min(99, cov_pts + detail_pts + price_pts + fit_pts))
    if sk_miss:
        concerns.append("Does not mention: " + ", ".join(sk_miss[:5]))
    if sk_hit:
        strengths.insert(0, "Addresses skills: " + ", ".join(sk_hit[:5]))
    verdict = ("Strong proposal" if score >= 75 else "Promising — clarify a few points" if score >= 55
               else "Needs clarification before accepting" if score >= 35 else "Weak proposal")
    return {
        "score": score, "verdict": verdict, "coverage": coverage,
        "covered": covered[:14], "missing": missing_terms[:14],
        "strengths": strengths, "concerns": concerns, "questions": questions[:4],
        "price": price, "words": n,
        "breakdown": {"coverage": round(cov_pts), "detail": round(detail_pts), "price": round(price_pts), "fit": round(fit_pts)},
    }


# ------------------------------------------------------------------ 3. budget estimation
WEEKLY_RATES = {"web": 18000, "mobile": 22000, "design": 14000, "data": 24000, "content": 9000}
COMPLEXITY_MULT = {"simple": 0.75, "medium": 1.0, "complex": 1.55}
FEATURE_WORDS = {
    "auth": 1, "login": 1, "payment": 2, "payments": 2, "checkout": 2, "admin": 1.5, "dashboard": 1, "api": 1,
    "integration": 1.5, "real-time": 2, "realtime": 2, "chat": 1.5, "video": 2, "notification": 1, "notifications": 1,
    "machine": 2, "learning": 1, "ai": 2, "recommendation": 2, "analytics": 1.5, "reporting": 1, "database": 1,
    "mobile": 1.5, "responsive": 0.5, "deploy": 1, "deployment": 1, "security": 1.5, "multi-user": 1.5,
    "marketplace": 2.5, "ecommerce": 2.5, "e-commerce": 2.5, "search": 1, "upload": 1, "scalable": 1.5, "migration": 1.5,
}
CATEGORY_MAP = {"web development": "web", "mobile app": "mobile", "ui/ux design": "design", "data & ai": "data",
                "content writing": "content", "marketing": "content", "other": "web"}
SPLIT = {"web": (0.15, 0.55, 0.2, 0.1), "mobile": (0.15, 0.55, 0.2, 0.1), "design": (0.6, 0.2, 0.1, 0.1),
         "data": (0.1, 0.55, 0.25, 0.1), "content": (0.2, 0.55, 0.15, 0.1)}


def detect_complexity(description="", skills="", title=""):
    text = f"{title} {description}".lower()
    tokens = re.findall(r"[a-z][a-z0-9/-]+", text)
    feat = sum(FEATURE_WORDS.get(t, 0) for t in set(tokens))
    n_skills = len(skill_list(skills))
    points = feat + n_skills * 0.8 + min(len(tokens) / 60, 3)
    level = "simple" if points < 8 else "medium" if points < 15 else "complex"
    drivers = []
    found = sorted({t for t in tokens if t in FEATURE_WORDS}, key=lambda t: -FEATURE_WORDS[t])[:5]
    if found:
        drivers.append("Features detected: " + ", ".join(found))
    if n_skills:
        drivers.append(f"{n_skills} required skill(s)")
    drivers.append(f"Description length ≈{len(tokens)} words")
    return level, round(points, 1), drivers


def suggest_weeks(level, points):
    return {"simple": 2, "medium": 5, "complex": 10}[level] + (1 if points > 18 else 0) * 2


def estimate_budget(category="web", complexity="auto", weeks=0, team_size=1, description="", skills="", title="",
                    history=None):
    category = CATEGORY_MAP.get(str(category).lower(), str(category).lower())
    if category not in WEEKLY_RATES:
        category = "web"
    drivers = []
    detected, points, d2 = detect_complexity(description, skills, title)
    if complexity in (None, "", "auto"):
        complexity = detected
        drivers += d2 + [f"Complexity auto-detected as {complexity}"]
    if not weeks:
        weeks = suggest_weeks(complexity, points)
        drivers.append(f"Suggested duration: {weeks} week(s)")
    weeks, team_size = int(weeks), max(1, int(team_size))
    base = WEEKLY_RATES[category] * weeks * team_size * COMPLEXITY_MULT.get(complexity, 1.0)
    confidence = "medium"
    history = [h for h in (history or []) if h and h > 0]
    if len(history) >= 3:
        history.sort()
        median = history[len(history) // 2]
        base = base * 0.75 + median * 0.25
        drivers.append(f"Blended with {len(history)} similar FreelanceHub projects (median ₹{median:,})")
        confidence = "high"
    elif description and len(description.split()) < 12:
        confidence = "low"
        drivers.append("Short description — add more detail for a tighter estimate")
    low, high = round(base * 0.85 / 500) * 500, round(base * 1.2 / 500) * 500
    mid = round(base / 500) * 500
    a, b, c, d = SPLIT[category]
    labels = (("Design & planning", a), ("Development", b), ("Testing & QA", c), ("Management & buffer", d))
    return {
        "low": int(low), "high": int(high), "mid": int(mid), "weeks": weeks, "team_size": team_size,
        "complexity": complexity, "category": category, "person_weeks": weeks * team_size, "confidence": confidence,
        "breakdown": [{"label": l, "amount": int(round(base * p / 500) * 500), "percent": int(p * 100)} for l, p in labels],
        "drivers": drivers,
        "explanation": f"{weeks} week(s) × {team_size} member(s) · {category} · {complexity} complexity. "
                       "Final pricing depends on scope, experience and revisions.",
        "method": "category rate × duration × team × complexity (+ market history)",
    }


# ------------------------------------------------------------------ 4. progress & risk prediction
def _d(ts):
    return datetime.fromtimestamp(ts).date()


def parse_date(s):
    try:
        return datetime.strptime(str(s)[:10], "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def project_insights(project, tasks, start_ts, last_message_ts=None, today=None):
    """
    Explainable progress + risk model.
    Risk score (0-100) is the sum of weighted warning signs; each one is returned with advice.
    """
    today = today or date.today()
    total = len(tasks)
    done = [t for t in tasks if t["status"] == "done"]
    doing = [t for t in tasks if t["status"] == "doing"]
    todo = [t for t in tasks if t["status"] == "todo"]
    progress = round(100 * (len(done) + 0.5 * len(doing)) / total) if total else 0

    start = _d(start_ts)
    deadline = parse_date(project.get("deadline"))
    elapsed_days = max(1, (today - start).days)
    velocity = len(done) / elapsed_days  # tasks per day
    remaining = total - len(done)

    predicted = None
    if remaining == 0 and total:
        predicted = today
    elif velocity > 0:
        predicted = today + timedelta(days=math.ceil(remaining / velocity))

    factors = []

    def add(points, title, detail, advice):
        factors.append({"points": points, "title": title, "detail": detail, "advice": advice})

    if total == 0:
        add(20, "No tasks planned", "Nothing is broken down into tasks yet, so progress can't be measured.",
            "Add the main tasks / milestones in the Tasks tab.")
    overdue = [t for t in tasks if t["status"] != "done" and parse_date(t.get("due_date")) and parse_date(t["due_date"]) < today]
    if overdue:
        add(min(30, 10 * len(overdue)), f"{len(overdue)} overdue task(s)",
            ", ".join(t["title"] for t in overdue[:3]), "Re-plan or re-assign the overdue tasks and agree on new dates.")

    schedule_gap = None
    elapsed_pct = None
    if deadline:
        span = max(1, (deadline - start).days)
        elapsed_pct = max(0, min(100, round(100 * (today - start).days / span)))
        schedule_gap = elapsed_pct - progress
        if deadline < today and progress < 100:
            add(35, "Deadline has passed", f"Deadline was {deadline.isoformat()} and progress is {progress}%.",
                "Agree on a new deadline or reduce the scope immediately.")
        elif total and schedule_gap > 40:
            add(30, "Far behind schedule", f"{elapsed_pct}% of time used but only {progress}% complete.",
                "Hold a call to unblock work; consider cutting scope.")
        elif total and schedule_gap > 20:
            add(20, "Behind schedule", f"{elapsed_pct}% of time used vs {progress}% progress.",
                "Prioritise the most important tasks this week.")
        elif total and schedule_gap > 10:
            add(10, "Slightly behind schedule", f"{elapsed_pct}% of time used vs {progress}% progress.",
                "Keep an eye on the pace over the next days.")
        if predicted and predicted > deadline and deadline >= today and remaining:
            add(25, "Forecast misses the deadline",
                f"At the current pace the project finishes around {predicted.isoformat()} ({(predicted - deadline).days} day(s) late).",
                "Increase capacity, simplify requirements or move the deadline.")
    else:
        add(5, "No deadline set", "Without a deadline schedule risk can't be measured accurately.",
            "Set a deadline on the project.")

    # stalled work
    stamps = [t.get("updated_at") or t.get("created_at") for t in tasks if t["status"] != "done"]
    stamps += [t["completed_at"] for t in done if t.get("completed_at")]
    if total and remaining:
        last_act = max([s for s in stamps if s] or [start_ts])
        idle = (today - _d(last_act)).days
        if idle >= 10:
            add(25, "Work appears stalled", f"No task activity for {idle} days.", "Check in with your collaborator right away.")
        elif idle >= 5:
            add(15, "Slow activity", f"No task activity for {idle} days.", "Ask for a short status update.")
        if not doing and todo:
            add(5, "Nothing in progress", "All remaining tasks are still in 'To do'.", "Move the task being worked on to 'In progress'.")

    # communication gap
    ref = last_message_ts or start_ts
    quiet = (today - _d(ref)).days
    if quiet >= 14:
        add(15, "No communication", f"No chat messages for {quiet} days.", "Send a message or start a video call.")
    elif quiet >= 7:
        add(10, "Quiet collaboration", f"No chat messages for {quiet} days.", "Share a quick progress update.")

    score = min(100, sum(f["points"] for f in factors))
    level = "low" if score < 25 else "medium" if score < 50 else "high"
    factors.sort(key=lambda f: -f["points"])

    # burn-up timeline for chart
    timeline = []
    day = start
    end = max(today, deadline or today)
    while day <= min(end, start + timedelta(days=120)):
        count = sum(1 for t in done if t.get("completed_at") and _d(t["completed_at"]) <= day)
        timeline.append({"date": day.isoformat(), "done": count if day <= today else None})
        day += timedelta(days=1)

    return {
        "progress": progress, "total": total, "done": len(done), "doing": len(doing), "todo": len(todo),
        "risk_score": score, "risk_level": level, "on_track_probability": max(3, 100 - score),
        "factors": factors, "velocity_per_week": round(velocity * 7, 1),
        "predicted_completion": predicted.isoformat() if predicted else None,
        "deadline": deadline.isoformat() if deadline else None,
        "elapsed_pct": elapsed_pct, "schedule_gap": schedule_gap,
        "days_left": (deadline - today).days if deadline else None,
        "timeline": timeline, "start": start.isoformat(), "today": today.isoformat(),
        "headline": {"low": "On track", "medium": "Needs attention", "high": "At risk"}[level],
    }
