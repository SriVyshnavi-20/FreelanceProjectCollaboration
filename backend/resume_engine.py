"""
Resume engine (Part 6)
======================
  * pdf_to_text()          – text extraction from an uploaded PDF
  * extract_skills()       – finds skills from a vocabulary of ~150 technologies / tools / soft skills
  * analyze_resume()       – sections, contact links, experience, quality score and improvement tips
  * skill_recommendations()– what to learn next: ranked by market demand + what you already know
Pure Python, explainable, no external AI service.
"""
import io
import re
from urllib.parse import quote_plus

import ai_engine as ai

# canonical skill -> (category, [aliases])
VOCAB = {
    # languages
    "python": ("Languages", ["python", "python3"]), "javascript": ("Languages", ["javascript", "js", "es6", "ecmascript"]),
    "typescript": ("Languages", ["typescript"]), "java": ("Languages", ["java"]), "c++": ("Languages", ["c++", "cpp"]),
    "c#": ("Languages", ["c#", "csharp"]), "c": ("Languages", []), "go": ("Languages", ["golang"]), "rust": ("Languages", ["rust"]),
    "php": ("Languages", ["php"]), "ruby": ("Languages", ["ruby"]), "swift": ("Languages", ["swift"]),
    "kotlin": ("Languages", ["kotlin"]), "dart": ("Languages", ["dart"]), "r": ("Languages", []), "sql": ("Languages", ["sql", "t-sql", "pl/sql"]),
    "bash": ("Languages", ["bash", "shell scripting", "shell script"]),
    # frontend
    "html": ("Frontend", ["html", "html5"]), "css": ("Frontend", ["css", "css3"]), "react": ("Frontend", ["react", "reactjs", "react.js"]),
    "vue": ("Frontend", ["vue", "vuejs", "vue.js"]), "angular": ("Frontend", ["angular", "angularjs"]), "next.js": ("Frontend", ["next.js", "nextjs"]),
    "tailwind": ("Frontend", ["tailwind", "tailwindcss"]), "bootstrap": ("Frontend", ["bootstrap"]), "sass": ("Frontend", ["sass", "scss"]),
    "redux": ("Frontend", ["redux"]), "jquery": ("Frontend", ["jquery"]), "responsive design": ("Frontend", ["responsive design", "responsive"]),
    # backend
    "flask": ("Backend", ["flask"]), "django": ("Backend", ["django"]), "fastapi": ("Backend", ["fastapi"]), "nodejs": ("Backend", ["node.js", "nodejs", "node"]),
    "express": ("Backend", ["express", "express.js", "expressjs"]), "spring boot": ("Backend", ["spring boot", "spring"]), "laravel": ("Backend", ["laravel"]),
    ".net": ("Backend", [".net", "dotnet", "asp.net"]), "rest api": ("Backend", ["rest api", "restful", "rest apis", "restful api", "api development", "apis"]),
    "graphql": ("Backend", ["graphql"]), "websockets": ("Backend", ["websocket", "websockets", "socket.io"]), "microservices": ("Backend", ["microservices"]),
    # data
    "mongodb": ("Databases", ["mongodb", "mongo"]), "postgresql": ("Databases", ["postgresql", "postgres"]), "mysql": ("Databases", ["mysql"]),
    "sqlite": ("Databases", ["sqlite"]), "redis": ("Databases", ["redis"]), "firebase": ("Databases", ["firebase", "firestore"]), "elasticsearch": ("Databases", ["elasticsearch"]),
    "pandas": ("Data & AI", ["pandas"]), "numpy": ("Data & AI", ["numpy"]), "machine learning": ("Data & AI", ["machine learning", "ml"]),
    "deep learning": ("Data & AI", ["deep learning"]), "tensorflow": ("Data & AI", ["tensorflow"]), "pytorch": ("Data & AI", ["pytorch"]),
    "scikit-learn": ("Data & AI", ["scikit-learn", "sklearn"]), "nlp": ("Data & AI", ["nlp", "natural language processing"]),
    "computer vision": ("Data & AI", ["computer vision", "opencv"]), "data analysis": ("Data & AI", ["data analysis", "data analytics"]),
    "data visualization": ("Data & AI", ["data visualization", "data visualisation", "matplotlib", "seaborn"]), "power bi": ("Data & AI", ["power bi", "powerbi"]),
    "tableau": ("Data & AI", ["tableau"]), "excel": ("Data & AI", ["excel"]), "generative ai": ("Data & AI", ["generative ai", "genai", "llm", "llms", "prompt engineering"]),
    # devops / cloud
    "git": ("DevOps & Cloud", ["git", "github", "gitlab"]), "docker": ("DevOps & Cloud", ["docker"]), "kubernetes": ("DevOps & Cloud", ["kubernetes", "k8s"]),
    "aws": ("DevOps & Cloud", ["aws", "amazon web services", "ec2", "s3"]), "azure": ("DevOps & Cloud", ["azure"]), "gcp": ("DevOps & Cloud", ["gcp", "google cloud"]),
    "ci/cd": ("DevOps & Cloud", ["ci/cd", "cicd", "github actions", "jenkins"]), "linux": ("DevOps & Cloud", ["linux", "ubuntu"]), "nginx": ("DevOps & Cloud", ["nginx"]),
    "testing": ("Quality", ["unit testing", "pytest", "jest", "selenium", "test automation", "tdd", "testing"]),
    # mobile
    "react native": ("Mobile", ["react native"]), "flutter": ("Mobile", ["flutter"]), "android": ("Mobile", ["android"]), "ios": ("Mobile", ["ios"]),
    # design
    "figma": ("Design", ["figma"]), "ui/ux": ("Design", ["ui/ux", "ux design", "ui design", "user experience", "wireframing", "prototyping"]),
    "photoshop": ("Design", ["photoshop"]), "illustrator": ("Design", ["illustrator"]), "canva": ("Design", ["canva"]),
    # content / marketing
    "seo": ("Marketing & Content", ["seo"]), "content writing": ("Marketing & Content", ["content writing", "copywriting", "blogging"]),
    "social media": ("Marketing & Content", ["social media", "social media marketing"]), "wordpress": ("Marketing & Content", ["wordpress"]),
    "video editing": ("Marketing & Content", ["video editing", "premiere pro", "after effects"]),
    # soft
    "agile": ("Professional", ["agile", "scrum", "kanban"]), "communication": ("Professional", ["communication skills", "communication"]),
    "problem solving": ("Professional", ["problem solving", "problem-solving"]), "project management": ("Professional", ["project management", "jira"]),
    "teamwork": ("Professional", ["teamwork", "collaboration"]),
}
# one-letter languages are too ambiguous: only match when written like "C programming" / "R language"
AMBIGUOUS = {"c": r"(?<![\w+#.])c(?:\s+programming|\s+language)(?![\w+#])", "r": r"(?<![\w+#.])r(?:\s+programming|\s+language|\s+studio)(?![\w+#])",
             "go": r"(?<![\w+#.])golang(?![\w+#])|(?<![\w+#.])go(?:\s+(?:programming|language|lang))(?![\w+#])", "swift": r"(?<![\w+#.])swift(?:ui)?(?![\w+#])"}

