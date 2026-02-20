# Email Voice Assistant

A voice-driven personal assistant for your email inbox, powered by **Pipecat** (voice pipeline), **Nylas** (email access), **OpenAI** (LLM + TTS), **Deepgram** (STT), and **Daily.co** (WebRTC transport).

---

## Architecture

```
Browser (React) ──WebRTC──▶ Daily.co Room ◀──WebRTC── Pipecat Bot (Python)
                                                              │
                                             ┌────────────────┼────────────────┐
                                             │                │                │
                                          Deepgram        OpenAI           Nylas API
                                           (STT)        (LLM + TTS)     (Email Inbox)
```

**Flow:**
1. User clicks "Start Session" in the browser.
2. Frontend calls the FastAPI backend to create a Daily.co room.
3. Backend launches a Pipecat bot that joins the same room.
4. User speaks → Deepgram transcribes → GPT-4o reasons + calls email tools → OpenAI TTS speaks back.
5. For long-running operations (e.g. large attachment processing), the bot immediately acknowledges and notifies the user when complete.

---

## Prerequisites

| Service | Purpose | Sign-up |
|---|---|---|
| [Nylas](https://dashboard.nylas.com) | Email inbox access | Free tier available |
| [OpenAI](https://platform.openai.com) | LLM (GPT-4o) + TTS | Pay-per-use |
| [Deepgram](https://console.deepgram.com) | Speech-to-Text | Free $200 credit |
| [Daily.co](https://dashboard.daily.co) | WebRTC rooms | Free tier: 10k mins/month |

---

## Setup

### 1. Clone and configure environment

```bash
cp .env.example .env
```

Edit `.env` and fill in all your API keys (see table above).

### 2. Connect your email via Nylas

1. Log into [Nylas Dashboard](https://dashboard.nylas.com) → Create an application.
2. Copy your **API Key** and **Client Secret** into `.env`.
3. Start the backend (step 4 below), then visit:
   ```
   http://localhost:8000/api/nylas/auth
   ```
4. Complete the OAuth flow to connect your Gmail/Outlook/IMAP account.
5. The `NYLAS_GRANT_ID` will be printed to the backend console — copy it into your `.env`.

> **Shortcut:** If you already have a Nylas grant ID, just set `NYLAS_GRANT_ID` in `.env` directly and skip the OAuth flow.

### 3. Backend setup (Python ≥ 3.11)

```bash
cd backend
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

### 4. Run the backend

```bash
cd backend
uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```

### 5. Frontend setup (Node ≥ 18)

```bash
cd frontend
npm install
```

### 6. Run the frontend

```bash
cd frontend
npm run dev
```

Open **http://localhost:5173** in your browser.

---

## Usage

1. Open the web app.
2. Click **"Start Voice Session"** — your browser will request microphone access.
3. Wait for the assistant to connect, then speak first.
4. Speak naturally. Examples:
   - *"What emails did I receive today?"*
   - *"Read me the latest email from John."*
   - *"Do I have any emails with attachments?"*
   - *"What does the PDF attachment in the email from Acme Corp say?"*
   - *"Search for emails about the project proposal."*
5. Click **"End Session"** to disconnect.

---

## Environment Variables Reference

| Variable | Required | Description |
|---|---|---|
| `NYLAS_API_KEY` | Yes | Nylas application API key |
| `NYLAS_CLIENT_SECRET` | Yes | Nylas application client secret (for OAuth) |
| `NYLAS_GRANT_ID` | Yes* | Connected email account ID (*auto-set after OAuth) |
| `NYLAS_API_URI` | No | Nylas API base URL (default: US region) |
| `OPENAI_API_KEY` | Yes | OpenAI API key (GPT-4o + TTS) |
| `DEEPGRAM_API_KEY` | Yes | Deepgram API key (STT) |
| `DAILY_API_KEY` | Yes | Daily.co API key (WebRTC rooms) |
| `PORT` | No | Backend port (default: 8000) |
| `FRONTEND_URL` | No | Frontend URL for CORS (default: http://localhost:5173) |
| `NYLAS_REDIRECT_URI` | No | OAuth callback URL |

---

## Project Structure

```
email-voice-assistant/
├── .env.example          # Environment variable template
├── README.md
├── backend/
│   ├── requirements.txt
│   ├── main.py              # FastAPI server (session management, OAuth)
│   ├── bot.py               # Pipecat voice bot (pipeline + email tools)
│   ├── nylas_service.py     # Nylas API wrapper (list/read/search emails)
│   ├── email_tools.py       # Attachment content extraction (PDF, images, docs)
│   ├── test_nylas.py        # Smoke tests for Nylas email service
│   └── test_attachment.py   # Smoke tests for attachment download + extraction
└── frontend/
    ├── package.json
    ├── vite.config.js
    ├── index.html
    └── src/
        ├── main.jsx
        ├── App.jsx
        ├── components/
        │   ├── VoiceInterface.jsx   # Microphone button, status indicator
        │   └── Transcript.jsx       # Live conversation transcript
        └── styles/
            └── index.css
```
