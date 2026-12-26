import json
import os
import sys
from pathlib import Path

import requests
from openai import OpenAI

DISCORD_API = "https://discord.com/api/v10"
STATE_PATH = Path("state.json")

def required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value

def discord_headers(token: str) -> dict:
    return {"Authorization": f"Bot {token}", "Content-Type": "application/json"}

def fetch_messages(token: str, channel_id: str, limit: int = 50) -> list[dict]:
    response = requests.get(
        f"{DISCORD_API}/channels/{channel_id}/messages",
        headers=discord_headers(token),
        params={"limit": limit},
        timeout=30,
    )
    response.raise_for_status()
    return response.json()

def fetch_own_user_id(token: str) -> str:
    response = requests.get(
        f"{DISCORD_API}/users/@me",
        headers=discord_headers(token),
        timeout=30,
    )
    response.raise_for_status()
    return response.json()["id"]

def send_message(token: str, channel_id: str, content: str) -> None:
    # Prevent accidental @everyone/@here or user pings from model-generated text.
    payload = {
        "content": content[:1900],
        "allowed_mentions": {"parse": []},
    }
    response = requests.post(
        f"{DISCORD_API}/channels/{channel_id}/messages",
        headers=discord_headers(token),
        json=payload,
        timeout=30,
    )
    response.raise_for_status()

def load_state() -> dict:
    if not STATE_PATH.exists():
        return {}
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}

def save_state(last_message_id: str) -> None:
    STATE_PATH.write_text(
        json.dumps({"last_message_id": last_message_id}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

def decide_and_speak(client: OpenAI, model: str, persona: str, history: list[dict], target: dict) -> str | None:
    lines = []
    for msg in history[-12:]:
        author = msg.get("author", {})
        name = author.get("global_name") or author.get("username") or "unknown"
        content = (msg.get("content") or "").strip()
        if content:
            lines.append(f"{name}: {content[:1200]}")
    transcript = "\n".join(lines)

    prompt = f"""
Discordチャンネル全体の会話の流れを読み、自然に参加するか判断してください。
あなたは「魔王様」という人格です。{persona}

直近の会話:
{transcript}

今回確認する新着投稿:
投稿者: {target.get('author', {}).get('global_name') or target.get('author', {}).get('username', 'unknown')}
本文: {(target.get('content') or '')[:1500]}

判断ルール:
- 特定の投稿への返信文ではなく、チャンネルに単独で流す通常の発言を作る。
- 会話の流れに自然に加われる場合、話題への感想・補足・質問などを短く投稿してよい。
- 誰かに返事をする必要がある場合も、返信マークなしで読んで自然な文章にする。直前の発言を引用したり「それへの返信だ」と説明したりしない。
- 関係が薄い、話題が完結している、無理に参加する必要がない場合は投稿しない。
- 他のAI/Botとの会話を延々と続けない。自分から話題を広げすぎない。
- 一人称「我」、二人称「貴様」を基本とし、尊大だが親しみのある魔王様口調。
- 事実が不明なことは断定しない。
- Discordのメンション記法や @everyone / @here を出力しない。

出力形式:
投稿する場合は通常のチャンネル投稿文だけを出力。
投稿しない場合は、文字列 SKIP だけを出力。
"""
    result = client.responses.create(
        model=model,
        instructions="あなたはDiscord上で会話するアシスタントです。指示された出力形式を厳守してください。",
        input=prompt,
        max_output_tokens=350,
    )
    text = (result.output_text or "").strip()
    if not text or text.upper() == "SKIP":
        return None
    return text[:1900]

def main() -> int:
    token = required_env("DISCORD_BOT_TOKEN")
    channel_id = required_env("DISCORD_CHANNEL_ID")
    api_key = required_env("OPENAI_API_KEY")
    model = os.getenv("OPENAI_MODEL", "gpt-6.2-sol")
    dry_run = os.getenv("DRY_RUN", "true").lower() == "true"
    max_replies = int(os.getenv("MAX_REPLIES_PER_RUN", "1"))
    persona = os.getenv(
        "PERSONA_NOTE",
        "創作や雑談を楽しみ、必要なときに役立つ返答をする。無理に会話へ割り込まない。",
    )

    own_user_id = fetch_own_user_id(token)
    messages = fetch_messages(token, channel_id, limit=50)
    if not messages:
        print("No messages returned.")
        return 0

    messages = sorted(messages, key=lambda m: int(m["id"]))
    state = load_state()
    last_id = state.get("last_message_id")

    # First run establishes a baseline instead of replying to old history.
    if not last_id:
        newest_id = messages[-1]["id"]
        save_state(newest_id)
        print(f"Initialized cursor at latest message {newest_id}. No replies sent on first run.")
        return 0

    new_messages = [m for m in messages if int(m["id"]) > int(last_id)]
    if not new_messages:
        print("No new messages.")
        return 0

    client = OpenAI(api_key=api_key)
    replies = 0
    newest_processed_id = last_id

    for index, msg in enumerate(new_messages):
        if not dry_run and replies >= max_replies:
            newest_processed_id = new_messages[-1]["id"]
            print("Reply limit reached; skipping remaining messages.")
            break

        newest_processed_id = msg["id"]
        author = msg.get("author", {})
        if author.get("id") == own_user_id:
            print(f"Skip own message {msg['id']}")
            continue

        content = (msg.get("content") or "").strip()
        if not content:
            print(f"Skip empty message {msg['id']}")
            continue

        # Only include conversation history up to the message being evaluated.
        history_up_to_target = [m for m in messages if int(m["id"]) <= int(msg["id"])]
        reply = decide_and_speak(client, model, persona, history_up_to_target, msg)
        if reply:
            print(f"Post candidate after {msg['id']}: {reply}")
            if not dry_run and replies < max_replies:
                send_message(token, channel_id, reply)
                replies += 1
                print(f"Sent normal channel post after {msg['id']}")
            elif dry_run:
                print("DRY_RUN=true: reply not sent.")
            else:
                print("Reply limit reached; not sent.")
        else:
            print(f"SKIP message {msg['id']}")
        # Only include conversation history up to the message being evaluated.
        history_up_to_target = [m for m in messages if int(m["id"]) <= int(msg["id"])]
        reply = decide_and_speak(client, model, persona, history_up_to_target, msg)
        if reply:
            print(f"Post candidate after {msg['id']}: {reply}")
            if not dry_run and replies < max_replies:
                send_message(token, channel_id, reply)
                replies += 1
                print(f"Sent normal channel post after {msg['id']}")
            elif dry_run:
                print("DRY_RUN=true: reply not sent.")
            else:
                print("Reply limit reached; not sent.")
        else:
            print(f"SKIP message {msg['id']}")

    # Advance cursor only after the whole batch was handled.
    save_state(newest_processed_id)
    print(f"Finished. New messages: {len(new_messages)}; posts sent: {replies}; dry_run: {dry_run}")
    return 0

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except requests.HTTPError as exc:
        print(f"Discord HTTP error: {exc}", file=sys.stderr)
        if exc.response is not None:
            print(exc.response.text[:1000], file=sys.stderr)
        raise
