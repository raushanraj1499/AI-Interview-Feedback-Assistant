# AI Interview Feedback Assistant

Interview Room is an English-language software interview practice app. Sign in with GitHub, pick a question, record or upload an answer, correct the transcript, and get coaching on relevance, technical coverage, and communication clarity. Each account has its own history, trends, concept gaps, and follow-ups.

React and Vite provide the interface. FastAPI serves the website and API, runs one persistent Postgres-backed worker, and calls Groq only from the server. Supabase provides Auth, Postgres, and private temporary audio storage.

## Set up the free services

1. Create a Supabase Free project. Enable the GitHub provider and allow signup. In GitHub, create an OAuth app with the Supabase callback URL from the provider screen, then enter its client ID and secret in Supabase. In Supabase Auth URL Configuration, add **http://127.0.0.1:5173/** as an allowed redirect. Use that address consistently to keep the PKCE session on the same origin. [Supabase GitHub OAuth setup](https://supabase.com/docs/guides/auth/social-login/auth-github)
2. Copy .env.example to .env in the repository root. Set the Supabase URL, its publishable or legacy anon key, and a server-only Supabase service role key. Set DATABASE_URL to the Supabase session-mode pooler URI (port 5432) with TLS and URL-encode any special characters in the password. Use a Postgres role that owns the application tables and can switch to authenticated for scoped reads. [Supabase database connections](https://supabase.com/docs/guides/database/connecting-to-postgres)
3. Create one Groq Free Plan project and set GROQ_API_KEY. Verify that the project can use whisper-large-v3-turbo and openai/gpt-oss-20b. Compare the documented app caps in .env.example with the organization’s actual limits and lower them when needed. Verify the Groq data retention settings before inviting users. [Groq rate limits](https://console.groq.com/docs/rate-limits) · [Groq data controls](https://console.groq.com/docs/your-data)
4. Apply the migration and seed the 12 questions using the commands below. Run the setup command again after schema or rubric changes. The migration runner records applied files, and rubric updates require a higher version. Existing attempts keep their question and rubric snapshots.

## Run locally

Install Python 3.13 and Node 24. Run these commands from the repository root in PowerShell.

~~~powershell
Copy-Item .env.example .env
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
$env:PYTHONPATH = 'backend'
.\.venv\Scripts\python.exe -m app.setup_db
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
~~~

Start the frontend in a second terminal.

~~~powershell
Set-Location frontend
npm ci
npm run dev
~~~

Open [the local app](http://127.0.0.1:5173/). Vite proxies API traffic to FastAPI. The localhost exception for secure contexts allows browser microphone access during development. Use the upload control to practice with microphone permissions denied. [Browser microphone requirements](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia)

Build the production bundle and run the automated backend checks from the repository root.

~~~powershell
npm --prefix frontend run build
$env:PYTHONPATH = 'backend'
.\.venv\Scripts\python.exe -m unittest discover -s backend/tests -v
~~~

## Deploy on Render

1. Push this repository to a GitHub repository connected to your Render workspace. Create a render.yaml Blueprint and choose the free web service. Review the workspace billing and allowance settings before applying the Blueprint. The service builds the React bundle and serves it with FastAPI at one HTTPS origin. [Render Free service limits](https://render.com/docs/free)
2. Set the five required service variables from .env.example in Render. Apply the migration and seed to the deployment Supabase project before starting the service. Confirm that /api/health returns 200.
3. Set the Supabase Auth Site URL to the Render HTTPS origin and add the same URL with a trailing slash to the redirect allowlist. Keep the GitHub app callback pointed at Supabase. Open the hosted page, sign in, and complete the launch checks below.
4. Keep the Render workspace and both provider projects on their free tiers. Render may take time to wake after idle periods. Postgres jobs and pending audio survive restarts. Audio cleanup and job recovery resume when the service wakes.

## Usage and data

- Each account can start three new recordings and request three new transcript evaluations per UTC day by default. Retrying a failed stage uses only the shared provider allowance. The worker also enforces rolling app-wide request, audio-second, and evaluation-token budgets.
- Recordings are capped at three minutes and 10 MB. Pending audio stays in a private bucket and is queued for removal after transcription, after deletion, or when its 24-hour retry window expires. The API saves transcript revisions and validated feedback in Postgres. Only the signed-in account can read its own history and references.
- Groq receives the audio for transcription and the confirmed transcript with the question rubric for scoring. The worker logs timings and status codes. Deletion removes the attempt, its transcripts and feedback, and queues removal of any pending audio. Surviving follow-up attempts keep their saved prompts.
- A provider pause preserves saved results. For a retryable failure with a known reset, the attempt shows when the stage can be retried. Support for model access and account-specific limits must be checked in the Groq project.

## Walkthrough and launch checks

1. Sign in, select **Database indexes**, and upload [the strong sample](samples/indexes-strong.wav). Replay it, get the transcript, correct any mistranscribed terms, and confirm it. Compare the review against [the answer set](samples/answers.json), checking that every evidence excerpt matches the confirmed text.
2. Open one follow-up from the feedback screen. Record a new answer using the microphone, stop, replay, and re-record it. Verify that feedback shows which prompt was scored and the original question for context. Deny microphone permission in a fresh session and verify that file upload still works.
3. On the hosted URL, use two independent GitHub accounts to upload the strong sample and [the partial sample](samples/indexes-partial.wav) to the same question at the same time. Sign out and back in as each account. Verify separate results, filtered history and dashboard totals, and that an authenticated request from the other account gets 404 for the attempt, edits, deletion, and follow-up submissions. Verify the bucket also denies reads with the public key or an ordinary user token.
4. Resend an identical upload with its original submission key and confirm the same attempt ID. Request the same evaluation revision twice and check for one result. Restart the service after a job is claimed and confirm processing resumes after the lease expires. Delete a parent attempt and confirm its saved follow-up retains the prompt.
5. Use a separate test deployment to exercise daily and shared caps, retry windows, Groq 429 handling, timeouts, malformed feedback, silent audio, and unsupported uploads. Confirm that earlier feedback remains readable and a retry continues only the affected stage. Test an expired pending recording and verify that the user can replace it.
6. Compare live scores, concept judgments, and follow-ups against [the five expected answer ratings](samples/answers.json), including [the incorrect Python example](samples/defaults-incorrect.wav). The audio files use system text-to-speech and cover controlled vocabulary. Add a few naturally spoken replies for the live transcription check. Use the worker’s queue and processing timings to measure upload-to-transcript and evaluation-to-feedback latency before selecting a release target.
