---
description: wiki の規模、構成、リンク密度と、スケーリングのどの閾値に達しているかを表示する。
---

`skills/info-hive/references/command-target.md` を読み、`resolve_target` または CLI の `--resolve` で対象の `<WIKI_ROOT>` を決める。未初期化または確認不能と返った場合は、診断を示して止まる。統計を取り、結果に簡単な解釈を添えてユーザーに示す。MCP のツールと CLI の使い分けは、`info-hive` スキルの「MCP のツールと CLI の使い分け」に従う。wiki の MCP サーバーのツール `stats` が使える場合は、`wiki=<WIKI_ROOT の絶対パス>` を渡す（ツール名は接続に表示されたもの。Claude Code では `mcp__plugin_wiki_wiki__stats`）。結果の `index` は検索の索引の状態（`state` が `ready` なら埋め込み済み、`embedding` なら裏で埋め込み中、`pending` ならまだ始めていない）、`server` はサーバーのコードの版である。索引をまだ開いていない wiki では、最初の呼び出しで wiki を読み込むので、少し時間がかかる。ツールが使えない場合は、`python "${CLAUDE_PLUGIN_ROOT}/skills/info-hive/scripts/wiki_stats.py" "<WIKI_ROOT>"` を実行する（`--json` を付けると同じ集計を JSON で返す。索引の状態は含まない）。

ツールが返した `advice` と `oversized` を使い、該当する助言とページ数を示す。CLI ではスクリプトが表示した助言を使う。

移行の手順は `skills/info-hive/references/scaling-playbook.md` を参照。
