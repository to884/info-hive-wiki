# Codex での wiki の操作

スクリプトのパスの書き方は `SKILL.md` の「スクリプトのパス」にある。

## プラグイン一式がある場合

Codex のプラグインは `.codex-plugin/plugin.json` からスキルと MCP を読み込む。`commands/` の Markdown は Codex のスラッシュコマンドとしては登録されない。

`$wiki:info-hive <操作> <引数>` を受け取ったら、`uv run --quiet --script "<skill-root>/scripts/wiki_codex.py" <操作>` で共通の手順を読む。このスクリプトは引数の値を受け取らず、子プロセスも起動しない。表示された `<利用者の引数>` に当たる値は、依頼から読み取る。スクリプトや MCP に渡すときは、それぞれの引数として扱い、シェルの文字列にそのまま埋め込まない。

| 依頼 | 読む手順 | 主な処理 |
| --- | --- | --- |
| 初期化 | `init` | 保存先の確認、初期化、実行環境の準備、`AGENTS.md` との連携 |
| 資料の取り込み | `ingest` | raw、要約、関連ページ、索引とログ、グラフの更新 |
| 記事を書き出す | `export <記事>` | 記事・関連記事・原本の共有 ZIP を作成 |
| 記事を受け取る | `import <ZIP> <取り込み先>` | 受け手の個人 wiki またはプロジェクト wiki に取り込み |
| 質問 | `query` | 索引を先に読む、MCP か CLI で検索、出典と信頼度を示す |
| 点検 | `lint` | 構造とグラフの検査、内容の確認、修正案 |
| 統計 | `stats` | 規模、リンク、分割の目安 |
| 関係の問い合わせ | `graph` | 型付きの関係、経路、根拠 |
| Ossie のオントロジーを提案・検査する | `ontology` | 定義案、公式仕様と対応能力、固定版の状態、採用計画を試算 |
| 閲覧 | `browse` | ローカルの閲覧サーバーの起動・停止、静的 HTML |
| 概要 | `overview` | 指定ページからの生成、保存、状態の確認、削除。browse で表示 |
| 会話を見直す | `dream` | ローカルの定期タスクからも使える修正案の作成 |
| 経験を記録 | `learn` | 検証したタスクの経験 |
| 手順を改善 | `evolve` | 予算を決めた評価、提案、適用・ロールバック |
| 既存の wiki を更新 | `upgrade` | 既存の SCHEMA.md を保って差分を提案 |
| 使い方 | `help` | 一覧または `help query` などの個別のヘルプ |

自然言語の依頼でも、対応する操作の手順を先に読む。操作名が分からないときは `help` で一覧を見る。`<skill-root>` は、このファイルの一つ上の `SKILL.md` があるディレクトリである。`<plugin-root>` は、その二つ上にあるプラグインのルートである。

## Codex に合わせる点

- MCP のツール名は接続に表示された名前を使う。`wiki` には対象の wiki の絶対パスを渡す。結果が 0 件でも同じ検索を CLI でやり直さない。接続できない場合の CLI への戻り方は `SKILL.md` と共通の手順に従う。
- Read / Write / Edit / `str_replace` の指定は、Codex の読み取りと差分編集で行う。既存のページ全体を書き直さない。承認を得る指定や原本を保つ規則も同じである。
- メモリとの連携先は、プロジェクトなら `AGENTS.md`、ユーザー共通なら Codex のホームの `AGENTS.md`（既定は `~/.codex/AGENTS.md`）である。wiki の保存先と、プラグインの導入先は別である。
- `browse` は Codex のデスクトップアプリでブラウザのペインが使える場合は `--no-open` で起動して URL を開く。CLI では既定のブラウザを使う。終了するときは `browse --stop` を使い、ホストの終了に伴う停止だけを当てにしない。

## スキルだけがある場合

`npx skills add` などでスキルだけを導入した配置には、プラグインの `commands/` と `.mcp.json` は含まれない。`wiki_codex.py` に手順を捏造させたり、プラグインのルートを推測して探させたりしない。完全な操作手順と MCP の自動登録が必要なら、プラグイン一式の導入を案内する。

スキルだけでも、初期化は `SKILL.md` と `references/retrieval-setup.md`、取り込みは `references/ingest-workflow.md`、検索は `references/query-workflow.md`、点検は `references/lint-workflow.md`、グラフは `references/graph-workflow.md`、経験の記録と改善は `references/evolution-workflow.md` に従って、同梱の CLI で行える。プラグインの MCP がなければ CLI を使う。