# skill -> skills it builds on (used for "learn next" advice)
BUILDS_ON = {
    "flask": ["python"], "django": ["python"], "fastapi": ["python"], "pandas": ["python"], "numpy": ["python"], "pytorch": ["python"],
    "tensorflow": ["python"], "scikit-learn": ["python"], "machine learning": ["python"], "deep learning": ["machine learning"],
    "react": ["javascript", "html", "css"], "vue": ["javascript"], "angular": ["typescript"], "next.js": ["react"], "react native": ["react"],
    "redux": ["react"], "typescript": ["javascript"], "nodejs": ["javascript"], "express": ["nodejs"], "tailwind": ["css"], "bootstrap": ["css"],
    "sass": ["css"], "graphql": ["rest api"], "rest api": ["python", "javascript"], "kubernetes": ["docker"], "docker": ["linux"],
    "ci/cd": ["git"], "postgresql": ["sql"], "mysql": ["sql"], "mongodb": ["javascript"], "websockets": ["javascript"], "flutter": ["dart"],
    "nlp": ["machine learning"], "computer vision": ["machine learning"], "generative ai": ["machine learning"], "spring boot": ["java"],
    "laravel": ["php"], "testing": ["git"], "data visualization": ["python", "data analysis"], "power bi": ["excel"], "tableau": ["excel"],
}

