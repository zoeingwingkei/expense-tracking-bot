import os
import json
import logging
from datetime import datetime

import anthropic
import gspread
import requests
from flask import Flask, request, jsonify
from google.oauth2.service_account import Credentials

# ---------------------------------------------------------------------------
# Configuration (all from environment variables)
# ---------------------------------------------------------------------------
TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
ANTHROPIC_API_KEY = os.environ["ANTHROPIC_API_KEY"]
GOOGLE_SHEETS_ID = os.environ["GOOGLE_SHEETS_ID"]
GOOGLE_SERVICE_ACCOUNT_JSON = os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"]

TELEGRAM_API = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}"
CATEGORIES = ["Food", "Housing", "Pet", "Subscriptions", "Phone Bill", "Car", "Entertainment & Shopping", "Others"]

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Initialize clients
# ---------------------------------------------------------------------------
app = Flask(__name__)

# Anthropic client
claude = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)

# Google Sheets client
scopes = [
    "https://www.googleapis.com/auth/spreadsheets",
]
service_account_info = json.loads(GOOGLE_SERVICE_ACCOUNT_JSON)
credentials = Credentials.from_service_account_info(service_account_info, scopes=scopes)
gc = gspread.authorize(credentials)
sheet = gc.open_by_key(GOOGLE_SHEETS_ID).sheet1
# Track last logged row per chat for undo
last_entry = {}

# ---------------------------------------------------------------------------
# Claude: parse expense from natural language
# ---------------------------------------------------------------------------
def get_parse_prompt():
    today = datetime.now().strftime("%Y-%m-%d")
    return f"""You are an expense parser for a household finance tracker.
Extract expense details from the user's message.

Today's date is {today}.

Rules:
- Return ONLY valid JSON, no other text
- amount: number (no dollar sign)
- category: one of {CATEGORIES}
- description: short description of what was purchased (2-5 words)
- date: in YYYY-MM-DD format. If the user mentions a date like "yesterday", "last month", "March 15", calculate the correct date relative to today. If no date is mentioned, use today's date ({today}).
- If the message doesn't look like an expense, return {{"error": "not an expense"}}

Examples:
- "uber to SFO $45" → {{"amount": 45, "category": "Car", "description": "uber to SFO", "date": "{today}"}}
- "rent $3000" → {{"amount": 3000, "category": "Housing", "description": "rent", "date": "{today}"}}
- "groceries at trader joes $62" → {{"amount": 62, "category": "Food", "description": "groceries trader joes", "date": "{today}"}}
- "new shoes 85" → {{"amount": 85, "category": "Entertainment & Shopping", "description": "new shoes", "date": "{today}"}}
- "dog food $40" → {{"amount": 40, "category": "Pet", "description": "dog food", "date": "{today}"}}
- "netflix $15" → {{"amount": 15, "category": "Subscriptions", "description": "netflix", "date": "{today}"}}
- "phone bill $85" → {{"amount": 85, "category": "Phone Bill", "description": "phone bill", "date": "{today}"}}
- "gas $50" → {{"amount": 50, "category": "Car", "description": "gas", "date": "{today}"}}
- "hey what's up" → {{"error": "not an expense"}}

Category descriptions for reference:
- Food: grocery, meals, coffee
- Housing: rent, utilities, electricity
- Car: gas, auto insurance, maintenance
- Pet: dog food, insurance, toys, meds
"""

def parse_expense(text: str) -> dict | None:
    """Send message text to Claude Haiku and parse the expense."""
    try:
        response = claude.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=200,
            system=get_parse_prompt(),
            messages=[{"role": "user", "content": text}],
        )
        raw = response.content[0].text
        logger.info(f"Claude raw response: {raw}")

        # Strip markdown code fences if present
        raw = raw.strip()
        if raw.startswith("```"):
            raw = raw.split("\n", 1)[1]  # remove first line (```json)
            raw = raw.rsplit("```", 1)[0]  # remove closing ```
            raw = raw.strip()

        result = json.loads(raw)
        if "error" in result:
            return None
        return result
    except (json.JSONDecodeError, IndexError, KeyError) as e:
        logger.error(f"Failed to parse Claude response: {e}")
        return None


