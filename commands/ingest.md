---
description: ソース（論文、記事、文字起こし、PDF、メモ）を LLM Wiki に取り込む。
argument-hint: "<ソースのパス、URL、session、または説明> [ocr_mode=always]"
argument-description: "取り込むソース。ファイルのパス、URL、またはソースの説明（論文、記事、文字起こし、PDF、メモなど）を書く。Claude Code と Codex の会話は session（実行中の会話）、session:<ID> で渡す。Claude Code のファイルは session:<パス>、<パス>.jsonl、Codex の明示的な指定は codex:<ID> でも渡せる。YouTube の動画は URL から字幕を、X（旧 Twitter）の公開ポストは URL から本文、添付画像（JPEG・PNG）、添付動画（MP4）を取り込む。"
---

`info-hive` スキルの [取り込みの共通手順](${CLAUDE_PLUGIN_ROOT}/skills/info-hive/references/ingest-workflow.md) を開く。手順 0 の [対象の選択](${CLAUDE_PLUGIN_ROOT}/skills/info-hive/references/command-target.md) で対象と版を確かめ、`route` で判定した資料の手順を選ぶ。

ソース: $ARGUMENTS

Claude Code のセッション ID: `${CLAUDE_SESSION_ID}`（Claude Code の実行中の会話を取り込むときに使う）
