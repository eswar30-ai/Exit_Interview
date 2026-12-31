# AI-Powered Multilingual Exit Interview Analytics Platform

Self-hosted, privacy-first HR platform that accepts exit interview audio files **via API only**, queues them strictly **one file at a time**, preprocesses audio with **FFmpeg/PyAV**, runs **local Indian-language speech-to-text** (**ARTPARK SraVaani / AI4Bharat IndicConformer / FasterWhisper**), attributes speakers using voice embeddings (`WavLM` / `pyannote.audio`), optionally translates to English (**AI4Bharat IndicTrans2**), generates structured AI summaries (**Qwen3 `qwen3:14b` / `qwen3:8b` via local Ollama**), and presents an executive attrition analytics dashboard + downloadable PDF reports—all designed for a single **16 GB VRAM GPU** with zero external/cloud AI APIs.

---

## Core Flow (Two-Step Token API & Serial Queue)

1. **Step 1 — Upload Audio (`POST /api/intake/audio`):** An external team sends an audio file (`X-API-Key`). The API validates the audio, persists the recording, generates a unique `token`, places the job into the **strict single-file sequential queue** (Celery `worker_concurrency=1` or in-process `serial_audio_queue`), and returns **`202 Accepted`** with `token` and `status_url`.
2. **Audio Preprocessing, STT & Speaker Diarization (Sequential, 1 File at a Time):** Normalizes audio to 16 kHz mono WAV, runs local Indian-language speech-to-text (including code-mixed support) + voice diarization, optionally translates to English, and releases GPU VRAM before loading Ollama.
3. **AI Summarization & Analytics Aggregation:** Calls local Ollama (`qwen3:14b`), validates all 15 HR summary dimensions via Pydantic, marks the job `Processed`, and updates dashboard attrition metrics.
4. **Step 2 — Poll Result (`GET /api/intake/result/{token}`):**
   - While queued or processing: returns **`202 Accepted`** with `waiting: true`, `queue_position`, and `Retry-After: 5`.
   - Once completed: returns **`200 OK`** with `waiting: false`, structured `summary`, `formatted_summary`, and `pdf_url` (no raw transcript leaked in the intake API response).
5. **Executive Dashboard & Governance:**
   - **HR Manager (`hr`):** Sees only the executive analytics dashboard (KPIs, root-cause exit drivers, 7-dimension workplace health matrix, What / Why / What To Improve brief, retention action plan, case summary modal, and PDF export).
   - **System Administrator (`admin`, strictly 1 active account):** Grants/revokes HR Manager access, views Audit Logs, and configures Settings. Every user can update their password via **Change Password**.

---

## Project Structure

```
exit-interview-platform/
├── backend/
│   ├── alembic/                  # PostgreSQL / SQLite migrations
│   ├── app/
│   │   ├── api/                  # auth, employees, dashboard, intake, interviews, recordings, transcripts, reports, admin
│   │   ├── core/                 # settings & security (Argon2id, JWT, rate limiter)
│   │   ├── database/             # SQLAlchemy 2.0 base, session, seed
│   │   ├── models/               # Normalized ORM models (12 tables)
│   │   ├── schemas/              # Pydantic v2 validation & AI JSON schemas
│   │   ├── services/
│   │   │   ├── recording/        # Audio processor (FFmpeg + PyAV/wave fallback), private storage & retention
│   │   │   ├── speech_to_text/   # STTService ABC + FasterWhisper, IndicConformer, SraVaani adapters
│   │   │   ├── diarization/      # pyannote.audio diarizer & timestamp formatting
│   │   │   ├── translation/      # IndicTrans2 Indic->English service
│   │   │   ├── summarization/    # Ollama Qwen3 structured JSON summarizer with retry
│   │   │   └── reports/          # Corporate ReportLab PDF generator
│   │   ├── workers/              # Celery app + serialized GPU pipeline & retention tasks
│   │   └── main.py
│   ├── tests/                    # Automated pytest suite
│   ├── requirements.txt
│   └── .env.example
├── frontend/                     # Modular vanilla ES6+ HR Dashboard, Audio Intake, Transcripts, Reports
├── deployment/                   # Dockerfiles, Nginx TLS, systemd units
├── scripts/                      # Ubuntu bootstrap, backup, restore
├── storage/                      # Private recordings, transcripts, PDF reports
└── docker-compose.yml
```

---

## Team Audio Intake API (Two-Step Token Flow)

