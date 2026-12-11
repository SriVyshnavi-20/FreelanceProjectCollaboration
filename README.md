# FreelanceHub

Freelance project collaboration platform — **one account can post projects *and* request projects.**

## Run it

```bash
cd backend
pip install -r requirements.txt
python app.py
```

Open **http://localhost:8000** (the backend also serves the website — don't open the HTML files directly).
Data is stored in `backend/freelancehub.db` (created automatically; delete it to reset everything).

## How it works

| Step | What happens |
|------|--------------|
| **Get Started** | Landing page shows 2 options — *Client* / *Freelancer* — each opens its own register form. |
| **After login** | Left **sidebar** navigation (Dashboard, Find Work, Post a Project, My Projects, My Requests, Chat, AI Tools, My Profile). |
| **Post a project** | Any user can post. Every other user instantly gets a 🔔 notification (bell → *New projects* tab). |
| **Send request** | Any user can request any project they did not post. The project owner gets a 🔔 notification. |
| **Accept / decline** | Owner sees requests under *My Projects*. Before accepting, only basic info (name, title, skills) is visible. |
| **After accept** | Both people can see each other's full profile + contact details, and **Chat is enabled**. The other person is notified. |
| **Chat** | WhatsApp-style: chat list on the left, conversation on the right, live delivery, unread badges, read ticks. |
| **Video call** | Only inside Chat — green 📹 button at the top of a conversation. The other person gets an incoming-call popup on any page, then both land on the video-call page. |

## AI & collaboration features

| # | Feature | Where to find it | How it works |
|---|---------|------------------|--------------|
| 1 | **AI freelancer ↔ project matching** | *Find Work* (match % on every project, "Why this match?"), *My Projects → 🤖 AI matches* (+ invite), *Dashboard → Recommended*, *AI Tools* | Score = 55% skills · 20% TF-IDF text similarity · 10% budget/rate fit · 10% track record · 5% availability. Every score lists its reasons. |
| 2 | **AI proposal & requirement analysis** | Freelancer: *Send request → ✨ Check my proposal*. Client: *My Projects → 🧠 AI analysis* on every request | Requirement coverage, quality checklist (timeline, deliverables, experience, communication, testing), price vs budget, strengths / concerns / suggested questions. |
| 3 | **AI budget estimation** | *Post a Project* (side panel → "Use as budget"), *AI Tools* | Detects complexity from description + skills, suggests duration, cost range, breakdown, blended with real project history. |
| 4 | **Video call + screen sharing** | *Chat → 📹*, then 🖥️ button in the call | WebRTC. Screen share swaps the video track live; the other side sees a "sharing" banner. Mic / camera status is shown to the peer. |
| 5 | **AI progress & risk prediction** | *Active Work → project → Overview* | Task-based progress, velocity, forecast finish date, burn-up chart and a 0–100 risk score (schedule gap, overdue/stalled tasks, deadline forecast, quiet collaboration) with advice. The team is alerted when risk becomes **High**. |
| 6 | **Secure file sharing + version control** | *Active Work → project → Files* | Team-only access, AES (Fernet) encryption at rest, SHA-256 integrity check, executable files blocked, automatic versions, history, restore, text diff, activity log. |

| 7 | **Resume & portfolio + AI resume analyzer** | Sidebar → *Resume & Portfolio* (Resume · Portfolio · Skill insights); public view at *portfolio.html?id=…* | PDF upload (encrypted at rest), in-browser preview + download, portfolio projects with screenshots + GitHub/live links, AI skill extraction, resume strength score + tips, resume-to-project match, and missing-skill recommendations ranked by real open-project demand. Resume skills and portfolio tags also improve every match score. |

The algorithms live in `backend/ai_engine.py` (matching, proposals, budget, risk) and `backend/resume_engine.py` (PDF text, skills, resume analysis, learn-next advice). No API key needed. Workspaces open only after a request is accepted.

## Testing with two accounts
Use two different browsers (or one normal + one Incognito window — each needs its own login):
1. Browser A: register `a@test.com`, **Post a Project**.
2. Browser B: register `b@test.com` → 🔔 shows the new project → **Find Work → Send request**.
3. Browser A: 🔔 shows the request → **My Projects → Accept**.
4. Both: **Chat** now lists the other person. Try messaging and the 📹 button (allow camera/mic).

> Video calls use WebRTC with public Google STUN servers. Camera/mic need `localhost` or HTTPS.
> Two devices on different networks may additionally need a TURN server.

## Project layout
```
backend/app.py        Flask API + SQLite + Socket.IO (notifications, chat, calls, workspace, files)
backend/ai_engine.py  Matching, proposal analysis, budget estimation, risk prediction
backend/resume_engine.py  PDF text extraction, skill extraction, resume analysis, skill-gap advice
backend/storage/      Encrypted uploaded files (created automatically — keep private)
frontend/             Static site served by the backend
  app.js / app.css    Shared sidebar shell, notification bell, API helper, incoming-call popup
  chat.html           WhatsApp-style chat
  call.html           Video call page
  vendor/             socket.io client (bundled, works offline)
```

> **After replacing the project files, stop the old server (Ctrl+C) and start it again with `python app.py`.** The browser page updates on refresh, but new server features (such as chat file sharing) only exist after a restart. An old server answers file uploads with "Could not send the file".
