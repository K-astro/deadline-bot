# Deadline bot

Checks observatory pages every Monday and publishes proposal deadlines as a
calendar you can subscribe to. Plain Python: no AI service, no Google password.
Current list: [DEADLINES.md](DEADLINES.md).

## Setup

1. On GitHub, create an empty **public** repository called `deadline-bot`
   (no README or licence). Free accounts need a public repository for GitHub Pages.
2. Push the code. Commits show your email address publicly, so use GitHub's private
   one (GitHub → Settings → Emails):

       cd ~/deadline-bot
       git init -b main
       git config user.email "YOUR_NOREPLY_ADDRESS@users.noreply.github.com"
       git add .
       git commit -m "Add deadline bot"
       git remote add origin git@github.com:YOUR_USERNAME/deadline-bot.git
       git push -u origin main

3. Repository → **Settings → Pages**: "Deploy from a branch", branch `main`, folder `/docs`.
4. **Actions → Check deadlines → Run workflow**, and check that it turns green.
5. Google Calendar in a browser → **Other calendars → + → From URL**:

       https://YOUR_USERNAME.github.io/deadline-bot/deadlines.ics

Google refreshes subscribed calendars on its own schedule, often after about a day.

## What appears

- `DEADLINE: ...` read from the official page. Timed events *end* at the deadline.
- `28 days left` / `7 days left`: reminders; change `reminder_days` in `facilities.yaml`.
- `[TENTATIVE] ...`: an estimate from earlier cycles, or a month in which a call is
  expected (placed on the 1st). Replaced when a real date is found.

**Always confirm a deadline on the official page before relying on it.**
The bot reads dates only: it cannot tell that a mission has ended or that a call has
become archival-only.

## Problems

If a page fails or its wording changes, the bot keeps the last known date and opens a
GitHub issue. Watch the repository to get these by email. The issue closes itself once
the pages work again. If the workflow itself fails, look in the Actions tab.
GitHub switches off schedules in public repositories after 60 days without activity; the
bot's weekly commit should prevent that, but glance at "Last run" in DEADLINES.md sometimes.

## Adding a telescope

Copy an entry in `facilities.yaml`, change `id`, `name`, `url`, and write `deadline` to
match the page wording with `{DATE}` in place of the date. For
"Proposals due: 17 March 2027, 18:00 UT":

    deadline: 'Proposals due:?\s*{DATE}'

Test without writing anything:

    pip install -r requirements.txt
    python3 check_deadlines.py --dry-run

If a site can't be read, add the date under `manual:` at the end of the file.