_PATTERNS = {}


def _pattern(skill, aliases):
    if skill in AMBIGUOUS:
        return re.compile(AMBIGUOUS[skill], re.I)
    names = sorted({skill, *aliases}, key=len, reverse=True)
    return re.compile(r"(?<![\w+#./-])(?:" + "|".join(re.escape(n) for n in names) + r")(?![\w+#]|\.\w)", re.I)


for _s, (_cat, _al) in VOCAB.items():
    _PATTERNS[_s] = _pattern(_s, _al)


def category_of(skill):
    return VOCAB.get(skill, ("Other", []))[0]


# ------------------------------------------------------------------ PDF
def pdf_to_text(data, max_pages=12):
    """Extract text from PDF bytes. Returns (text, pages). Raises ValueError for non-PDF / unreadable files."""
    if not data.startswith(b"%PDF"):
        raise ValueError("This file is not a valid PDF.")
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception:  # noqa: BLE001
                raise ValueError("The PDF is password protected.")
        pages = len(reader.pages)
        text = "\n".join((pg.extract_text() or "") for pg in reader.pages[:max_pages])
    except ValueError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ValueError("Could not read this PDF.") from exc
    return text, pages


# ------------------------------------------------------------------ extraction
def extract_skills(text):
    """Return [{skill, category, mentions}] sorted by mentions (most-mentioned first)."""
    text = str(text or "")
    found = []
    for skill, pat in _PATTERNS.items():
        n = len(pat.findall(text))
        if n:
            found.append({"skill": skill, "category": category_of(skill), "mentions": n})
    found.sort(key=lambda x: (-x["mentions"], x["skill"]))
    return found


SECTION_RX = {
    "summary": r"\b(summary|objective|profile|about me|professional summary)\b",
    "experience": r"\b(experience|work history|employment|internship|internships)\b",
    "education": r"\b(education|academic|bachelor|master|b\.?tech|b\.?e\.?|m\.?tech|b\.?sc|m\.?sc|degree|university|college)\b",
    "skills": r"\b(skills|technical skills|technologies|tech stack|tools)\b",
    "projects": r"\b(projects|project work|personal projects|portfolio)\b",
    "certifications": r"\b(certifications?|certificates?|courses|achievements|awards)\b",
}


def estimate_years(text):
    low = text.lower()
    explicit = [int(m.group(1)) for m in re.finditer(r"(\d{1,2})\s*\+?\s*(?:years?|yrs?)(?:\s+of)?(?:\s+\w+){0,3}\s+(?:experience|exp)", low)]
    explicit += [int(m.group(1)) for m in re.finditer(r"experience\s*(?:of|:)?\s*(\d{1,2})\s*\+?\s*(?:years?|yrs?)", low)]
    if explicit:
        return min(max(explicit), 40), "stated in resume"
    yrs = [int(y) for y in re.findall(r"\b(20[0-3]\d|19[89]\d)\b", text)]
    spans = re.findall(r"\b((?:19|20)\d{2})\s*[-–—to]+\s*((?:19|20)\d{2}|present|current|now)\b", low)
    if spans:
        import datetime
        total = 0
        for a, b in spans:
            end = datetime.date.today().year if b in ("present", "current", "now") else int(b)
            total += max(0, min(end, 2100) - int(a))
        if total:
            return min(total, 40), "estimated from date ranges"
    return None, ""


