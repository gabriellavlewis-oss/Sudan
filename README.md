# Sudan Bill Tracker

Every morning, this project checks the [Congress.gov API](https://api.congress.gov/) for bills and resolutions in the **119th Congress** whose titles mention Sudan (or Darfur, or the Rapid Support Forces) and adds new ones to a Notion database.

A bill is added if its title contains a keyword **and** either:
- it was introduced on or after the start date (default `2026-01-01`), or
- it was introduced earlier, but Congress acted on it on or after the start date (e.g. a 2025 bill marked up in 2026).

Bills already in your database (matched by the "Bill No." column) are skipped.

## One-time setup

### 1. Notion
1. Go to <https://www.notion.so/profile/integrations> and create a new **internal integration**. Copy its **Internal Integration Secret**. This is your `NOTION_TOKEN`.
2. Make sure your database has these columns with these exact names and types:

   | Column | Type |
   |---|---|
   | Title | Title |
   | Bill No. | Text |
   | Date | Date |
   | Link | Text (a URL column also works) |

3. Open the database in Notion, click **`...`** (top right) > **Connections** > add your integration. *(Without this step Notion will say it can't find the database.)*
4. Get the database ID: open the database as a full page and look at the address. It looks like `notion.so/yourworkspace/`**`1a2b3c4d5e6f...`**`?v=...`. The 32-character code before the `?` is your `NOTION_DATABASE_ID`.

### 2. Congress.gov
Request a free API key at <https://api.congress.gov/sign-up/>. It is emailed to you. This is your `CONGRESS_API_KEY`.

### 3. GitHub
1. Upload this folder's contents to a new GitHub repository (keep the `.github` folder).
2. Go to **Settings > Secrets and variables > Actions > New repository secret** and add three secrets, named exactly:
   - `CONGRESS_API_KEY`
   - `NOTION_TOKEN`
   - `NOTION_DATABASE_ID`

   The code never contains these values; GitHub hands them to the script at run time.

## Running it

- **Automatically:** every day at 12:00 UTC (about 6 to 7 am in Illinois). To change the time, edit the `cron` line in `.github/workflows/track-sudan-bills.yml`.
- **By hand:** open the **Actions** tab > **Track Sudan bills** > **Run workflow**. You can change the keywords and start date, and tick **Dry run** to only list matching bills without touching Notion. Do a dry run first to check everything works.

Results are printed in the run's log (click the run, then the `track` job).

## Troubleshooting

Errors are written in plain English at the bottom of the log. Common ones:

| Message | Fix |
|---|---|
| "The secret ... is missing" | Add the secret with exactly that name (step 3 above). |
| "Congress.gov rejected your API key" | Re-copy the key; no spaces or quotes. |
| "Notion could not find your database..." | Check the database ID, and connect the integration to the database (step 1.3). |
| "Your Notion database does not match..." | Rename or retype the column it names. |

Note: GitHub pauses scheduled workflows in a repository after 60 days with no repository activity. If the daily runs stop, open the Actions tab and re-enable the workflow.

## Running on your own computer (optional)

```bash
pip install -r requirements.txt
export CONGRESS_API_KEY="your-key"
export DRY_RUN=true          # lists bills only; Notion secrets not needed
python track_sudan_bills.py
```

For a real run, unset `DRY_RUN` and also set `NOTION_TOKEN` and `NOTION_DATABASE_ID`.
