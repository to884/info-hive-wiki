---
description: Ossie のオントロジーを提案・検査し、固定公開版の状態と採用計画を確認する。
argument-hint: "propose | inspect <ontology.json> | status | plan <ontology.json>"
argument-description: "propose は wiki に合う定義案を作る。inspect は定義を検査する。status は意味の状態を確認する。plan は形式2の公開版に対する採用計画を試算する。"
---

引数: $ARGUMENTS

1. `propose`、`status`、`plan` では `skills/info-hive/references/command-target.md` に従って wiki を決め、公開版の有無を確認し、根拠にする版を固定する。未初期化の wiki は診断を示す。`inspect` は wiki を必要としない。
2. `propose` の場合は対象 wiki の規約、索引、関連する記事と必要な原本を読み、利用者が答えたい問いに沿って型・関係、定義・適用条件・該当例と非該当例を提案する。記事の題名をすべて型にせず、顧客や製品などの実体を区別し、役割の違いを関係に表す。既存の定義があれば、追加・改名・統合・分割・廃止の影響と判断できない記録を示す。候補の JSON は wiki と原本の根の外にある作業用ディレクトリへ保存する。候補の実体型や関係の `description` に定義文を記し、適用条件・該当例と非該当例も記録する。根拠の記事と採用理由は提案の説明に結び付ける。
3. `inspect`、`propose`、`plan` では、同梱の `${CLAUDE_PLUGIN_ROOT}/skills/info-hive/scripts/ossie-spec-lock.json` を読み、固定した公式仕様のコミットが取得済みの作業用ディレクトリを使用する。なければ作業用ディレクトリにロックの upstream と commit を取得する。Git の clone と checkout の双方で改行変換を無効にする（`git -c core.autocrlf=false -c core.eol=lf clone --no-checkout <upstream> <保存先>`、`git -C <保存先> -c core.autocrlf=false -c core.eol=lf checkout --detach <commit>`）。公式仕様のファイル指紋の不一致では同じ条件で新しい作業用コピーを取得する。公式の Ontology スキーマと固定版の例から JSON を作り、既存の初期プロファイルが扱う実体型（EntityType）と二項関係を指定する。未知の語彙や解釈できない宣言を勝手に削って採用可能にしない。
4. 候補を検査する。 `uv run --python 3.12 --script "${CLAUDE_PLUGIN_ROOT}/skills/info-hive/scripts/wiki_ontology.py" inspect --file "<候補の JSON>" --specification "<固定した公式仕様のルート>"` 。公式検査と info-hive の処理能力の両方が確認できた場合だけ ready となる。診断と定義・処理条件の指紋を表示する。未対応や不正なものは内容と理由を示し、案を修正する場合は検査をやり直す。
5. 状態の確認は MCP の `semantic_status` または `uv run --python 3.12 --script "${CLAUDE_PLUGIN_ROOT}/skills/info-hive/scripts/wiki_ontology.py" status --wiki "<WIKI_ROOT>"` を使う。公開版を固定して確認する場合は `--release-id <ID>` を添える。未公開・未設定・定義採用済み・取り下げ済みの状態を区別し、`claim_count` は主張 head の件数として読む。現行評価が有効な主張の件数とは区別する。
6. `plan` は形式2の固定公開版で使う。操作 ID（小文字16進数32桁）、判断者の名前、理由、UTC の時刻を固定し、 `uv run --python 3.12 --script "${CLAUDE_PLUGIN_ROOT}/skills/info-hive/scripts/wiki_ontology.py" plan --wiki "<WIKI_ROOT>" --release-id "<公開版 ID>" --file "<候補の JSON>" --specification "<固定した公式仕様のルート>" --operation-id "<操作 ID>" --actor "<判断者>" --reason "<理由>" --recorded-at "<UTC 時刻>"` で定義採用の確認対象と指紋を出す。採用計画は試算で、`applicable: false` を確認する。
7. 候補・診断、既存の定義との変化、根拠の確認範囲、公開版、変更前後の意味スナップショット ID、失効する評価の ID と件数、採用計画の指紋を利用者に提示する。試算の指紋から運用上の書き込み承認は作らない。採用の実行には対応する書き込み能力と別承認が必要である。通常の取り込みや既存のグラフの正本を候補生成によって変更することはない。