# ---------------------------------------------------------------------------
# Google Sheets: append a row
# ---------------------------------------------------------------------------
def log_expense(date: str, amount: float, category: str, who: str, description: str):
    """Append an expense row to the Google Sheet."""
    row = [date, amount, category, who, description]
    sheet.append_row(row, value_input_option="USER_ENTERED")
    logger.info(f"Logged: {row}")


# ---------------------------------------------------------------------------
# Telegram: send a reply message
# ---------------------------------------------------------------------------
def send_telegram_reply(chat_id: int, text: str):
    """Send a message back to the Telegram group chat."""
    url = f"{TELEGRAM_API}/sendMessage"
    payload = {"chat_id": chat_id, "text": text}
    resp = requests.post(url, json=payload, timeout=10)
    if not resp.ok:
        logger.error(f"Telegram send failed: {resp.text}")


# ---------------------------------------------------------------------------
# Webhook endpoint
# ---------------------------------------------------------------------------

# undo function
UNDO_PHRASES = ["undo", "remove that", "scratch that", "delete that", "cancel that", "nvm"]


def undo_last(chat_id: int) -> str:
    """Delete the last logged expense for this chat."""
    entry = last_entry.get(chat_id)
    if not entry:
        return "Nothing to undo!"

    try:
        # Find and delete the row in Google Sheets
        all_rows = sheet.get_all_values()
        for i in range(len(all_rows) - 1, -1, -1):  # search from bottom
            row = all_rows[i]
            if (row[0] == entry["date"]
                    and row[1] == str(entry["amount"])
                    and row[2] == entry["category"]
                    and row[3] == entry["who"]
                    and row[4] == entry["description"]):
                sheet.delete_rows(i + 1)  # gspread is 1-indexed
                del last_entry[chat_id]
                return (
                    f"Removed:\n"
                    f"Date: {entry['date']}\n"
                    f"Amount: ${entry['amount']:.2f}\n"
                    f"Category: {entry['category']}\n"
                    f"Who: {entry['who']}\n"
                    f"Description: {entry['description'].capitalize()}"
                )
        return "Couldn't find the row to delete."
    except Exception as e:
        logger.error(f"Undo error: {e}")
        return f"Failed to undo: {e}"

@app.route("/webhook", methods=["POST"])
def webhook():
    """Handle incoming Telegram messages."""
    data = request.get_json()

    # Extract message info
    message = data.get("message")
    if not message:
        return jsonify({"ok": True})

    text = message.get("text", "")
    if not text:
        return jsonify({"ok": True})

    chat_id = message["chat"]["id"]
    sender = message.get("from", {}).get("first_name", "Unknown")

    # Ignore bot commands for now (optional: add /summary, /total later)
    if text.startswith("/"):
        return jsonify({"ok": True})

    # Check for undo commands
    if text.strip().lower() in UNDO_PHRASES:
        reply = undo_last(chat_id)
        send_telegram_reply(chat_id, reply)
        return jsonify({"ok": True})

    logger.info(f"Message from {sender}: {text}")

    # Parse with Claude
    expense = parse_expense(text)

    if expense is None:
        # Not an expense — silently ignore so normal chat isn't interrupted
        return jsonify({"ok": True})

    # Log to Google Sheets
    try:
        log_expense(
            date=expense.get("date", datetime.now().strftime("%Y-%m-%d")),
            amount=expense["amount"],
            category=expense["category"],
            who=sender,
            description=expense["description"],
        )
        # Save for undo
        last_entry[chat_id] = {
            "date": expense.get("date", datetime.now().strftime("%Y-%m-%d")),
            "amount": expense["amount"],
            "category": expense["category"],
            "who": sender,
            "description": expense["description"],
        }
    except Exception as e:
        logger.error(f"Sheets error: {e}")
        send_telegram_reply(chat_id, f"Failed to log expense: {e}")
        return jsonify({"ok": True})

    # Reply in chat
    reply = (
        f"Got it\n"
        f"• Date: {expense.get('date', datetime.now().strftime('%Y-%m-%d'))}\n"
        f"• Amount: ${expense['amount']:.2f}\n"
        f"• Category: {expense['category']}\n"
        f"• Who: {sender}\n"
        f"• Description: {expense['description'].capitalize()}"
    )
    send_telegram_reply(chat_id, reply)

    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# Health check (Railway uses this to confirm the app is running)
# ---------------------------------------------------------------------------
@app.route("/", methods=["GET"])
def health():
    return "Expense Tracking Bot is running!"


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
