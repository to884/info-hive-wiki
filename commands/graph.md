---
description: wiki の型付きグラフ層をコンパイル、lint、またはクエリする。
argument-hint: "extract | lint | neighbors --node <id> | edges --subject <id> | path --from <id> --to <id> | facts --about <id>"
argument-description: "最初の語でサブコマンドを選ぶ。`extract` はグラフをコンパイルし、`lint` は型付きエッジを検証する。`neighbors --node <id>`、`edges --subject <id> [--predicate <p>]`、`path --from <id> --to <id> [--max-depth N]`、`facts --about <id>` はコンパイル済みのグラフに問い合わせる。"
---

`info-hive` スキルのグラフワークフローに従い、wiki に対してグラフ層の操作を実行する。手順、終了コード、オントロジーがないときの扱いの正本は `skills/info-hive/references/graph-workflow.md` である。

引数: $ARGUMENTS

0. `skills/info-hive/references/command-target.md` を読み、`resolve_target` または CLI の `--resolve` で対象の `<WIKI_ROOT>` を決める。未初期化または確認不能と返った場合は、診断を示して止まる。
1. グラフ層が有効かどうかは、各ツールと CLI が対象の版のオントロジーから判定する。MCP の `graph` がグラフ層は無効と返した場合、`lint` が `graph.state=disabled` を返した場合、または CLI がオントロジーがないと報告した場合は、`/wiki:upgrade` でグラフ層を導入できると伝える。
2. 最初の引数に応じて、次の処理を実行する。MCP のツールと CLI の使い分けは、`info-hive` スキルの「MCP のツールと CLI の使い分け」に従う。ツール名は接続に表示されたものを使う（Claude Code では `mcp__plugin_wiki_wiki__graph` など）。どのツールにも `wiki=<WIKI_ROOT の絶対パス>` を渡す。ツールが使えない場合は、矢印の右の CLI を実行する。ツール `graph` には `check_freshness=true` も渡し、抽出時の内容を照合する。
   - `extract` → いつも CLI で実行する（wiki の `graph/` に書き込むので、ツールにはない）。`uv run --script "${CLAUDE_PLUGIN_ROOT}/skills/info-hive/scripts/wiki_graph_extract.py" "<WIKI_ROOT>"`
   - `lint` → ツール `lint` の結果の `graph`（`state` が `checked` なら `findings`）を見る。構造の lint の結果も返るが、ここでは型付きエッジの検出結果だけを扱う。判定レイヤーの `--decide` が要るときと、ツールが使えないときは `uv run --script "${CLAUDE_PLUGIN_ROOT}/skills/info-hive/scripts/wiki_graph_lint.py" "<WIKI_ROOT>"`
   - `neighbors --node <id>` → ツール `graph` に `command="neighbors"`、`node=<id>`。CLI は `python "${CLAUDE_PLUGIN_ROOT}/skills/info-hive/scripts/wiki_graph_query.py" --check-freshness "<WIKI_ROOT>" neighbors --node <id>`
   - `edges --subject <id> [--predicate <p>]` → ツール `graph` に `command="edges"`、`subject=<id>`、任意の `predicate=<p>`。CLI は `python "${CLAUDE_PLUGIN_ROOT}/skills/info-hive/scripts/wiki_graph_query.py" --check-freshness "<WIKI_ROOT>" edges --subject <id> [--predicate <p>]`
   - `path --from <id> --to <id> [--max-depth N]` → ツール `graph` に `command="path"`、`from_node=<id>`、`to_node=<id>`、任意の `max_depth=N`。CLI は `python "${CLAUDE_PLUGIN_ROOT}/skills/info-hive/scripts/wiki_graph_query.py" --check-freshness "<WIKI_ROOT>" path --from <id> --to <id> [--max-depth N]`
   - `facts --about <id>` → ツール `graph` に `command="facts"`、`about=<id>`。CLI は `python "${CLAUDE_PLUGIN_ROOT}/skills/info-hive/scripts/wiki_graph_query.py" --check-freshness "<WIKI_ROOT>" facts --about <id>`
3. クエリ系のサブコマンドでは、結果を得たあと、関連の深いエッジをたどって元の wiki ページを開き、内容を要約する。引用には、グラフの行ではなく wiki ページへの `[[wikilinks]]` を使う。グラフは目的のページを早く見つけるためのものであり、証拠になるのは wiki ページとその raw ソースである。
4. `lint` では、検出結果を編集案として示す。型付きの `graph.relationships` を黙って書き換えてはならない。承認された修正を適用したら、コンパイル済みの成果物を markdown と同期させるために、`extract` を再実行するよう提案する。
5. 問い合わせが返した `freshness` を使う。`stale` は抽出時から入力が変わったこと、`unverified` は抽出時の記録や入力を確認できなかったことを表す。メッセージを示し、更新は利用者が選んだときに `extract` で行う。
6. `extract` が途中で止まっても、前の `graph.sqlite` は残り、問い合わせを続けられる。新しい内容にするには `extract` をもう一度実行する。
