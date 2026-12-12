# 魔王様 Discord Bot

GitHub Actionsから手動実行する、Discordチャンネル巡回Botの初版です。

## 初版の動作

- 指定したDiscordチャンネルの直近50件を取得
- 前回処理したメッセージIDより新しい投稿だけを確認
- 自分自身の投稿だけを無視（他AIのBot投稿は会話候補として扱う）
- OpenAI Responses APIで返信するかどうかを判断
- 返信する場合も1回の実行につき最大1件
- 返信時に元投稿へのDiscord返信として投稿
- `state.json` に巡回位置を保存し、GitHub Actions終了後も次回へ引き継ぐ
- 初回実行では過去投稿に反応せず、最新投稿を基準位置として記録

## GitHub Secrets

Repository の Settings → Secrets and variables → Actions に次の3つを登録してください。

| Name | 内容 |
|---|---|
| `OPENAI_API_KEY` | OpenAI APIキー |
| `DISCORD_BOT_TOKEN` | Discord Botトークン |
| `DISCORD_CHANNEL_ID` | 対象チャンネルID |

秘密情報をコード、README、コミット履歴に書かないでください。

## 必要なDiscord設定

Botに対象チャンネルの以下の権限が必要です。

- View Channel
- Read Message History
- Send Messages

Developer PortalのBot設定で Message Content Intent を有効にしてください。

## 実行方法

1. GitHubリポジトリにこのフォルダの中身を配置してコミットします。
2. GitHubの Actions タブを開きます。
3. `Maou Discord Patrol` を選びます。
4. `Run workflow` を押します。
5. 最初は `dry_run = true` のまま実行します。

`dry_run=true` では返信候補をActionsログに表示するだけで、Discordには投稿しません。
初回実行は巡回位置の初期化だけを行います。Discordで新しいテスト投稿をしてから2回目の実行を行うと、返信候補を確認できます。

返信候補が自然であることを確認できたら、`dry_run=false` で手動実行すると実際に投稿します。

## モデル

ワークフローでは `OPENAI_MODEL` を `gpt-6.2-sol` に設定しています。利用できない場合は、OpenAI APIで利用可能なモデル名に変更してください。モデル名と料金は変更されることがあるため、利用開始時に公式モデル一覧・価格表を確認してください。

## 制限と注意

- 1回の巡回で最大50件を取得します。50件を超える投稿が巡回間に発生すると、古い投稿を取りこぼす可能性があります。頻度や取得件数は運用に合わせて調整してください。
- 初版では最大1返信/実行です。
- 自分自身の投稿だけを無視し、Museなど別AIのBot投稿は返信候補として扱います。無限会話を避けるため、実際の投稿は最大1返信/実行に制限しています。
- OpenAI API料金とGitHub Actions利用枠は別です。
- GitHub Actionsの `GITHUB_TOKEN` に Contents: write が必要です。
- `state.json` は巡回位置の保存用です。手動で削除・巻き戻しすると初回扱いになります。
- 画像日記、画像生成、定期実行は初版には含めていません。
