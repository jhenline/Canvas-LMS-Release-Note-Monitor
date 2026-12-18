# Canvas Release Notes Checker

Checks Instructure's **Canvas LMS Releases** category every week. It pulls the monthly *Release Notes*, the bi-weekly *Deploy Notes*, Portfolio notes and change logs. It splits each post into individual features, summarizes them with OpenAI, and emails you a digest through SendGrid. A local dashboard lets you mark each feature **★ Interested** or **Dismissed** (won’t affect our users, or not worth sharing with the community), so the noise drops out of your default view and out of future emails.

Data comes from the Instructure Community's public API (`/api/v2/discussions?categoryID=178`). No Canvas token is needed.

## Setup

```bash
cd Release-Notes-Checker
python3 -m venv venv && venv/bin/pip install -r requirements.txt   # already done
cp .env.example .env    # then fill in the keys
```

`.env` settings:

| Key | Purpose |
|---|---|
| `OPENAI_API_KEY` | Used for summaries. If it's blank, the tool uses Instructure's own Summary text. |
| `OPENAI_MODEL` | Defaults to `gpt-5.4-mini`, which is cheap and good at structured summaries. Use `gpt-5.4`/`gpt-5.5` for richer digests or `gpt-5.4-nano` for the lowest cost. OpenAI retires models, so if the log says *deprecated* or *model not found*, choose a current one (`.env.example` shows a command that lists them). |
| `ORG_CONTEXT` | One sentence about your institution, used to calibrate the *impact* rating. |
| `SENDGRID_API_KEY`, `EMAIL_FROM`, `EMAIL_TO` | Email settings. `EMAIL_FROM` must be a verified SendGrid sender. `EMAIL_TO` can be a comma-separated list. |
| `DASHBOARD_URL` / `DASHBOARD_PORT` | The dashboard link in emails and the port it runs on (default 5050). |
| `DEFAULT_BACKFILL_DAYS` | How far back the first run looks (default 90). |
| `RECENT_WINDOW_DAYS` | How far back each weekly run looks for new or edited posts (default 60). |

## First run

```bash
venv/bin/python run_check.py --dry-run --backfill 90       # look at what gets parsed (no DB, no email)
venv/bin/python run_check.py --backfill 90 --no-email      # load the DB and run AI summaries
venv/bin/python app.py                                     # open http://localhost:5050 and triage
venv/bin/python run_check.py --preview /tmp/email.html     # see the email without sending it
venv/bin/python run_check.py --mark-sent                   # optional: skip emailing the backlog
```

After that, a plain `run_check.py` only emails features that haven't been emailed yet. If nothing is new, it sends nothing.

Other flags: `--resummarize` re-runs AI summaries for the fetched posts.

## Weekly schedule and always-on dashboard (launchd)

```bash
./launchd/install.sh                 # installs both jobs below
./launchd/install.sh --no-dashboard  # weekly check only
./launchd/install.sh --uninstall     # removes both
```

| Job | What it does |
|---|---|
| `com.canvas.release-notes-checker` | Runs `run_check.py` every Monday at 9:00 AM, or on wake if the Mac was asleep. It needs no running app. |
| `com.canvas.release-notes-dashboard` | Keeps `app.py` running in the background at http://localhost:5050, starts it at login, and restarts it if it crashes. This is what makes the email's **Open dashboard** link work. |

- **Run the check now:** `launchctl kickstart gui/$(id -u)/com.canvas.release-notes-checker`
- **Restart the dashboard:** `launchctl kickstart -k gui/$(id -u)/com.canvas.release-notes-dashboard`

Logs are written to `logs/run.log`, `logs/launchd.*.log` and `logs/dashboard.*.log`. If you also start `app.py` by hand, the background copy waits until port 5050 is free.

## Dashboard

`venv/bin/python app.py`, then open http://localhost:5050. It only listens on localhost.

- The default view is **New + ★**. Dismissed items drop out of this view but are still available under *Dismissed* and *All*.
- Each feature has three actions: ★ (interested), Dismiss, and Reset. You can also select several features and change them together, or use *Dismiss all shown in post*.
- Click a feature name to see Instructure's metadata (feature option, permissions, affected areas), the full text, and a notes field. Notes save automatically.
- **Always dismiss area** creates a rule. New features in that area arrive already dismissed. Manage rules under *Auto-dismissed areas*.
- Decisions carry forward. If a feature you hid or starred shows up again in a later post with the same area and name, it inherits your status.
- **Export ★ to CSV** downloads your shortlist with notes.
- Clicking a stat tile filters the list to that tile.

## Newsletter drafts

This section is for the newsletter you send to faculty and students. The tool only drafts it. You paste the result into your email campaign software, and nothing is sent from here.

1. On the dashboard, click **📰** on a feature to queue it. To queue several at once, select them and click **Add to newsletter**. Queueing is separate from ★ and Dismiss. The **📰 Queue** filter shows everything queued.
2. Open **📰 Newsletter**, the button at the top right of the dashboard (or `/newsletter`), and click **Generate draft**. OpenAI writes:
   - a subject and a preheader
   - a short intro and a bullet list of item titles
   - for each feature, a Title Case heading, 1–3 sentences, and a "Read more about…" link to that feature in Instructure's release notes
   - a closing line

   Notes you added to a feature on the dashboard are passed to the AI, so you can use them for local context.
3. Edit the draft on the page. Changes save automatically.
4. **Copy formatted** puts both rich text (headings, bullets, links) and plain text on the clipboard, so the paste keeps its formatting in Mailchimp, Outlook, Constant Contact and similar editors. **Copy plain text**, **Copy subject** and **Copy preheader** are also available.
5. After sending from your campaign tool, click **Mark as sent**. The issue is saved under **Past issues** (with copy buttons), its features show **📰 Sent <date>** on the dashboard, and the queue clears.

The tone settings are `NEWSLETTER_AUDIENCE` and `NEWSLETTER_FROM` (an optional sign-off) in `.env`. The newsletter uses the same `OPENAI_MODEL`. The code is in `newsletter.py` and `templates/newsletter_fragment.html`.

## How it works

| File | Role |
|---|---|
| `fetcher.py` | Pages through the category API, newest first. |
| `parser.py` | Turns post HTML into features. `h2` is the section, `h3` the area, `h4` the feature (audience suffix and `[Delayed…]`/`[Added…]` notices), and the metadata table supplies the details. Posts with no `h4` (change logs) produce one feature per `h2`. |
| `summarizer.py` | Makes one OpenAI Responses API call per post with a strict JSON schema. It returns a digest plus a summary, impact (high/medium/low) and tags for each feature. If the call fails, it falls back to Instructure's text. |
| `db.py` | SQLite at `data/release_notes.db`. Re-parsing an edited post never overwrites your status or notes. Features removed from a post are flagged rather than deleted. |
| `emailer.py` + `templates/email.html` | HTML digest grouped by post and area. ★ items come first, then items sorted by impact. Dismissed items collapse into a single line. |
| `app.py` + `templates/dashboard.html` + `static/` | Flask dashboard. |
| `newsletter.py` + `templates/newsletter*.html` + `static/newsletter.js` | Newsletter queue, AI draft, editor, copy, and past issues. |

Tests: `venv/bin/python -m pytest -q tests`
