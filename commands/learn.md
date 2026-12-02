---
description: 検証済みのタスクの経験を記録し、再利用できる教訓として wiki にまとめる。
argument-hint: "<タスクの成果物、または経験の記録>"
argument-description: "記録するタスクの成果物、または経験の記録（何をして、何が起きたか）。"
---

`info-hive` スキルを使い、`references/evolution-workflow.md` を読むこと。

入力: $ARGUMENTS

`skills/info-hive/references/command-target.md` を読み、`resolve_target` または CLI の `--resolve` で対応する `<WIKI_ROOT>` と `<RAW_ROOT>` を決める。未初期化または確認不能と返った場合は、診断を示して止まる。 raw が必須の操作として選択し、`needs_raw` の場合は対応する場所の明示指定を確認する。

共通の書く段の「読む版を固定する」に従う。規約、索引、記事、グラフの定義を `read_root` から読み、MCP または CLI の読み取りにも同じ `release_id` を渡す。 最初に SCHEMA.md と関連する索引を読む。エージェントの自己評価だけに頼らず、タスクで実際に行った操作と検証の成果物を確かめる。成功や失敗は `wiki_evolve.py --wiki "<WIKI_ROOT>" capture --raw "<RAW_ROOT>" --record <記録>` で記録し（`--wiki` の wiki が初期化されていなければ、何も書かずに止まる）、出力の JSON を OS の一時ファイルに保存する。共通の書く段の `begin` で計画を作り、`wiki_apply.py new-experience --apply-dir "<D>" --capture-file "<一時ファイル>" --title "<経験の題名>"` を呼ぶ。Python がこの計画の raw の版を照合してソース下書きを用意する。返った下書きに根拠と結果を記し、一時ファイルを片付ける。次に、根拠にリンクしたコンセプトのパターンにまとめる。観測した事実と、原因についての仮説は分けて書く。適用できる範囲、モデルとツールのバージョン、反例を記録し、通常のリンクを下書きに付ける。`skills/info-hive/references/write-workflow.md` の手順で、ソースとパターンのページを同じ計画に載せる。`wiki_apply.py prepare-learn --apply-dir "<D>" --title "<経験の題名>" --summary "<新規ページの相対パス>" "<1 行の要約>" --json` に新規ページすべての `--summary` を渡す。既定の索引と経験のログを登録した差分が返る。独自の索引で登録先が決まらない場合は、共通の書く段の `index-add` と `log-entry --op learn` で明示する。差分の承認を得て適用する。公開版では、パターンを調べた `release_id` を `begin` に渡す。既存のパターンがあればそれを使い、重複したパターンを作らない。ない経験をでっち上げたり、モデルの非公開の推論を収集したりしてはならない。記録の作業の一部として、スキルを変更したり、費用のかかる評価を始めたりしてはならない。保存した証拠、得られた教訓、解決していない不確かな点を報告する。
