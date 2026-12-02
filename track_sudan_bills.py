#!/usr/bin/env python3
"""
Track Sudan-related legislation from the 119th Congress in a Notion database.

What it does:
  1. Asks the Congress.gov API for every bill/resolution in the 119th Congress
     that was updated on or after START_DATE.
  2. Keeps the ones whose title contains one of the KEYWORDS.
  3. Looks up each match and keeps it only if it was introduced on/after
     START_DATE, OR (if introduced earlier) Congress took an action on it on/after
     START_DATE.
  4. Adds each match to your Notion database, skipping bill numbers that are
     already there. (In dry-run mode it only prints the matches.)

Secrets are read from environment variables (never stored in the code):
  CONGRESS_API_KEY     - your Congress.gov API key
  NOTION_TOKEN         - your Notion integration token
  NOTION_DATABASE_ID   - the ID of your Notion database

Optional settings (environment variables):
  KEYWORDS    - comma-separated, default "sudan,darfur,rapid support forces"
  START_DATE  - YYYY-MM-DD, default "2026-01-01"
  DRY_RUN     - "true" to list matches without writing to Notion
"""

import os
import sys
import time
import datetime as dt

import requests

# ----------------------------------------------------------------------------
# Settings
# ----------------------------------------------------------------------------
CONGRESS_NUMBER = 119
CONGRESS_BASE = "https://api.congress.gov/v3"
NOTION_BASE = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"

DEFAULT_KEYWORDS = "sudan,darfur,rapid support forces"
DEFAULT_START_DATE = "2026-01-01"

# Bill type code -> (how it is written, slug used in Congress.gov web links)
BILL_TYPES = {
    "HR": ("H.R.", "house-bill"),
    "S": ("S.", "senate-bill"),
    "HRES": ("H.Res.", "house-resolution"),
    "SRES": ("S.Res.", "senate-resolution"),
    "HJRES": ("H.J.Res.", "house-joint-resolution"),
    "SJRES": ("S.J.Res.", "senate-joint-resolution"),
    "HCONRES": ("H.Con.Res.", "house-concurrent-resolution"),
    "SCONRES": ("S.Con.Res.", "senate-concurrent-resolution"),
}

# The Notion columns we need, and the column type each must have.
# ("Link" may be either a Text column or a URL column.)
NOTION_COLUMNS = {
    "Bill No.": ["rich_text"],
    "Title": ["title"],
    "Date": ["date"],
    "Link": ["rich_text", "url"],
}
NOTION_TYPE_NAMES = {"rich_text": "Text", "title": "Title", "date": "Date", "url": "URL"}


class UserError(Exception):
    """A problem we can explain to the user in plain English."""


# ----------------------------------------------------------------------------
# Small helpers
# ----------------------------------------------------------------------------
def say(message=""):
    print(message, flush=True)


def get_secret(name, where_to_get):
    value = os.environ.get(name, "").strip()
    if not value:
        raise UserError(
            f"The secret {name} is missing or empty.\n"
            f"  {where_to_get}\n"
            f"  On GitHub: repository > Settings > Secrets and variables > Actions > "
            f"New repository secret (name it exactly {name})."
        )
    return value


def http(method, url, service, **kwargs):
    """Make a web request, retrying a few times if the service is busy."""
    for attempt in range(1, 5):
        try:
            response = requests.request(method, url, timeout=30, **kwargs)
        except requests.exceptions.RequestException as err:
            # Only show the error type so nothing sensitive is ever printed.
            if attempt == 4:
                raise UserError(
                    f"Could not connect to {service} ({type(err).__name__}). "
                    f"Check your internet connection, or try again in a few minutes."
                )
            time.sleep(2 * attempt)
            continue

        if response.status_code == 429 or response.status_code >= 500:
            if attempt == 4:
                raise UserError(
                    f"{service} is busy or having problems (HTTP {response.status_code}). "
                    f"Please try again in a few minutes."
                )
            try:
                wait = int(response.headers.get("Retry-After", 2 * attempt))
            except ValueError:
                wait = 2 * attempt
            time.sleep(min(wait, 60))
            continue

        return response


def short_text(response):
    return response.text[:300].replace("\n", " ")


# ----------------------------------------------------------------------------
# Congress.gov
# ----------------------------------------------------------------------------
def congress_get(path, api_key, params=None):
    response = http(
        "GET",
        f"{CONGRESS_BASE}{path}",
        "Congress.gov",
        headers={"X-Api-Key": api_key},
        params={"format": "json", **(params or {})},
    )
    if response.status_code in (401, 403):
        raise UserError(
            "Congress.gov rejected your API key.\n"
            "  Check that the CONGRESS_API_KEY secret contains only the key "
            "(no spaces or quotes).\n"
            "  You can request a free key at https://api.congress.gov/sign-up/"
        )
    if response.status_code != 200:
        raise UserError(
            f"Congress.gov returned an unexpected answer (HTTP {response.status_code}) "
            f"for {path}: {short_text(response)}"
        )
    try:
        return response.json()
    except ValueError:
        raise UserError(f"Congress.gov sent a reply that could not be read for {path}.")


