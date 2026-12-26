# Spanish Flashcards

A project for learning Spanish vocabulary with Persian meanings and example sentences.

## Telegram Channel

Join the Telegram channel to receive Spanish vocabulary flashcards:

**[Join Spanish Flashcards on Telegram](https://t.me/SpasnishFlashcards)**


## Personal Telegram learning bot

The public channel keeps its shared vocabulary posts. Members can also open the existing bot in a private chat and send `/start` to receive their own vocabulary schedule.

### Personal features

- Choose a new-word interval: 5, 15, 30, or 60 minutes.
- Mark each word as **known** or **needs review**.
- Review requests are scheduled with increasing intervals.
- Pause and resume private messages with `/pause` and `/resume`.
- Change the interval at any time with `/settings`.

### Running the personal bot

Run `python personal_bot.py` in a persistent Python host. Configure the existing Telegram bot token as the `BOT_TOKEN` environment secret. Keep `words.json` in the project directory and use persistent storage for `flashcards_users.sqlite3`.

The personal bot uses Telegram long polling. Before starting it, make sure no webhook is configured for this bot. It deliberately stops rather than deleting an existing webhook. The existing GitHub Actions channel publisher remains a separate process and is not changed by this personal bot.
