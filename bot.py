import os
import json
import random
import hashlib
import html
import time
import requests
from datetime import datetime
from zoneinfo import ZoneInfo

TIMEZONE = "Asia/Tehran"
START_HOUR = 8
END_HOUR = 20

BOT_TOKEN = os.environ.get("BOT_TOKEN")
CHANNEL_ID = os.environ.get("CHANNEL_ID")

WORDS_FILE = "words.json"
STATE_FILE = "word_state.json"

MAX_SEND_ATTEMPTS = 4
REQUEST_TIMEOUT = 20


def load_words():
    with open(WORDS_FILE, "r", encoding="utf-8") as file:
        words = json.load(file)

    # Remove duplicate Spanish entries
    unique_words = []
    seen = set()

    for word in words:
        key = " ".join(word["spanish"].casefold().split())

        if key not in seen:
            seen.add(key)
            unique_words.append(word)

    return unique_words


def load_state(words):
    fingerprint = hashlib.sha256(
        json.dumps(
            [word["spanish"] for word in words],
            ensure_ascii=False
        ).encode("utf-8")
    ).hexdigest()

    try:
        with open(STATE_FILE, "r", encoding="utf-8") as file:
            state = json.load(file)

        order = state["order"]
        next_index = state["next_index"]

        valid_order = (
            isinstance(order, list)
            and len(order) == len(words)
            and sorted(order) == list(range(len(words)))
        )

        if (
            state.get("fingerprint") == fingerprint
            and valid_order
            and isinstance(next_index, int)
            and 0 <= next_index <= len(words)
        ):
            return state

    except (
        FileNotFoundError,
        json.JSONDecodeError,
        KeyError,
        TypeError
    ):
        pass

    # First run or vocabulary list changed
    order = list(range(len(words)))
    random.shuffle(order)

    return {
        "fingerprint": fingerprint,
        "order": order,
        "next_index": 0
    }


def save_state(state):
    temp_file = STATE_FILE + ".tmp"

    with open(temp_file, "w", encoding="utf-8") as file:
        json.dump(state, file, ensure_ascii=False, indent=2)

    os.replace(temp_file, STATE_FILE)


def send_telegram_message(url, message):
    payload = {
        "chat_id": CHANNEL_ID,
        "text": message,
        "parse_mode": "HTML"
    }

    for attempt in range(1, MAX_SEND_ATTEMPTS + 1):
        try:
            response = requests.post(
                url,
                data=payload,
                timeout=REQUEST_TIMEOUT
            )

            # Retry rate limits and temporary Telegram server errors.
            if response.status_code == 429 or response.status_code >= 500:
                if attempt == MAX_SEND_ATTEMPTS:
                    response.raise_for_status()

                retry_after = 0
                try:
                    retry_after = int(
                        response.json().get("parameters", {}).get("retry_after", 0)
                    )
                except (ValueError, TypeError, json.JSONDecodeError):
                    pass

                delay = min(retry_after, 30) if retry_after > 0 else min(2 ** attempt, 15)
                print(
                    f"Telegram temporarily unavailable "
                    f"(HTTP {response.status_code}). "
                    f"Retrying in {delay}s ({attempt}/{MAX_SEND_ATTEMPTS})."
                )
                time.sleep(delay)
                continue

            # Do not retry permanent client errors such as invalid chat_id or token.
            response.raise_for_status()

            result = response.json()
            if not result.get("ok"):
                raise RuntimeError(f"Telegram API rejected the message: {result}")

            return result

        except (requests.Timeout, requests.ConnectionError) as error:
            if attempt == MAX_SEND_ATTEMPTS:
                raise RuntimeError(
                    f"Could not connect to Telegram after {MAX_SEND_ATTEMPTS} attempts: {error}"
                ) from error

            delay = min(2 ** attempt, 15) + random.uniform(0, 1)
            print(
                f"Telegram connection failed: {error}. "
                f"Retrying in {delay:.1f}s ({attempt}/{MAX_SEND_ATTEMPTS})."
            )
            time.sleep(delay)

    raise RuntimeError("Telegram message could not be sent.")


def main():
    now = datetime.now(ZoneInfo(TIMEZONE))

    if not (START_HOUR <= now.hour < END_HOUR):
        print("Outside Tehran active hours. No message sent.")
        return

    if not BOT_TOKEN or not CHANNEL_ID:
        raise RuntimeError("BOT_TOKEN or CHANNEL_ID is missing.")

    words = load_words()

    if not words:
        print("Vocabulary list is empty.")
        return

    state = load_state(words)

    # Start a new cycle after every word has been sent
    if state["next_index"] >= len(words):
        state["order"] = list(range(len(words)))
        random.shuffle(state["order"])
        state["next_index"] = 0

    word = words[state["order"][state["next_index"]]]

    message = (
        f"🇪🇸 {html.escape(word['spanish'])}\n"
        f"🇮🇷 <tg-spoiler>{html.escape(word['persian'])}</tg-spoiler>\n\n"
        f"💬 {html.escape(word['example'])}\n"
        f"<tg-spoiler>{html.escape(word['example_persian'])}</tg-spoiler>"
    )

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

    send_telegram_message(url, message)

    # Save progress only after Telegram confirms successful delivery.
    state["next_index"] += 1
    save_state(state)

    print(
        f"Vocabulary message sent successfully: "
        f"{state['next_index']}/{len(words)} in this cycle."
    )


if __name__ == "__main__":
    main()