def find_title_matches(api_key, keywords, start_date):
    """Page through all 119th Congress bills updated since start_date and
    return the ones whose title contains a keyword."""
    matches = []
    offset = 0
    limit = 250
    total = None
    while True:
        data = congress_get(
            f"/bill/{CONGRESS_NUMBER}",
            api_key,
            {
                "fromDateTime": f"{start_date}T00:00:00Z",
                "limit": limit,
                "offset": offset,
            },
        )
        bills = data.get("bills", [])
        total = data.get("pagination", {}).get("count", total)

        for bill in bills:
            title = (bill.get("title") or "").lower()
            if any(keyword in title for keyword in keywords):
                matches.append(bill)

        offset += limit
        say(f"  Checked {min(offset, total or offset)} of {total if total is not None else '?'} bills...")
        if not bills or total is None or offset >= total:
            break
    return matches


def build_bill_record(summary, api_key, start_date):
    """Fetch full details for one bill. Returns a dict, or None if the bill
    should be skipped (introduced before start_date and no action since)."""
    bill_type = (summary.get("type") or "").upper()
    number = summary.get("number")
    if bill_type not in BILL_TYPES or not number:
        return None

    detail = congress_get(f"/bill/{CONGRESS_NUMBER}/{bill_type.lower()}/{number}", api_key)
    bill = detail.get("bill", {})

    introduced = bill.get("introducedDate") or ""
    last_action = (bill.get("latestAction") or {}).get("actionDate") or ""

    introduced_in_range = bool(introduced) and introduced >= start_date
    acted_in_range = bool(last_action) and last_action >= start_date
    if not (introduced_in_range or acted_in_range):
        return None

    label, slug = BILL_TYPES[bill_type]
    return {
        "number": f"{label} {number}",
        "title": bill.get("title") or summary.get("title") or "(no title)",
        "introduced": introduced,
        "last_action": last_action,
        "link": f"https://www.congress.gov/bill/{CONGRESS_NUMBER}th-congress/{slug}/{number}",
    }


# ----------------------------------------------------------------------------
# Notion
# ----------------------------------------------------------------------------
def notion_call(method, path, token, body=None):
    response = http(
        method,
        f"{NOTION_BASE}{path}",
        "Notion",
        headers={
            "Authorization": f"Bearer {token}",
            "Notion-Version": NOTION_VERSION,
            "Content-Type": "application/json",
        },
        json=body,
    )
    if response.status_code == 401:
        raise UserError(
            "Notion rejected your token.\n"
            "  Check that the NOTION_TOKEN secret contains your integration's "
            "'Internal Integration Secret' (it starts with 'ntn_' or 'secret_')."
        )
    if response.status_code in (403, 404):
        raise UserError(
            "Notion could not find your database, or your integration is not allowed to use it.\n"
            "  1) Check the NOTION_DATABASE_ID secret.\n"
            "  2) Open your database in Notion > click '...' (top right) > Connections > "
            "add your integration. This step is easy to forget!"
        )
    if response.status_code == 400:
        try:
            message = response.json().get("message", short_text(response))
        except ValueError:
            message = short_text(response)
        raise UserError(f"Notion did not accept the request: {message}")
    if response.status_code not in (200, 201):
        raise UserError(f"Notion returned an unexpected answer (HTTP {response.status_code}): {short_text(response)}")
    return response.json()


def check_database_columns(token, database_id):
    """Make sure the database has the four columns we need, with the right types."""
    database = notion_call("GET", f"/databases/{database_id}", token)
    properties = database.get("properties", {})
    problems = []
    for column, allowed_types in NOTION_COLUMNS.items():
        if column not in properties:
            problems.append(f'  - Missing a column named exactly "{column}".')
        elif properties[column]["type"] not in allowed_types:
            wanted = " or ".join(NOTION_TYPE_NAMES[t] for t in allowed_types)
            actual = NOTION_TYPE_NAMES.get(properties[column]["type"], properties[column]["type"])
            problems.append(f'  - Column "{column}" should be type {wanted}, but it is {actual}.')
    if problems:
        raise UserError("Your Notion database does not match what this tool expects:\n" + "\n".join(problems))
    return {column: properties[column]["type"] for column in NOTION_COLUMNS}