- **Step 1 — Submit Audio File:** `POST /api/intake/audio` (or `POST /api/interviews/{interview_code}/audio`)
  - **Auth:** `X-API-Key: <TEAM_INTAKE_API_KEY>` (configured in `backend/.env`) or `Authorization: Bearer <HR_JWT>`
  - **Form Fields (`multipart/form-data`):**
    - `audio_file` *(required)*: `.wav`, `.mp3`, `.ogg`, `.opus`, `.m4a`, `.webm`, `.flac`, or `.aac`
    - `empid`: Employee ID (e.g. `"1001"`)
    - `name`: Employee full name
    - `bu`: Business unit (e.g. `"Corporate"`)
    - `department`: Department name/code (e.g. `"IT"`)
    - `designation`: Job title (e.g. `"Software Engineer"`)
    - `manager`: Reporting manager name
    - `ctc`: Compensation / CTC (e.g. `"600000"`)
    - `dateOfJoin`: Joining date (`YYYY-MM-DD`, e.g. `"2026-04-01"`)
    - `resignation_date`: Resignation date (`YYYY-MM-DD`, e.g. `"2026-11-30"`)
    - `lastworking_date`: Last working date (`YYYY-MM-DD`, e.g. `"2026-12-31"`)
    - `language` *(optional, default `auto`)*: `auto`, `te`, `hi`, `en`, `ta`, `kn`, `ml`, `mr`, `bn`, `gu`, `pa`, `or`, `as`, `ur`
    - `translate_to_english` *(optional, default `true`)*
    - `interview_code`, `employee_email`, `notes` *(optional)*
  - **Response (`202 Accepted`):** Returns unique `token`, `interview_code`, `employee`, `status: "Queued"`, `waiting: true`, `queue_position`, `status_url: "/api/intake/result/<token>"`
- **Step 2 — Retrieve Status or Final Summary:** `GET /api/intake/result/{token}` (or `GET /api/intake/audio/{token}`)
  - **`202 Accepted`:** While queued or currently processing (`waiting: true`, `queue_position`, `message`)
  - **`200 OK`:** When `Processed` (`waiting: false`, `employee`, structured `summary`, `formatted_summary`, `pdf_url`)
- **Download PDF Report:** `GET /api/intake/audio/{token_or_interview_code}/pdf`

Example `curl`:
```bash
# 1. Submit audio + employee details -> receives token immediately
curl -X POST "http://127.0.0.1:8000/api/intake/audio" \
  -H "X-API-Key: your-team-api-key" \
  -F "audio_file=@interview.wav" \
  -F "empid=1001" \
  -F "name=Employee Name" \
  -F "bu=Corporate" \
  -F "department=IT" \
  -F "designation=Software Engineer" \
  -F "manager=Manager Name" \
  -F "ctc=600000" \
  -F "dateOfJoin=2026-04-01" \
  -F "resignation_date=2026-11-30" \
  -F "lastworking_date=2026-12-31"

# 2. Poll using the returned token -> 202 Waiting while queued/running, 200 Summary when done
curl -H "X-API-Key: your-team-api-key" \
  "http://127.0.0.1:8000/api/intake/result/<token>"
```

### Deployment Reset / Cleanup

Run `scripts/clean_for_deployment.ps1` (Windows) or `scripts/clean_for_deployment.sh` (Linux) when ready to remove unused legacy frontend pages and local dev test recordings/SQLite data before production launch.

---

## Quick Start (Windows / Local MySQL Setup)

1. Ensure MySQL 8 is running (`MySQL80` service on Windows) and configure `backend/.env`:
   ```ini
   DATABASE_URL=mysql+pymysql://<mysql_user>:<mysql_password>@127.0.0.1:3306/exit_interviews?charset=utf8mb4
   TEAM_INTAKE_API_KEY=replace-with-a-strong-random-key
   OLLAMA_BASE_URL=http://127.0.0.1:11434
   OLLAMA_MODEL=qwen3:14b
   ```
   *(If the user's MySQL password contains special characters like `@`, `#`, `:`, URL-encode them in `DATABASE_URL`.)*
2. Create the database schema (auto-created if the MySQL user has `CREATE` privilege) and run migrations:
   ```powershell
   cd "D:\eit interview\backend"
   .\.venv\Scripts\Activate.ps1
   alembic upgrade head
   uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
   ```
3. Open `http://127.0.0.1:8000/` (HR UI) or `http://127.0.0.1:8000/api/docs` (Swagger API docs).
4. Run automated tests:
   ```powershell
   pytest -v
   ```

---

## Ubuntu Linux Production Deployment

1. **Bootstrap system packages, MySQL, Redis, FFmpeg, Ollama (`qwen3:14b`)**: run `scripts/setup_ubuntu.sh` and create the `exit_interviews` MySQL database/user (`CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci`).
2. **Install local GPU AI packages** into `backend/.venv` as needed:
   - `faster-whisper` (MIT, default)
   - `ai4bharat/indic-conformer-600m-multilingual` (MIT, 22 Indian languages)
   - `ARTPARK-IISc/SraVaani-1.0` (MIT, gated HF repo requiring `HF_TOKEN`)
   - `pyannote/speaker-diarization-3.1` (MIT, gated HF repo requiring `HF_TOKEN`)
   - `ai4bharat/indictrans2-indic-en-1B` + `IndicTransToolkit` (MIT)
3. **Configure Nginx HTTPS** using `deployment/nginx/exit-interview.conf` and `certbot --nginx`.
4. **Enable systemd services** (`exit-interview-api`, `exit-interview-worker` with `--concurrency=1`, `exit-interview-beat`) or run `docker compose up -d --build`.
5. **Backup & Restore:** Use `scripts/backup.sh` and `scripts/restore.sh`.



sudo restart in server: sudo systemctl restart exit-interview-beat.service, sudo systemctl restart exit-interview-worker.service, sudo systemctl restart exit-interview-api.service