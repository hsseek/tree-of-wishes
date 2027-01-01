# Tree of Wishes

An anonymous, public wish board with a retro aesthetic, live at <https://tree-of-wishes.fyi>. Leave a wish on the tree, watch it float among others as a glowing firefly, and see it move to the Columbarium when its time has passed.

This README is the reference for the project's structure, configuration and behavior. `tree-of-wishes-prompt.md` is the **original build spec**, kept for history; where the two disagree, trust the code and this file.

**Contents:** [Features](#features) · [Stack](#stack) · [Project structure](#project-structure) · [Getting started](#getting-started) · [Configuration](#configuration) · [Domain rules](#domain-rules) · [Routes](#routes) · [Data model](#data-model) · [Frontend](#frontend) · [Email](#email) · [Analytics](#analytics) · [Production](#production) · [Reel tooling](#reel-tooling) · [Threads promotion pilot](#threads-promotion-pilot) · [Gotchas](#gotchas)

---

## Features

- **Two boards**: Tree (active and fulfilled wishes, drawn as drifting fireflies on deep green) and Columbarium (expired wishes, a dark wall of niches)
- **Wish lifecycle**: active → fulfilled, or active → Columbarium by expiry or by choosing "Let go"
- **Visual cues**: new, expiring, fulfilled and top-10%-liked wishes look different; active colors change with the season
- **Two ways to own a wish**: anonymously with a password, or signed in with Google (no password needed)
- **Attachments**: signed-in owners can attach one file to a wish after creating it
- **Likes and views**: per-IP deduplication; likes are toggleable and appear as "flowers" in the Columbarium
- **Emails**: due-date reminder, first-like notice, abuse/suggestion reports
- **Sharing and SEO**: per-wish deep links with Open Graph previews, seasonal share images, `robots.txt`, `sitemap.xml`
- **Bilingual**: English and Korean
- **Keyboard shortcuts**, with on-screen equivalents for wish navigation on touch devices
- **Self-hosted analytics** with an admin-only dashboard
- **Instagram Reel tooling**: offline scripts, separate from the web app
- **Threads promotion pilot**: scheduled, approval-gated posts with per-post visit reports

---

## Stack

| Layer | Choice | Notes |
|---|---|---|
| Backend | Python, FastAPI, Uvicorn | Synchronous SQLAlchemy sessions |
| Database | SQLite by default | PostgreSQL is supported in code via `DATABASE_URL`; see [Gotchas](#gotchas) |
| Templates | Jinja2 | Server-rendered; no build step |
| Frontend | Vanilla JS and CSS | No framework, bundler or npm |
| Auth | Starlette signed-cookie sessions, Google OAuth over `httpx` | No OAuth library |
| Passwords | `bcrypt` directly | Not `passlib` |

The web app has no automated tests; only the [Threads promotion pilot](#threads-promotion-pilot) does. There is no linter configuration or CI.

---

## Project structure

```text
app/
  main.py               App entry point: table creation, migrations, middleware, routers
  config.py             All constants and environment variables
  database.py           Engine, session, hand-written migrations (run_migrations)
  models.py             SQLAlchemy models; effective_age_expr()
  routes/
    pages.py            HTML pages, share pages, robots/sitemap, admin dashboard, language detection
    api.py              JSON API under /api
    auth.py             Google OAuth and logout under /auth
  services/
    expiry.py           Lazy sweep: expired wishes → Columbarium
    capacity.py         Eviction when a board is full
    rate_limit.py       Per-IP rate limits, like/view deduplication
    email.py            send_email() SMTP helper
    analytics.py        Visits, time on page, referrer classification
templates/              base.html (layout, nav, modal, report form) + one file per page
static/
  js/                   app.js, grid.js, modal.js, i18n.js, analytics.js, settings.js
  css/main.css          All styles, including dark theme and seasons
  locales/{en,ko}.json  The translations the app uses
  og-*.png              Share images, one per season
  fonts/                Galmuri11, used by the reel renderer
scripts/
  send_reminders.py     Daily due-date emails (cron)
  backup.sh             Daily database and attachment backup (cron)
  ensure_venv.sh        Rebuilds .venv if a system Python upgrade broke it
  gen_og_image.py       Regenerates og-*.png with headless Chrome
  pixelize.py, video_anim.py, lofi.py   Reel tooling
  promotion/            Threads promotion CLI (python3 -m scripts.promotion)
  promotion_mail.py     Alert and weekly report emails for the promotion pilot
tests/                  Offline tests for the promotion pilot
deploy/tree-of-wishes.service           systemd unit template
deploy/threads-promotion*               systemd user units for the promotion pilot
.claude/skills/         wish-pixelize and wish-reel agent skills
seed.py                 Sample data for local development
requirements.txt        Web app dependencies
requirements-tools.txt  Extra dependencies for the reel tooling
locales/                Outdated copy of the translations; not used
```

Git-ignored runtime data: `.env`, `wishes.db`, `uploads/` (attachments), `backups/`, `instagram_videos/`, and `cache/` (left over; no current code uses it).

---

## Getting started

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env               # optional for basic local use
python seed.py                     # optional sample wishes

uvicorn app.main:app --reload      # http://localhost:8000
```

Run commands from the repository root, because `static/` and `templates/` are resolved relative to the working directory. The database and `uploads/` are created on first run. Add `--host 0.0.0.0` to reach the server from your local network.

For local use, set `BASE_URL=http://localhost:8000` in `.env`. The example file contains a placeholder domain, which would end up in OAuth redirects, emails and share previews.

### Seed data

`python seed.py` adds 8 Tree wishes and 7 Columbarium wishes, and does nothing if any wishes exist. General samples use the password `test1234`; the three historical quotes have no password. Some due dates are fixed dates in 2026, so those Tree samples move to the Columbarium on the first page visit once they have passed.

> **Warning:** `python seed.py --reset` deletes **every** wish in the configured database first. Never run it against production.

---

## Configuration

### Environment variables

Read by `app/config.py`, which loads `.env` automatically. Restart the server after changing them.

| Variable | Default | Purpose |
|---|---|---|
| `SESSION_SECRET` | insecure development value | Signs session cookies; **must be set in production** |
| `BASE_URL` | `http://localhost:8000` | Public URL for OAuth redirects, email links, share tags and sitemap |
| `DATABASE_URL` | `sqlite:///<repo>/wishes.db` | SQLAlchemy database URL |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | empty | Google sign-in; the button is hidden without a client ID. Register `{BASE_URL}/auth/google/callback` |
| `ADMIN_EMAIL` | empty | The account with this email is the admin; empty means no admin |
| `REPORT_EMAIL` | empty | Receives reports and eviction notices |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS` | empty, `587`, empty, empty | Outgoing mail over STARTTLS; no mail is sent without a host |
| `LIKE_RATE_LIMIT_PER_HOUR` | `50` | Likes per IP across all wishes |
| `VIEW_RATE_LIMIT_PER_HOUR` | `200` | Counted views per IP across all wishes |
| `REEL_API_TOKEN` | empty | Secret for `/api/reel/wishes`; the endpoint returns 404 when empty |
| `NAVER_SITE_VERIFICATION`, `GOOGLE_SITE_VERIFICATION` | empty | Search-console verification tags |

`.env.example` covers only the session, base URL, Google and SMTP/report variables. `TOW_BASE_URL` is read only by `scripts/video_anim.py` and selects the site it fetches wishes from.

### Constants in `app/config.py`

| Setting | Value | Notes |
|---|---|---|
| `TREE_CAPACITY`, `COLUMBARIUM_CAPACITY` | 10,000 each | Independent limits |
| `CREATION_LIMIT_PER_HOUR` | 5 | Wishes created per IP |
| `VIEW_DEDUP_WINDOW_SECONDS` | 86,400 | One counted view per IP per wish per 24 hours |
| `MAX_FILE_SIZE_BYTES` | 5 MB | Per attachment |
| `ALLOWED_MIME_TYPES` | JPEG, PNG, GIF, WEBP, PDF, TXT | Type is guessed from the filename first |
| `LIKE_DEDUP_PERMANENT` | `True` | Informational; no code reads it |

---

## Domain rules

### Lifecycle

| State | `status` | `board` |
|---|---|---|
| Active | `active` | `tree` |
| Fulfilled | `fulfilled` | `tree` |
| Passed | `dead` | `columbarium` |

1. A new wish needs text and a due date after today. Without a signed-in user it also needs a password.
2. **Expiry is lazy.** Loading `/tree` or `/columbarium` moves active wishes with `due_date < today` to the Columbarium. A wish stays on the Tree throughout its due date. No background job does this.
3. **Let go** (`/fail`) moves an active wish to the Columbarium early.
4. **Fulfilled wishes never expire.** Fulfilling a Columbarium wish brings it back to the Tree.
5. Unfulfilling makes a wish active again; if its due date has passed, the next sweep moves it.

### Capacity

- **Tree full:** one wish is permanently deleted, not moved. Anonymous wishes go first, oldest by *effective age* (`fulfilled_at` if fulfilled, otherwise `created_at`). A registered user's wish is evicted only if there are no anonymous ones, and `REPORT_EMAIL` is notified.
- **Columbarium full:** the wish with the fewest likes is permanently deleted; ties go to the oldest `created_at`.

### Permissions

`_check_auth()` in `app/routes/api.py` allows an edit, fulfill, unfulfill, let-go or delete if the requester is the signed-in owner, the admin, or supplies the wish's password. Passwords are bcrypt-hashed and cannot be recovered. This applies on both boards.

Attachments are rejected at creation. Afterwards only the **registered owner** or the admin can upload one, whatever the wish's status. Attachments are publicly downloadable.

### Likes and views

- One like per IP per wish; liking again removes it.
- The client IP is the first `X-Forwarded-For` value if present, so the app should only be reachable through a trusted proxy.

---

## Routes

### Pages

| Route | Description |
|---|---|
| `/` | Redirects to `/tree` |
| `/tree`, `/columbarium` | The boards; `?open={id}` opens a wish |
| `/wish/{id}` | Share page with preview tags, then redirects to the board; `?lang=en\|ko` sets the preview language |
| `/my-wishes` | Google sign-in, or the signed-in user's wishes |
| `/about` | Introduction, visual guide, shortcuts |
| `/settings` | Language selector; works, but is not linked from the navigation |
| `/admin/analytics` | Admin only (404 for others); `?days=1..365`, default 30 |
| `/robots.txt`, `/sitemap.xml` | Search-engine files |
| `/auth/google`, `/auth/google/callback`, `/auth/logout` | Sign-in and sign-out |

### API

Bodies are form data, not JSON. FastAPI's generated docs are at `/docs`.

| Method and path | Purpose |
|---|---|
| `GET /api/wishes?board=&page=` | List a board, 50 per page |
| `POST /api/wishes` | Create: `text`, `due_date`, optional `name`, `password`, `email`, `lang` |
| `GET /api/wishes/{id}` | Get one wish |
| `PATCH /api/wishes/{id}` | Edit text; add, replace or remove the attachment |
| `DELETE /api/wishes/{id}` | Delete |
| `POST /api/wishes/{id}/verify` | Check a password |
| `POST /api/wishes/{id}/fulfill`, `/unfulfill`, `/fail` | Change state |
| `POST /api/wishes/{id}/view`, `/like` | Count a view; toggle a like |
| `GET /api/wishes/{id}/liked` | Whether this IP has liked the wish |
| `GET /api/attachment/{id}` | Download an attachment |
| `GET /api/search?q=` | Substring search of text and name on both boards, up to 100 results |
| `POST /api/report` | Send a report; 503 if email is not configured |
| `PATCH /api/me/language` | Save the signed-in user's language |
| `POST /api/track/visit`, `/api/track/dwell` | Analytics beacons |
| `GET /api/reel/wishes` | Wish lookup for reels; needs the `X-Reel-Token` header |
| `GET /api/health` | Database health check |

`DELETE`, `fulfill`, `unfulfill` and `fail` take `password` in the **query string**, because the proxy can strip or mangle their bodies. `verify` and `PATCH` take it as form data.

---

## Data model

Defined in `app/models.py`.

| Table | Contents |
|---|---|
| `wishes` | Wish content, state, counters, attachment metadata, optional `owner_id`, reminder fields, `lang` |
| `users` | Google account details and preferred language |
| `like_records`, `view_records` | Per-IP deduplication and rate limiting |
| `creation_rate_records` | Per-IP creation limiting |
| `daily_visits` | One row per visitor per day, with traffic source |
| `daily_dwell` | One row per day: total time on page and sample count |

`reminder_email` is private and is never returned by the API.

**Schema changes:** there is no Alembic. `create_all()` creates missing tables at startup but does not alter existing ones. When adding a column or index to an existing table, update the model **and** `run_migrations()` in `app/database.py`.

---

## Frontend

- `grid.js`: `WishGrid` delegates to `FireflyCanvas` (Tree) or `ColumbariumWall`. Also contains the hover preview and keyword extraction.
- The Columbarium automatically appends more wishes as you scroll near the bottom, until all wishes have loaded. Wishes are ordered by latest due date, with higher wish IDs first when dates tie.
- `modal.js`: `WishModal` handles viewing, liking, sharing, unlocking and editing.
- `app.js`: page startup, wish creation, search, language toggle, shortcuts.
- `i18n.js`: translations for elements marked `data-i18n*` and `i18n.t()` calls.

**Firefly states**, calculated in the browser:

| State | Rule |
|---|---|
| New | Created in the last 24 hours and among the newest 25% of loaded wishes; overrides expiring and popular |
| Expiring | Active with 7 days or fewer left; flickers faster on the last day |
| Popular | In the top 10% by likes, with at least one like |
| Fulfilled | White glyph |

**Seasons** follow the UTC month: spring from March, summer from June, autumn from September, winter from December. They affect Tree colors and the share image.

**Language** is chosen from the account preference, then the `tow_lang` cookie, then the browser's `Accept-Language`. The server puts the translations in the page to avoid a flash. Edit `static/locales/en.json` and `ko.json` together. Some interface text, including parts of the hover preview and some toasts, is still hard-coded in English.

**Shortcuts:** `j` older, `k` younger, `r` random, `/` search, `?` help, `Esc` close, `Ctrl/Cmd+Enter` submit a new wish or save an edit.

Static files are versioned with the server's start time (`sv`), so restart after changing JS or CSS in production.

---

## Email

| Email | Recipient | Trigger |
|---|---|---|
| Due-date reminder | Registered owner, or the optional address given with an anonymous wish | `scripts/send_reminders.py`, on or after the due date, once per wish; fulfilled wishes are skipped |
| First like | Same | Likes go from 0 to 1 |
| Eviction notice | `REPORT_EMAIL` | A registered user's wish is evicted |
| Report or suggestion | `REPORT_EMAIL` | The Report form |

Registered users get mail in their account language. Anonymous reminders use the language the wish was created in, or Korean if unknown; anonymous first-like notices are always Korean.

---

## Analytics

- A page visit sets an anonymous `tow_vid` cookie. The visit is counted only when `analytics.js` then calls `/api/track/visit`, which filters out crawlers that do not run JavaScript.
- Each visitor counts once per UTC day. Signed-in users are identified by user ID.
- The source is `?src=` if present, otherwise the referrer. The first visit of the day decides it; no source is shown as "direct".
- Campaign links must point at a board, e.g. `/tree?src=name`. The redirects from `/` and `/wish/{id}` drop `src`, and UTM tags are not read.
- Time-on-page samples are capped at 30 minutes.

---

## Production

Checked on the home server (`xps9560`) on 2026-12-27:

| Component | Setup |
|---|---|
| App | systemd service `tree-of-wishes`: Uvicorn on `127.0.0.1:8001`, Python 3.14 |
| Public access | Cloudflare Tunnel (`cloudflared`), `tree-of-wishes.fyi` → port 8001 |
| Database | SQLite, `wishes.db` in this checkout |
| Reminders | User crontab, daily at 00:15 KST → `backups/reminders.log` |
| Backups | User crontab, daily at 03:30 KST → `backups/`, newest 30 kept |

**This checkout is the live deployment.** Its database and uploads are production data, and local scripts use them by default.

```bash
sudo systemctl restart tree-of-wishes      # apply code or .env changes
systemctl status tree-of-wishes
journalctl -u tree-of-wishes -f
curl http://127.0.0.1:8001/api/health
```

The installed unit matches `deploy/tree-of-wishes.service`. Before each start it runs `scripts/ensure_venv.sh`, which rebuilds `.venv` if `uvicorn` cannot be imported, for example after a system Python upgrade. Startup may take up to 600 seconds to allow for this. After editing the unit in the repository, reinstall it:

```bash
sudo cp deploy/tree-of-wishes.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl restart tree-of-wishes
```

`backup.sh` saves the database (`wishes_*.db`, or `wishes_*.sql.gz` for PostgreSQL) and the attachments in `uploads/` (`uploads_*.tar.gz`), keeping the newest 30 of each. Backups stay on the same disk; there is no off-site copy.

---

## Reel tooling

Offline scripts that turn wishes into vertical Instagram Reels:

1. `scripts/pixelize.py` turns an image or video into pixel art.
2. `scripts/video_anim.py` renders wishes over it as a silent video, fetching them from the live site.
3. `ffmpeg` adds a music track supplied by the user. `scripts/lofi.py` can generate one, but is not the default.

They need `ffmpeg`, `pip install -r requirements-tools.txt`, and `REEL_API_TOKEN` exported in the shell with the server's value. Output goes to `instagram_videos/`. On the server, `ffmpeg` is installed but the Python tool dependencies are not in `.venv`.

The full workflows are in `.claude/skills/wish-pixelize/SKILL.md` and `.claude/skills/wish-reel/SKILL.md`.

---

## Threads promotion pilot

A command-line tool that publishes Korean promotional posts to the project's own Threads profile, `@fyi.tree_of_wishes`, and reports the visits they bring. The pilot is four weeks, two posts a week, with no ads.

> **Status on 2026-12-31:** installed on `xps9560` with live posting on; the first post is due 2027-01-03. The token, account check and emails have been verified. **Nothing has been published yet**, so publishing and link previews are still unverified.
>
> The original start on 2026-12-31 was missed because Meta locked the developer account ("unusual activity") until it was confirmed by hand. This can happen again.

### How it works

- **Posts:** eight fixed texts in `scripts/promotion/plan.py`: invitations, seasonal notes and sample wishes labeled as fictional. Real wishes are never used.
- **Timing:** each post has one window, 20:00–21:00 Asia/Seoul, on the start date and three days later, every week. A missed window is skipped, never caught up.
- **Links:** each post links to `/tree?src=th<start date>p<slot>`. Use `/tree` for any campaign link: `/` and `/wish/{id}` drop `src` before the visit is recorded.
- **Approval:** each week's exact text must be approved with its digest. Optionally, weeks 2–4 may run without approval, but only with both `--allow-unapproved` and `THREADS_ALLOW_UNAPPROVED=1`, and after both week 1 posts are confirmed published. This is off by default, and the supplied service does not enable it.
- **Going live:** publishing needs both `--live` and `THREADS_LIVE=1`. Without `--live`, `run` never contacts Threads. Inside an open, approved window it shows the post it would publish.
- **Duplicate protection:** progress is saved before each request. If Threads' answer to a publish request is unclear, the tool never resends it, and all later posts wait until you resolve it. This depends on the [rules below](#rules-that-prevent-duplicate-posts).

### Commands

Run from the repository root. `C` is the campaign directory used by the supplied services.

```bash
mkdir -p ~/.local/share/threads-promotion
C=~/.local/share/threads-promotion/campaign
P="env -u XDG_STATE_HOME python3 -B -m scripts.promotion --state $C"    # bash

python3 -m scripts.promotion preview --start 2027-01-11    # read all eight posts; saves nothing
$P init --start 2027-01-11 --account-id <numeric Threads ID>
$P show                                    # texts, states, windows, digests
$P approve --week 1 --digest <digest from show>
$P run                                     # dry run
$P check --live                            # confirm access; reads the profile only
$P pause                                   # blocks any request not yet sent
$P resume
$P report --analytics wishes.db            # reads the database read-only
```

### Settings

Kept in `~/.config/threads-promotion/env` (mode `600`), separate from the site's `.env`:

| Variable | Purpose |
|---|---|
| `THREADS_LIVE` | `1` allows live requests; remove it to disable them |
| `THREADS_ACCESS_TOKEN` | Long-lived Threads user token with `threads_basic` and `threads_content_publish` |
| `THREADS_EXPIRES_AT` | The token's expiry with a UTC offset, e.g. `2027-03-01T00:00:00+09:00` |
| `THREADS_ALLOW_UNAPPROVED` | See Approval above |

Long-lived tokens last 60 days, and the last post is 24 days after the start date, so a token created shortly before the start covers the pilot. There is no automatic refresh. Replace the token and its expiry together. According to Meta's documentation, an unpublished app like this one can post only for its accepted Threads Testers.

To look up the numeric account ID without showing the token:

```bash
( set -a; . ~/.config/threads-promotion/env
  printf 'Authorization: Bearer %s' "$THREADS_ACCESS_TOKEN" |
  curl -s -H @- 'https://graph.threads.com/v1.0/me?fields=id,username' )
```

### Installing the schedule

Create the campaign and the settings file first. The unit files in `deploy/` are systemd **user** units for `sun` on `xps9560`, and expect the code in the production checkout. User lingering is enabled there, so they do not depend on a login session.

```bash
mkdir -p ~/.config/systemd/user
cp deploy/threads-promotion*.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now threads-promotion.timer threads-promotion-daily.timer threads-promotion-check.timer
```

| Unit | What it does |
|---|---|
| `threads-promotion.timer` | Runs at 20:02, 20:20 and 20:40 KST daily. A healthy campaign does nothing outside a posting window |
| `threads-promotion-daily.timer` | Checks at 09:10 KST daily. Emails any post not confirmed when its window closed, and a summary after each pilot week |
| `threads-promotion-check.timer` | Confirms at 10:00 and 18:00 KST daily that Threads still accepts the token. Never posts |
| `threads-promotion-alert@.service` | Emails the reason when any of the above fails, once per reason per day |

All emails go to `REPORT_EMAIL` and need `SMTP_HOST` in the site's `.env`. What to expect:

- While the campaign is paused or `THREADS_LIVE` is not `1`, every run is marked as failed in systemd but sends **no** alert. A post missed for that reason is still emailed the next morning.
- An unresolved publish keeps failing and is emailed once a day until you resolve it (not while paused or off).
- **If email itself or the site's `.venv` breaks, nothing can tell you.** A weekly summary that does not arrive is the sign to check `journalctl --user -u 'threads-promotion*'`.

To stop everything: `systemctl --user disable --now threads-promotion.timer threads-promotion-daily.timer threads-promotion-check.timer`. Do this when the pilot ends.

### Recovering from a failure

The alert email and `journalctl --user -u threads-promotion.service` give a reason:

| Reason | What to do |
|---|---|
| Any reason with `state=publish_unknown`, or `reconciliation_required` | **Check the profile first**, then see below |
| Any reason with `state=creation_unknown`, or `creation_incomplete`, `container_failed` | Nothing was published. This slot is lost; later slots are unaffected |
| `paused`, `live_disabled` | You switched it off; see `resume` and `THREADS_LIVE` |
| `unapproved`, `first_batch_unapproved`, `first_batch_incomplete` | Approve the week if you want it posted |
| `container_pending`, `status_unknown` | Threads had not finished preparing the post. A later run in the same window continues; after 21:00 the slot is missed |
| `slot_closed` | The window ended first; the slot is missed |
| `access_missing`, `access_invalid`, `access_expired`, `access_rejected` | Replace the token and expiry together |
| `access_blocked` | Meta locked the developer account or app. Open <https://developers.facebook.com/apps/> yourself, complete any account confirmation, then run `check --live`. On 2026-12-31 the same token worked again afterwards |
| `account_mismatch` | The token belongs to a different profile than the one given to `init` |
| `provider_limit`, `provider_error`, `request_failed`, `invalid_response` with no `state` | Threads or the network failed. Nothing was published; a later run in the same window retries |
| `busy` | Another command is running; try again |
| `local_io_error`, `invalid_state`, `plan_mismatch`, `stale_approval` | The campaign is missing or damaged, or the code changed after `init`. Do not recreate it; restore the matching code or investigate |
| `analytics_error` | The daily check could not read `wishes.db`; publishing is unaffected |
| `internal_error` | A bug; pause the campaign and read the journal |
| No reason logged | The settings file is probably missing; read the journal |
| `claim_missing`, `claim_mismatch`, `claim_invalid`, `init_incomplete` | The campaign was moved or copied, `XDG_STATE_HOME` or the user differs, or `init` failed. Go back to the original directory, user and environment; see the rules below |

For an unclear publish, first ask Threads for the post's status. This never publishes:

```bash
( set -a; . ~/.config/threads-promotion/env
  env -u XDG_STATE_HOME python3 -B -m scripts.promotion \
    --state ~/.local/share/threads-promotion/campaign reconcile --slot N --live )
```

If it answers `publish_unresolved`, retire the slot so later posts can continue. This is permanent, sends nothing, and the report marks the post as unconfirmed (`$P` is defined under Commands):

```bash
$P abandon --slot N --confirm <the slot's tag from show>
```

### Rules that prevent duplicate posts

- **Never restore the campaign directory from an older copy.** The tool would not know about posts published since.
- **Do not set `XDG_STATE_HOME` or use another user.** One campaign per account is enforced by a record in `~/.local/state/tree-of-wishes-threads/`; another location would allow a second campaign.
- **Do not move the directory or edit the post texts after `init`.** The tool then refuses to run.
- **Use only the campaign directory above.** Commands run on a copy do not affect the real campaign.
- If the very first `init` fails partway, it refuses to try again. Delete both the unfinished campaign directory and the account's folder in `~/.local/state/tree-of-wishes-threads/`. **Never delete that folder once a campaign has run:** it is what prevents a second one.
- **Restarting with new dates** is safe only if `show` lists every slot as `draft` with publication `not_attempted`, and the profile shows no pilot posts. Then stop the timers, move the campaign directory and the account's folder out of the way together, run `init` again and approve week 1 again.

### Reading the report

- **Visitor-days** count one visitor once per UTC day, credited to that day's first source.
- Only confirmed posts count toward the target of 20 visitor-days. Visits on other pilot links are shown but not counted. It is a rough guide, not a statistical test.
- The fixed baseline is 2026-11-30 to 2026-12-27 (UTC): 47 visitor-days from all sources, and no wishes still stored from that period.
- New wishes are a site-wide total. They **cannot** be linked to a post, and deleted wishes are not counted.

### Tests

```bash
python3 -B -m unittest discover -s tests -p 'test_promotion*.py'
```

The tests use synthetic data and need no network, credentials or installed packages.

---

## Gotchas

- **Time zones:** timestamps are naive UTC, but due dates and expiry use the server's local date (KST in production).
- **Tree loading:** the browser loads up to 1,000 wishes, oldest effective age first. Beyond that, the newest appear only after "Load more".
- **Reminders without SMTP:** if `SMTP_HOST` is unset, `send_reminders.py` sends nothing and leaves wishes unmarked, so overdue reminders go out once SMTP is configured.
- **PostgreSQL** is supported in code but is not used in production and has not been tested against a real server.
- **Unused dependencies:** `aiofiles` and `python-dateutil` are listed in `requirements.txt` but not imported by the app.
