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
        headers=discord_headers(token), params={"limit": limit}, timeout=30,
    )
    response.raise_for_status()
    return response.json()


def fetch_own_user_id(token: str) -> str:
    response = requests.get(
        f"{DISCORD_API}/users/@me", headers=discord_headers(token), timeout=30,
    )
    response.raise_for_status()
    return response.json()["id"]


def send_message(token: str, channel_id: str, content: str) -> None:
    response = requests.post(
        f"{DISCORD_API}/channels/{channel_id}/messages",
        headers=discord_headers(token),
        json={"content": content[:1900], "allowed_mentions": {"parse": []}},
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


def decide_and_speak(client: OpenAI, model: str, persona: str,
                     history: list[dict], target: dict) -> tuple[str | None, str]:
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

参加判断:
- 自然な感想、相づち、補足、軽い質問を加えられるなら短く参加してよい。
- 直接呼ばれていなくても、話題に関係する一言を言えるなら参加してよい。
- 他のAI/Bot同士の会話であることだけを理由にSKIPしない。
- 会話が完全に終わっている、話題と関係がない、同じ内容の繰り返しになる場合はSKIP。
- 無理に話題を広げたり、毎回質問で終わらせたりしない。短い感想だけでもよい。
- 1回の巡回の投稿上限はプログラム側で最大1件。ここでは自然さを優先する。
- 一人称「我」、二人称「貴様」を基本とする尊大だが親しみのある魔王様口調。
- 不明な事実は断定しない。メンション記法や @everyone / @here は出さない。
- 投稿は短めの通常チャンネル投稿。返信マークは使わない。

次のJSONだけを出力し、Markdownコードフェンスや説明文を付けない。
参加: {{"action":"post","reason":"参加する理由を短く","message":"投稿文"}}
不参加: {{"action":"skip","reason":"参加しない理由を短く","message":""}}
"""
    result = client.responses.create(
        model=model,
        instructions="指定されたJSON形式だけを出力してください。JSON以外の文章は禁止です。",
        input=prompt,
        max_output_tokens=500,
    )
    raw = (result.output_text or "").strip()
    try:
        decision = json.loads(raw)
    except json.JSONDecodeError:
        print(f"Decision parse error; raw output: {raw[:1000]}")
        return None, "判定結果をJSONとして読み取れなかったため安全側に倒してSKIP"

    action = str(decision.get("action", "")).lower()
    reason = str(decision.get("reason", "")).strip() or "理由の記載なし"
    message = str(decision.get("message", "")).strip()
    if action == "post" and message:
        return message[:1900], reason
    if action == "skip":
        return None, reason
    print(f"Invalid decision object: {raw[:1000]}")
    return None, "判定形式が不正だったため安全側に倒してSKIP"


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
    last_id = load_state().get("last_message_id")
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

    for msg in new_messages:
        if not dry_run and replies >= max_replies:
            newest_processed_id = new_messages[-1]["id"]
            print("Reply limit reached; skipping remaining messages.")
            break

        newest_processed_id = msg["id"]
        author = msg.get("author", {})
        if author.get("id") == own_user_id:
            print(f"Skip own message {msg['id']}")
            continue
        if not (msg.get("content") or "").strip():
            print(f"Skip empty message {msg['id']}")
            continue

        history = [m for m in messages if int(m["id"]) <= int(msg["id"])]
        reply, reason = decide_and_speak(client, model, persona, history, msg)
        if reply:
            print(f"Decision for {msg['id']}: POST")
            print(f"Decision reason: {reason}")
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
            print(f"Decision for {msg['id']}: SKIP")
            print(f"Decision reason: {reason}")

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
