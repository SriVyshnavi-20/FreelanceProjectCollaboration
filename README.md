# FreelanceHub

**A freelance project collaboration platform where one account can both post projects and take them on.**
Clients and freelancers find each other, agree on work, then collaborate in one place: real-time chat, video calls with screen sharing, a task board, encrypted file sharing with version history, and smart tools that score matches, proposals, budgets and project risk.

---

## Table of contents
1. [Highlights](#highlights)
2. [Tech stack](#tech-stack)
3. [Quick start](#quick-start)
4. [How the platform works](#how-the-platform-works)
5. [Smart (AI) features](#smart-ai-features)
6. [Collaboration features](#collaboration-features)
7. [Security](#security)
9. [Configuration](#configuration)
10. [Project structure](#project-structure)


---

## Highlights

- **One account, two roles:** post projects and send requests from the same profile.
- **Smart matching:** every project shows a match percentage with the reasons behind it.
- **Proposal and budget analysis:** requirement coverage, quality checklist, price fit and cost estimates.
- **Live collaboration:** WhatsApp-style chat, WebRTC video calls and screen sharing.
- **Active work workspace:** task board, progress forecast, 0-100 risk score and activity log.
- **Secure files:** team-only access, encryption at rest, integrity checks and versioning.
- **Resume and portfolio:** PDF resume analysis, skill-gap advice and a public portfolio page.
- **No API keys needed:** everything runs locally.

## Tech stack

| Layer | Technology |
|---|---|
| Backend | Python, Flask, Flask-SocketIO |
| Database | SQLite (created automatically) |
| Real time | Socket.IO (notifications, chat, call signalling) |
| Video | WebRTC with public Google STUN servers |
| Frontend | HTML, CSS and vanilla JavaScript, served by the backend |
| File security | `cryptography` (Fernet encryption), SHA-256 |
| PDF reading | `pypdf` |

## Quick start

**Requirements:** Python 3.9 or newer.

```bash
cd backend
pip install -r requirements.txt
python app.py
```

Open **http://localhost:8000**. The backend also serves the website, so do not open the HTML files directly.

- Data is stored in `backend/freelancehub.db` and created on first run. Delete it to reset everything.


## How the platform works

| Step | What happens |
|---|---|
| **Get started** | The landing page offers *Client* and *Freelancer* sign-up, each with its own form. |
| **After login** | A sidebar gives access to Dashboard, Active Work, Chat, Find Work, Post a Project, My Projects, My Requests, AI Tools, Resume & Portfolio and My Profile. |
| **Post a project** | Any user can post. Every other user is notified through the bell icon. |
| **Send a request** | Any user can request a project they did not post. The owner is notified. |
| **Accept or decline** | The owner reviews requests under *My Projects*. Before accepting, only basic information (name, title, skills) is visible. |
| **After accepting** | Both people see each other's full profile and contact details, Chat is enabled, and a shared workspace opens. |
| **Chat** | Chat list on the left, conversation on the right, live delivery, unread badges and read ticks. |
| **Video call** | Start it from a chat with the green camera button. The other person gets an incoming-call popup on any page. |

## Smart (AI) features

These are **explainable, rule-based algorithms**. They are not a trained model or an external LLM, and every score shows why it was given. The code is in `backend/ai_engine.py` and `backend/resume_engine.py`.

| Feature | Where to find it | How it works |
|---|---|---|
| **Freelancer and project matching** | Find Work, My Projects, Dashboard, AI Tools | Score = 55% skills, 20% TF-IDF text similarity, 10% budget/rate fit, 10% track record, 5% availability. Reasons are listed for every score. |
| **Proposal and requirement analysis** | Send request, then *Check my proposal* (freelancer). *AI analysis* on each request (client) | Requirement coverage, a quality checklist (timeline, deliverables, experience, communication, testing), price versus budget, strengths, concerns and suggested questions. |
| **Budget estimation** | Post a Project, AI Tools | Detects complexity from the description and skills, then suggests duration, a cost range and a breakdown, blended with real project history. |
| **Progress and risk prediction** | Active Work, then a project's Overview | Task-based progress, velocity, forecast finish date, burn-up chart and a 0-100 risk score based on schedule gap, overdue or stalled tasks, deadline forecast and quiet collaboration. The team is alerted when risk turns **High**. |
| **Resume analyzer** | Resume & Portfolio | Extracts skills from a PDF resume, gives a strength score and tips, matches the resume to open projects, and recommends missing skills ranked by real project demand. Resume skills also improve match scores. |

## Collaboration features

| Feature | Details |
|---|---|
| **Video calls and screen sharing** | WebRTC. Screen sharing swaps the video track live, the other side sees a "sharing" banner, and mic/camera status is shown to the peer. |
| **Task board** | To do, In progress and Done columns with assignee, priority and due date. |
| **File sharing and version control** | Team-only access, automatic versions, history, restore, text diff and an activity log. |
| **Resume and portfolio** | PDF resume upload with preview and download. Portfolio projects with screenshots and GitHub/live links. A public view at `portfolio.html?id=...`. |
| **Notifications** | Bell icon with tabs for new projects, requests and updates. |

## Security

- **Encryption at rest:** uploaded files and resumes are encrypted with Fernet (AES-128-CBC with HMAC).
- **Integrity:** a SHA-256 check runs on every download.
- **Safe uploads:** executable file types are blocked and uploads are limited to 25 MB.
- **Access control:** workspaces and files are available only to the project team, and only after a request is accepted.
- **Network defaults:** the server listens on `127.0.0.1` only, and Socket.IO accepts same-origin connections only.
- **Passwords:** at least 8 characters.
- **Key handling:** the encryption key is generated into `backend/storage/.key`. Keep it private, because without it uploaded files cannot be decrypted. `storage/` and `*.db` are git-ignored.


## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `PORT` | `8000` | Server port |
| `HOST` | `127.0.0.1` | Set to `0.0.0.0` to reach the app from other devices on your network |
| `FREELANCEHUB_DB` | `backend/freelancehub.db` | SQLite database file |
| `FREELANCEHUB_STORAGE` | `backend/storage` | Folder for encrypted uploads |
| `FREELANCEHUB_KEY` | auto-generated in `storage/.key` | File-encryption key |
| `FREELANCEHUB_CORS` | same-origin only | Comma-separated list of extra allowed Socket.IO origins |

Example: `HOST=0.0.0.0 PORT=5000 python app.py`

## Project structure

```
freelance-project-collaboration-platform/
├── backend/
│   ├── app.py              Flask API, SQLite, Socket.IO (auth, chat, calls, workspace, files)
│   ├── ai_engine.py        Matching, proposal analysis, budget estimation, risk prediction
│   ├── resume_engine.py    PDF text, skill extraction, resume analysis, skill-gap advice
│   ├── requirements.txt
│   └── storage/            Encrypted uploads (created automatically, keep private)
├── frontend/
│   ├── app.js / app.css    Shared shell: sidebar, notification bell, API helper, call popup
│   ├── index.html          Landing page
│   ├── login.html / register.html
│   ├── dashboard.html      Overview and recommendations
│   ├── browse.html         Find Work, with match scores
│   ├── post-project.html   Post a project, with budget estimator
│   ├── my-projects.html    Manage requests, AI matches and analysis
│   ├── my-requests.html    Requests you have sent
│   ├── active-work.html    List of accepted projects
│   ├── workspace.html      Tasks, files, progress and risk for one project
│   ├── chat.html / call.html   Messaging and video calls
│   ├── ai-tools.html       Matching, proposal and budget tools
│   ├── resume.html / portfolio.html   Resume, portfolio and public view
│   ├── profile.html / notifications.html
│   └── vendor/             Bundled Socket.IO client (works offline)
└── docs/
    └── git-workflow.md     Branching and pull request process

