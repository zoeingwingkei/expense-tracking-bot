# Expense Tracking Bot

A Telegram bot that tracks household expenses. Send natural language messages like "coffee $5" or "rent $3000" in a group chat, and the bot parses them with an LLM and logs them to Google Sheets.

## Architecture

```
Telegram group chat → Webhook → Flask server → LLM (parse, e.g. Claude Haiku) → Google Sheets (log) → Telegram reply
```

## Setup

1. **Create a Telegram bot** — Message @BotFather on Telegram to create a new bot, disable group privacy, and add it to a group chat with your partner. [Telegram Bot docs](https://core.telegram.org/bots#botfather)
2. **Get an LLM API key** — Sign up for an API key from your preferred LLM provider (e.g. [Anthropic](https://docs.anthropic.com/en/api/getting-started)).
3. **Set up Google Sheets** — Create a spreadsheet, enable the Google Sheets API, create a service account, and share the sheet with it. [Google Sheets API quickstart](https://developers.google.com/workspace/sheets/api/quickstart/python)
4. **Deploy to a server** — Deploy this Flask app to any hosting provider (e.g. [Railway](https://docs.railway.com/guides/flask)) and add the environment variables from `.env.example`.
5. **Register the webhook** — Open `https://api.telegram.org/bot{TOKEN}/setWebhook?url=https://{YOUR_URL}/webhook` in your browser to connect Telegram to your server.

## Environment Variables

| Variable | Description |
|---|---|
| `TELEGRAM_TOKEN` | Bot token from @BotFather |
| `ANTHROPIC_API_KEY` | API key from your LLM provider (e.g. console.anthropic.com) |
| `GOOGLE_SHEETS_ID` | Spreadsheet ID from the Google Sheets URL |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | Full JSON contents of the service account key file |

## Customization

### Categories

Default: Food, Housing, Pet, Subscriptions, Phone Bill, Car, Entertainment & Shopping, Others

To change the categories, update the `CATEGORIES` list at the top of `app.py` (line 21).

### Prompt

The prompt used to parse expense messages is defined in the `get_parse_prompt()` function in `app.py` (line 51). You can edit it to change how the bot interprets messages, add context about your household, or adjust the parsing behavior.