def get_existing_bill_numbers(token, database_id):
    existing = set()
    cursor = None
    while True:
        body = {"page_size": 100}
        if cursor:
            body["start_cursor"] = cursor
        data = notion_call("POST", f"/databases/{database_id}/query", token, body)
        for page in data.get("results", []):
            parts = page.get("properties", {}).get("Bill No.", {}).get("rich_text", [])
            text = "".join(part.get("plain_text", "") for part in parts).strip()
            if text:
                existing.add(text.lower())
        if not data.get("has_more"):
            break
        cursor = data.get("next_cursor")
    return existing


def add_bill_to_notion(token, database_id, column_types, bill):
    if column_types["Link"] == "url":
        link_property = {"url": bill["link"]}
    else:
        link_property = {
            "rich_text": [{"type": "text", "text": {"content": bill["link"], "link": {"url": bill["link"]}}}]
        }

    properties = {
        "Title": {"title": [{"type": "text", "text": {"content": bill["title"][:2000]}}]},
        "Bill No.": {"rich_text": [{"type": "text", "text": {"content": bill["number"]}}]},
        "Link": link_property,
    }
    if bill["introduced"]:
        properties["Date"] = {"date": {"start": bill["introduced"]}}

    notion_call("POST", "/pages", token, {"parent": {"database_id": database_id}, "properties": properties})


# ----------------------------------------------------------------------------
# Main program
# ----------------------------------------------------------------------------
def main():
    keywords_text = os.environ.get("KEYWORDS", "").strip() or DEFAULT_KEYWORDS
    start_date = os.environ.get("START_DATE", "").strip() or DEFAULT_START_DATE
    dry_run = os.environ.get("DRY_RUN", "").strip().lower() in ("true", "1", "yes")

    keywords = [k.strip().lower() for k in keywords_text.split(",") if k.strip()]
    if not keywords:
        raise UserError("The keyword list is empty. Enter keywords separated by commas, e.g. sudan,darfur")
    try:
        dt.date.fromisoformat(start_date)
    except ValueError:
        raise UserError(f'The start date "{start_date}" is not valid. Use the format YYYY-MM-DD, e.g. 2026-01-01.')

    congress_key = get_secret(
        "CONGRESS_API_KEY", "Get a free key at https://api.congress.gov/sign-up/ and save it as a secret."
    )
    notion_token = notion_database_id = None
    if not dry_run:
        notion_token = get_secret(
            "NOTION_TOKEN", "Create an integration at https://www.notion.so/profile/integrations and copy its secret."
        )
        notion_database_id = get_secret(
            "NOTION_DATABASE_ID", "It is the 32-character code in your Notion database's web address."
        )

    say(f"Mode:       {'DRY RUN (nothing will be written to Notion)' if dry_run else 'LIVE (will add bills to Notion)'}")
    say(f"Keywords:   {', '.join(keywords)}")
    say(f"Start date: {start_date}")
    say()

    # Step 1: find title matches
    say(f"Step 1: Searching the {CONGRESS_NUMBER}th Congress for bills updated since {start_date}...")
    title_matches = find_title_matches(congress_key, keywords, start_date)
    say(f"  {len(title_matches)} bill(s) have a matching keyword in the title.")
    say()

    # Step 2: check dates
    say("Step 2: Checking introduction and action dates...")
    bills = []
    for summary in title_matches:
        record = build_bill_record(summary, congress_key, start_date)
        if record:
            bills.append(record)
    bills.sort(key=lambda b: b["introduced"], reverse=True)
    say(f"  {len(bills)} bill(s) qualify.")
    say()

    for bill in bills:
        say(f"  {bill['number']:<14} introduced {bill['introduced']}, last action {bill['last_action']}")
        say(f"      {bill['title']}")
        say(f"      {bill['link']}")
    say()

    if dry_run:
        say("Dry run finished. Nothing was written to Notion.")
        return

    # Step 3: write to Notion
    say("Step 3: Updating Notion...")
    column_types = check_database_columns(notion_token, notion_database_id)
    existing = get_existing_bill_numbers(notion_token, notion_database_id)
    say(f"  {len(existing)} bill(s) already in your database.")

    added = skipped = 0
    for bill in bills:
        if bill["number"].lower() in existing:
            skipped += 1
            continue
        add_bill_to_notion(notion_token, notion_database_id, column_types, bill)
        existing.add(bill["number"].lower())
        added += 1
        say(f"  Added {bill['number']}")
        time.sleep(0.4)  # stay under Notion's rate limit

    say()
    say(f"Done. Added {added} new bill(s), skipped {skipped} already in Notion.")


if __name__ == "__main__":
    try:
        main()
    except UserError as problem:
        message = str(problem)
        if os.environ.get("GITHUB_ACTIONS"):
            # Shows up as a red banner on the GitHub Actions run page.
            first_line = message.splitlines()[0]
            print(f"::error title=Sudan bill tracker failed::{first_line}")
        print(f"\nERROR: {message}\n", file=sys.stderr)
        sys.exit(1)