def analyze_resume(text, portfolio_tags=None, pages=1):
    """Explainable resume analysis."""
    text = str(text or "")
    low = text.lower()
    skills = extract_skills(text)
    names = {s["skill"] for s in skills}
    for t in ai.skill_list(portfolio_tags or ""):
        if t not in names:
            skills.append({"skill": t, "category": category_of(t), "mentions": 0, "from_portfolio": True})
    words = len(re.findall(r"\w+", text))
    sections = {k: bool(re.search(rx, low)) for k, rx in SECTION_RX.items()}
    email = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", text)
    phone = re.search(r"\+?\d[\d\s().-]{8,}\d", text)
    contact = {"email": bool(email), "phone": bool(phone), "github": "github.com" in low, "linkedin": "linkedin.com" in low,
               "portfolio_link": bool(re.search(r"https?://(?!(?:www\.)?(?:github|linkedin)\.com)\S+", low))}
    metrics = len(re.findall(r"\b\d+\s*%|\b\d+\s*\+?\s*(?:users|clients|projects|customers|downloads|requests|members|apps|sites|ms|x)\b|[$₹€]\s?\d", low))
    verbs = len(re.findall(r"\b(built|developed|designed|implemented|created|led|launched|optimi[sz]ed|improved|automated|deployed|delivered|managed|integrated|migrated|reduced|increased)\b", low))
    years, years_note = estimate_years(text)

    # score (0-100)
    score, tips = 0, []
    sec_pts = sum(sections[k] for k in ("summary", "experience", "education", "skills", "projects")) * 8      # 40
    score += sec_pts
    for k, label in (("summary", "a short professional summary"), ("experience", "a work / internship experience section"),
                     ("education", "an education section"), ("skills", "a dedicated skills section"),
                     ("projects", "a projects section with outcomes")):
        if not sections[k]:
            tips.append(f"Add {label}.")
    score += min(20, len(names) * 2)                         # skills richness
    if len(names) < 5:
        tips.append("List more concrete tools and technologies (aim for 8+ relevant skills).")
    score += min(15, metrics * 5)                            # measurable results
    if metrics == 0:
        tips.append("Quantify achievements — e.g. “reduced load time by 40%” or “served 2,000 users”.")
    score += min(10, verbs * 2)                              # action verbs
    if verbs < 3:
        tips.append("Start bullet points with action verbs (built, led, improved, deployed…).")
    score += (3 if contact["email"] else 0) + (4 if contact["github"] else 0) + (3 if contact["linkedin"] else 0)
    if not contact["email"]:
        tips.append("Add a professional email address.")
    if not contact["github"]:
        tips.append("Add your GitHub link so clients can see your code.")
    if not contact["linkedin"]:
        tips.append("Add your LinkedIn profile link.")
    if words < 150:
        score = int(score * 0.8)
        tips.append(f"Resume is very short ({words} words) — add detail about what you built and achieved.")
    elif words > 1100 or pages > 2:
        tips.append("Keep the resume to 1–2 pages — trim older or less relevant content.")
    if not words:
        score = 0
        tips = ["No text could be read from this PDF (it may be scanned images). Upload a text-based PDF for AI analysis."]
    score = max(0, min(100, int(score)))
    return {
        "score": score, "label": ai.label_for(score), "word_count": words, "pages": pages, "skills": skills,
        "skill_names": [s["skill"] for s in skills], "years": years, "years_note": years_note,
        "sections": sections, "contact": contact, "metrics": metrics, "action_verbs": verbs, "tips": tips[:7],
    }


# ------------------------------------------------------------------ recommendations
def search_url(skill):
    return "https://www.google.com/search?q=" + quote_plus(f"learn {skill} tutorial for beginners")


