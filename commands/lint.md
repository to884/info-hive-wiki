---
description: LLM Wiki の構造と内容の両面で健全性をチェックする。
argument-hint: "[--suggest-pages]"
argument-description: "`--suggest-pages` を付けると、独立したページにすべきコンセプトの候補も挙げる。"
---

`info-hive` スキルの lint ワークフローに従い、wiki に lint をかける。

引数（あれば）: $ARGUMENTS

0. `skills/info-hive/references/command-target.md` を読み、`resolve_target` または CLI の `--resolve` で対応する `<WIKI_ROOT>` と `<RAW_ROOT>` を決める。未初期化または確認不能と返った場合は、診断を示して止まる。
   lint は、分かった現在の raw の根と、wiki に記録された過去の根を使う。raw が null なら個別の `raw_root` は省く。
1. 共通の書く段の `view` で読む版を固定し、その `read_root` の規約を読む。公開版では以後の検査と書く計画に同じ `release_id` を渡し、ライブの `raw_root` は指定しない。
2. 構造の lint をかける。MCP のツールと CLI の使い分けは、`info-hive` スキルの「MCP のツールと CLI の使い分け」に従う。wiki の MCP サーバーのツール `lint` が使える場合は、`wiki=<WIKI_ROOT の絶対パス>` と `schema_policy=true` を渡す。ライブで raw の根が分かっていれば `raw_root=<RAW_ROOT の絶対パス>` も渡す（ツール名は接続に表示されたもの。Claude Code では `mcp__plugin_wiki_wiki__lint`）。ユーザーが求めた場合は `suggest_pages=true` を渡す。既定の書式の上限・必須欄・タグは Python が検査対象の版の規約から読む。利用者が明示した引数を優先し、`policy_warnings` があれば示す。 ツールが使えない場合は、`python "${CLAUDE_PLUGIN_ROOT}/skills/info-hive/scripts/wiki_lint.py" "<WIKI_ROOT>" --raw-root "<RAW_ROOT>" --schema-policy` を実行する。raw の根が不明なら `--raw-root` は省く（`--suggest-pages`、`--soft-cap`、`--allowed-tags`（カンマ区切り）などの同じ意味の引数がある）。この検査は、孤立ページ、リンク切れの wikilink、大きすぎるページ（空白を除いて 10,000 文字か 100 行を超えると警告、25,000 文字か 200 行を超えると要分割）、frontmatter の欠落、更新の止まったページ、重複したスラッグ、大文字と小文字だけが違うページかディレクトリ（`case_only_duplicates`）、参照先のない画像（`missing_assets`）を検出する。コードブロックとインラインのコードの中の `[[...]]` は、リンクとして数えない。索引（`index.md` と `indexes/`）の見出しとそこに並ぶページの `type` の食い違い（`index_type_mismatch`）、ないページや source でないページを指す `sources:`（`unresolved_sources`）、原本のない source ページの `raw:`（`missing_raw`）、タグの体系にないタグ（`unknown_tags`）、YouTube の動画のソースの字幕の訂正と留保の印、定義、`confidence` の食い違い（`caption_corrections`）、記事か記事までの道のリンク（`links`。シンボリックリンク、ジャンクション、名前の代理のリパースポイント、ハードリンク。調べられなかったものは `links_unchecked`）も検出する。`links` は直さない。プラグインはリンクを置き換えず、警告として利用者に伝える（info-hive-dev の ADR-0029）。直し方の目安は `skills/info-hive/references/lint-workflow.md` の「記事のリンクの直し方」にある。ページの大きさには、コードフェンス（mermaid の図を含む）の中身と画像だけの行を数えない。日本語で書いた wiki に特有の誤りとして、frontmatter の全角の「：」、「、」で区切ったリスト、英語と日本語の別名の重複、`YYYY-MM-DD` でない日付、wikilink の中の全角の「｜」と「＃」、二重引用符で囲まれていない文字列の値も指摘する。
2a. raw のリンクも `links` に出る（`scope: "raw"`、`source`、`raw` と、拒んだ場所・種類）。`raw_ambiguous` は候補を利用者に示し、自動で選ばない。`raw_unknown`、`raw_outside`（隠し項目など記事の対象外）、`links_unchecked`、`raw_paths_unchecked` があれば、確かめられなかった範囲も伝える。`raw_version_unverified` は raw_sha256 がないか数・形が合わず、版を確かめていないもの。リンクや曖昧な raw: は置き換えず、これらを根拠にした修正も自動で行わない。
2b. グラフの lint の結果も見る。ツールの `lint` は、`<WIKI_ROOT>/graph/ontology.yaml` があれば、グラフの lint の結果を `graph.findings` に入れて返す（`graph.state` が `checked`）。`disabled` はオントロジーがない wiki、`error` はオントロジーを読めないことを表す。CLI を使った場合と、判定レイヤーの `--decide` が要る場合は、オントロジーがあれば `uv run --script "${CLAUDE_PLUGIN_ROOT}/skills/info-hive/scripts/wiki_graph_lint.py" "<WIKI_ROOT>"` も実行する。型付きエッジの検出結果（未知の述語、証拠の欠落、リンク切れの目的語の参照、エイリアスの衝突、読めなかった `graph:` と欄）も、構造の検出結果と同じように仕分ける。つまり、修正案を示し、黙って適用しない。承認された修正を適用したら、`uv run --script "${CLAUDE_PLUGIN_ROOT}/skills/info-hive/scripts/wiki_graph_extract.py" "<WIKI_ROOT>"` の実行を提案する。
3. 構造の検出結果をユーザーと一緒に1件ずつ確認し、それぞれに修正案を示す。黙って修正を適用してはならない。1件ずつ、またはまとめての承認を待つ。
4. 内容の確認を行う。最近更新されたページと、もっとも多くリンクされているハブページを読む（ツールの `stats` の `most_linked` に上位 10 件がある。ツールが使えなければ `python "${CLAUDE_PLUGIN_ROOT}/skills/info-hive/scripts/wiki_search.py" "" --wiki "<WIKI_ROOT>" --top-linked 10` で見つけられる）。古いページとの矛盾、張られていない相互参照、多くのページで言及されているのに専用のページがないコンセプトを探す。後から決まったことと未決の記述の照合は、`skills/info-hive/references/lint-workflow.md` の「未決の記述を後続の根拠と照らす」に従う。
5. 足りていない点を挙げる。ユーザーが関心を示したのにまだ取り込んでいないトピックや、新しいソースによってすでに古くなった主張がこれに当たる。
6. `skills/info-hive/references/write-workflow.md` の計画に修正と索引の変更を用意する。同じ計画の `wiki_apply.py log-lint --apply-dir "<D>"` に、取り込む構造の修正、内容の修正、不足の提案の識別子をそれぞれ `--structural`、`--content`、`--missing` で繰り返し渡す。Python が同じ分類の重複を除いて数え、ログ行を登録する。ページとログを含む差分を示し、その指紋に対する承認を得て適用する。
7. lint のレポートが長すぎて、ユーザーが無理なく仕分けられない場合は、lint の頻度が合っていない（もっと頻繁にかけるべき）か、スキーマを見直す必要があるという兆候である。そのことをユーザーに指摘する。

`overview_stale` と `overview_problems` も構造の所見として示す。古い概要は `/wiki:overview <ページ> --refresh`、元ページのある壊れた概要は作り直しか `--remove <ページ>` を案内する。元ページのない概要は、`orphan_id` を確認し、`references/lint-workflow.md` の手順で `remove --orphan` を使う。読み取りの問題と `null`（検査していない）を問題なしと扱わず、黙って修正しない。

ユーザーが任意の判定レイヤーを有効にしている場合は、`wiki_graph_lint.py` に `--decide` を付ける。`wiki_decide.py contradictions` も提案する。詳しくは `skills/info-hive/references/decision-models.md` を参照。

raw の診断では、 `mismatches` はファイルがあるが版・身元が違う候補と理由、`scope_unverified` は raw の根が分からず外の原本と扱った分類の未確認を表す。`links_wiki` / `links_raw` と `links_unchecked_wiki` / `links_unchecked_raw` は側ごとの件数で、未検査の側は null である。`links` と `links_unchecked` は報告した全件数。指定した根と記録された根の外にある rag の原本は外の原本として扱う。過去の根の記録を読めなかった場合は `links_unchecked` に理由が出る。