def skill_recommendations(missing, have, demand=None, limit=8):
    """
    missing: skills the person lacks;  have: skills they have;  demand: {skill: number of open projects requiring it}
    Ranked by market demand, then by how close the skill is to what they already know.
    """
    demand, have_set, out = demand or {}, set(have), []
    for sk in dict.fromkeys(missing):
        base = [b for b in BUILDS_ON.get(sk, []) if b in have_set]
        d = demand.get(sk, 0)
        reasons = []
        if d:
            reasons.append(f"required by {d} open project{'s' if d != 1 else ''}")
        if base:
            reasons.append("builds on your " + " & ".join(base))
        elif BUILDS_ON.get(sk):
            reasons.append("first learn " + " & ".join(BUILDS_ON[sk]))
        unlocks = [k for k, v in BUILDS_ON.items() if sk in v and k not in have_set][:3]
        if unlocks:
            reasons.append("unlocks " + ", ".join(unlocks))
        effort = "Quick win" if base else ("Foundational" if not BUILDS_ON.get(sk) else "Needs prerequisites")
        priority = d * 3 + (3 if base else 0) + (1 if not BUILDS_ON.get(sk) else 0)
        out.append({"skill": sk, "category": category_of(sk), "demand": d, "reason": "; ".join(reasons) or "commonly requested skill",
                    "effort": effort, "builds_on": base, "priority": priority, "search_url": search_url(sk)})
    out.sort(key=lambda r: (-r["priority"], r["skill"]))
    return out[:limit]


def resume_match(project, person, resume_skills, resume_text, resume_years, corpus=None, demand=None):
    """
    Resume-to-project matching: uses profile + resume skills and resume wording.
    Adds experience fit and learn-next recommendations for each missing skill.
    """
    have = list(dict.fromkeys(ai.skill_list(person.get("skills")) + list(resume_skills)))
    p = {"headline": person.get("headline", ""), "skills": ", ".join(have), "bio": (resume_text or "")[:3000] + " " + person.get("bio", ""),
         "rate": person.get("rate", 0)}
    required = ai.skill_list(project.get("skills"))
    if not required:   # project lists no skills -> derive them from its text
        derived = [s["skill"] for s in extract_skills(f"{project.get('title', '')} {project.get('description', '')}")]
        project = {**project, "skills": ", ".join(derived)}
    m = ai.match_score(project, p, corpus or [], 0, 0)
    # experience fit
    exp_need = {"beginner": 0, "intermediate": 2, "expert": 5}.get(str(project.get("experience", "any")).lower())
    exp_fit = None
    if exp_need is not None and project.get("experience") not in ("any", None, ""):
        if resume_years is None:
            exp_fit = {"ok": None, "text": f"Project asks for {project['experience']} level; years of experience not detected in the resume."}
        else:
            exp_fit = {"ok": resume_years >= exp_need,
                       "text": f"Project asks for {project['experience']} (≈{exp_need}+ yrs); your resume suggests ≈{resume_years} yrs."}
    m["recommendations"] = skill_recommendations(m["missing"], have, demand)
    m["experience_fit"] = exp_fit
    m["have_skills"] = have
    m["required_skills"] = ai.skill_list(project.get("skills"))
    return m


PRETTY = {"nodejs": "Node.js", "next.js": "Next.js", "mongodb": "MongoDB", "postgresql": "PostgreSQL", "javascript": "JavaScript",
          "typescript": "TypeScript", "fastapi": "FastAPI", "graphql": "GraphQL", "mysql": "MySQL", "sqlite": "SQLite", "ci/cd": "CI/CD",
          "ui/ux": "UI/UX", "rest api": "REST API", "scikit-learn": "scikit-learn", "pytorch": "PyTorch", "tensorflow": "TensorFlow",
          "power bi": "Power BI", "react native": "React Native", "spring boot": "Spring Boot", "websockets": "WebSockets", "jquery": "jQuery",
          "wordpress": "WordPress", "elasticsearch": "Elasticsearch", "generative ai": "Generative AI", "c++": "C++", "c#": "C#", ".net": ".NET"}
UPPER = {"html", "css", "sql", "aws", "gcp", "php", "nlp", "seo", "ios", "tdd", "llm"}


def pretty_skill(skill):
    s = str(skill).strip().lower()
    return PRETTY.get(s) or (s.upper() if s in UPPER else s.title())
