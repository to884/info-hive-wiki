# wiki の MCP サーバー

wiki のプラグインは、検索のためのローカルの MCP サーバーを持つ。埋め込みモデルの読み込み、埋め込み、索引の書き込みは、このサーバーだけが行う。wiki の Markdown は書き換えない。

コマンドの `<skill-root>` は、このスキルのディレクトリ（`SKILL.md` のあるディレクトリ）の実際のパスに置き換える。書き方は `SKILL.md` の「スクリプトのパス」にある。

この文書は、サーバーの仕組み、ツール、置き場所、困ったときの確かめ方をまとめる。コマンド（`/wiki:query`、`/wiki:lint`、`/wiki:stats`、`/wiki:graph`、`/wiki:ingest` のグラフの lint）は、まずこのサーバーのツールを使い、使えないときは CLI（`wiki_search.py` など）に戻る。使い分けの規則は `SKILL.md` の「MCP のツールと CLI の使い分け」にある。

## 仕組み

```text
ホスト（Claude Code など）
  └─ 入口（wiki_mcp_launch.py、プラグインの設定で登録。依存を持たない）
        └─ stdio の中継（wiki_mcp_relay.py）
              └─ HTTP（127.0.0.1、トークン付き）
                   wiki の MCP サーバー（wiki_mcp_server.py、1 台に 1 つ）
                     ├─ 埋め込み: cl-nagoya/ruri-v3-130m（ONNX fp32、onnxruntime）
                     ├─ ベクトル索引: usearch（HNSW、f16、コサイン）
                     └─ 語彙検索: Tantivy の BM25（wiki の bigram のトークン）
```

- ホストはセッションごとに入口を起動する。入口は中継の環境を確かめ（壊れていれば入れ直し）、中継を動かす。中継は、動いているサーバーがあればそれを使い、なければ起動する。セッションがいくつあっても、サーバーは 1 つで、モデルも 1 回だけ読み込む。
- サーバーは中継から切り離して起動するので、セッションが終わっても残り、次のセッションが使う。要求がない状態が 15 分続くと、自分で止まる。次の呼び出しで中継が起動し直す。
- サーバーは 127.0.0.1 だけで待ち受ける。起動ごとに作るトークンを Bearer で確かめ、Host ヘッダーが `127.0.0.1:<ポート>` でない要求を断る。
- サーバーの依存（約 1 GB）とモデル（約 530 MB）は、最初に使うときに取得する。最初の呼び出しは数分かかることがある。
- uv が依存を入れている途中でプロセスが止められると（セッションの終わりなど）、uv の環境が作りかけのまま残ることがある。dist-info の `METADATA` が欠けると `uv sync` が失敗し、モジュールの本体だけが欠けると `uv sync` は成功するのに import に失敗する。そのため、次のようにする。
  - 入口は中継の環境を、中継はサーバーの環境を `uv sync --script` で確かめる。
  - 中継とサーバーは、起動の最初（標準入力を読む前）に、各パッケージの dist-info の `RECORD`（入れたファイルと大きさの一覧）と照らして欠けたファイルがないかを確かめ、主な依存を import する。壊れていれば終了コード 75 で止まり、起動した側（入口、中継）が環境を入れ直して、1 回だけ起動し直す。ファイルの大きさは site-packages のディレクトリの一覧（`os.scandir`）から読み、ファイルを 1 つずつ開かない。一覧で決められないファイル（`Scripts/` の実行ファイル、シンボリックリンク、大文字と小文字の違う名前など）と、大きさが `RECORD` と違うファイルだけを 1 つずつ確かめ直す。Windows の一覧の大きさは、同じファイルを別のハードリンクから書き換えると古いまま残ることがあるが、uv は環境のファイルをその場で書き換えないので扱わない。
  - 入れ直しは、スクリプトごとのロック（uv のキャッシュの `info-hive-locks/`）を取ってから行う。ロックを取ったあとでもう一度確かめ、ほかのセッションが先に直していれば入れ直さない。

## ツール

| ツール | 中身 |
| --- | --- |
| `view` | wiki の読み取り先 `read_root` と公開版 ID を返す。ライブの ID は `null` |
| `query` | ハイブリッド検索（BM25 と埋め込みを RRF で融合）。結果の形は `wiki_search.py --json` と同じ |
| `resolve_target` | 指定と作業領域の設定から対象 wiki と raw を決める |
| `get_page` | 1 ページの frontmatter（日本語の別名のキーを英語にそろえたもの）と本文 |
| `list_index` | `index.md` の本文と `indexes/` の一覧。`name` を渡すと `indexes/` のそのファイル |
| `lint` | 構造の lint（`wiki_lint.py --json` と同じ結果）と、オントロジーがあればグラフの lint（`wiki_graph_lint.py --json`）。検査するだけで直さない |
| `stats` | 規模、構成、リンク密度の集計（`wiki_stats.py --json` と同じ結果）と、索引の状態とサーバーの版 |
| `graph` | グラフ（`graph/graph.sqlite`）への問い合わせ（`wiki_graph_query.py --json` と同じ結果）。DB は読み取り専用で開く |
| `semantic_status` | Ossie の公開版、定義、主張数を確認する。登録された原本は開かない |
| `semantic_query` | 指定した公開版の主張 1 件について、採用時とその版の評価、参照可能な根拠を返す |
| `semantic_legacy_claim` | 指定した公開版で旧主張の確定した対応と保留履歴を読み取る |
| `index_chunks` | rag などからチャンクを受け取り、wiki の外の索引に加える |

**拒んだリンクの知らせ（`link_warnings`）。** wiki の記事か記事までの道がリンク（シンボリックリンク、ジャンクション、名前の代理のリパースポイント、ハードリンク）なら、どのツールもその記事を読まない（info-hive-dev の ADR-0029）。`query`、`get_page`、`list_index`、`lint`、`stats`、`graph` の結果には、読まなかったものを `link_warnings`（`{"path", "kind"}` の並び。なければ空）で必ず付ける。`get_page` と `list_index` の `name` で、リンクなので読まない記事を名前で引くと、「見つからない」ではなく「リンクなので読まない」のエラーを返す。

`index_chunks` 以外のツールには、`wiki` に wiki のルートの絶対パスを渡す。渡すのは初期化された wiki（ルートに `SCHEMA.md` がある）のルートである。`SCHEMA.md` のないディレクトリには、どのツールも「初期化された wiki ではない」のエラーを返し、索引も作らない。そのときは CLI でやり直さず、`/wiki:init` を提案する。`lint`、`stats`、`graph` は、同じ名前のスクリプトの関数をサーバーの中で呼ぶ。結果のキーも CLI の `--json` と同じ英語のままである。

### query

| 引数 | 既定 | 説明 |
| --- | --- | --- |
| `query` | （必須） | 検索語。日本語は分かち書きせずに渡す |
| `wiki` | | wiki のルート |
| `top` | 10 | 返す行の数 |
| `type`、`tags`、`since` | | frontmatter の `type`、タグ、更新日（YYYY-MM-DD）で絞り込む |
| `per_page` | 2 | 1 ページから返すセクションの最大数 |
| `wait_for_index` | `false` | 編集用 wiki で進行中の埋め込みを最大 2 秒待つ。完了したら同じ条件で一度だけ再検索し、未完了なら最初の結果を返す |
| `collection`、`query_tokens`、`docs`、`max_distance` | | `index_chunks` で入れたチャンクを検索するとき（下を参照） |

結果の `index` は、索引のセクションの数と埋め込み済みの数を示す。初回や大きな変更の直後は、埋め込みを裏で進めながら答えるので、`state` が `embedding` になり、`warning` に理由が入る。そのあいだも語彙検索は wiki 全体を対象にする。

`get_page` は、返した本文の `query_receipt`（wiki のパス、記事の相対パス、版 ID、本文・解析した frontmatter・記事ファイル全体の SHA-256）も返す。`/wiki:query` の回答案を照合するために使う。記事ファイル全体の指紋で、本文に現れない `graph.node_type` の変更も検出する。

### lint

| 引数 | 既定 | 説明 |
| --- | --- | --- |
| `schema_policy` | 偽 | 真にすると検査する版の `SCHEMA.md` から定型設定を読む。明示引数を優先する |
| `soft_cap`、`hard_cap` | 100、200 | ページの大きさの上限の行数（`--soft-cap`、`--hard-cap`） |
| `soft_char_cap`、`hard_char_cap` | 10000、25000 | 空白を除いた文字数の上限（`--soft-char-cap`、`--hard-char-cap`） |
| `required_fm` | `type`、`title`、`tags`、`created`、`updated` | 必須の frontmatter のフィールドの配列 |
| `suggest_pages`、`suggest_min` | 偽、5 | 多くのページに出てくるのに専用のページがない語を挙げる |
| `allowed_tags` | なし | `SCHEMA.md` の「タグの体系」に並ぶタグの配列（`--allowed-tags`）。渡すと体系にないタグを `unknown_tags` に挙げる。空配列を指定するか、定型規約を含めてタグが未指定なら、`summary.unknown_tags` は `null` になる |
| `graph` | 真 | グラフの lint も行う |

結果の `graph` の `state` は次のどれかになる。

| `state` | 意味 |
| --- | --- |
| `checked` | `findings` に `wiki_graph_lint.py --json` と同じ結果が入る |
| `disabled` | オントロジー（`graph/ontology.yaml`）がない。`message` は CLI の 3 つの入口と同じ文面 |
| `error` | オントロジーを読めない。`message` に理由 |
| `skipped` | `graph` が偽 |

判定モデルを使う検査（`wiki_graph_lint.py --decide`）は含めない。

### stats

結果は `wiki_stats.py --json` と同じ形に、次の 2 つを足したものである。

- `index`: 索引のセクションの数（`sections`）、埋め込み済みの数（`embedded`）、残り（`pending`）、状態（`ready`、裏で埋め込み中の `embedding`、まだ埋め込みを始めていない `pending`）、置き場所（`dir`）、埋め込みモデル（`model`）
- `server`: サーバーのコードの版（`version`）、プロトコルの版、pid

索引をまだ開いていない wiki では、開いて wiki の変更を取り込む。埋め込みは始めない。`query` を呼ぶと始まる。

### graph

| `command` | 要る引数 | 中身 |
| --- | --- | --- |
| `neighbors` | `node` | 1 ホップ先のノード |
| `edges` | `subject`、任意の `predicate` | 主語から出るエッジ |
| `path` | `from_node`、`to_node`、任意の `max_depth`（既定 6） | 有向の最短経路 |
| `facts` | `about` | 出るエッジと入るエッジ |

- ノード ID（`concept:消費税` など）は NFC にそろえてから探す。
- オントロジーがない wiki、`graph.sqlite` がない wiki、見つからないノードはエラーになる。DB は `wiki_graph_extract.py` が作る。このツールは作らない。
- `check_freshness=true` を渡すと、結果の `freshness` は、抽出時の入力と一致する `fresh`、入力が変わった `stale`、照合できない `unverified`、固定公開版の `published` のいずれかである。
- グラフはナビゲーション用の索引である。重要な主張は、エッジの `source` のページで確かめる（`references/graph-workflow.md`）。

### Ossie の主張と根拠を読む

1. `semantic_status(wiki)` で最新の読取可能な公開版を確認する。`release_id` を指定すればその版を確認できる。`ready` の `claim_count` は主張の件数で、0 も有効である。形式1または定義未採用は `unconfigured`、公開版なしは `not_published`、指定版の退役は `retired` を返し、いずれも件数は `null` になる。
2. 互換グラフに載っている主張は、同じ `release_id` で `graph` を呼び、エッジの `metadata_json` を JSON として読んで `claim_id` を得る。互換グラフに投影されない主張は既知の ID で照会する。
3. `semantic_query(wiki, release_id, claim_id)` で、その版に保持された採用時の評価と、その版で選ばれた評価を読む。根拠が変更されたり読めなかったりすると、参照不能の理由を返す。記事を確認する場合は同じ `release_id` を `get_page` に渡す。

旧主張 ID からたどる場合は、`semantic_legacy_claim(wiki, release_id, source_wiki_id, source_release_id, old_claim_id)` を使う。後ろの3項目は移行元の wiki ID・意味版 ID・主張 ID。本文と根拠を読むときは同じ公開版の既存ツールを使う。

- `legacy_claim.confirmed` は新しい `claim_id`、固定の `revision_id` と `fixed_revision_lifecycle`、対応を承認した `decision` を返す。判断は `decision_id` と `disposition` で示す。
- `legacy_claim.holds` は保留判断の `decision`、`reason`、それぞれの `claim_id` と `revision_id` を持つ `candidates` を返す。確定がなく保留があれば保留中。確定がなく保留も空なら、旧主張はあるが対応は未記録。

`wiki` は3つのツールで必須。`release_id` は状態照会で省略でき、主張と旧主張の照会では必須。`release_id` と `semantic_query` の `claim_id` は64桁の小文字の16進数。不正な ID や公開履歴にない公開版 ID はエラーになる。定義を採用した版に指定された主張 ID がなければ `semantic_query` は `ready` と空の `claims` を返す。旧主張が見つからなければ `semantic_legacy_claim` は `ready` と `legacy_claim: null` を返す。

根拠の `readability` が `unavailable` のときは `reason` を確認する。`raw_root_unavailable` は採用時の原本ルートを確認できない場合。`raw_missing`、`raw_unreadable`、`raw_changed` は、順に原本ファイルの消失、読取失敗、指紋の不一致を示す。`article_missing` と `article_changed` は、照会した版に根拠の記事がないか、記事の指紋が異なる場合。`no_adoption` は採用時の評価がない場合を示す。

### index_chunks

rag がチャンクを渡すためのツールである。wiki の Markdown は変えない。索引は collection ごとに分け、wiki の索引とは混ぜない。

| 引数 | 説明 |
| --- | --- |
| `collection` | 索引の名前。英小文字、数字、`_`、`-` の 1〜64 文字 |
| `tokenizer` | 語彙検索のトークンの作り方の名前（例: `sudachi-c-normalized-v1`）。collection を作ったときの値と違えば失敗する |
| `generation` | 世代。整数 |
| `chunks` | 各要素に `id`（collection の中で一意）、`text`、`tokens`（文字列の配列）、`doc`（文書の識別子）、任意の `metadata`、任意の `vector` か `vector_b64`（ruri-v3-130m の 512 次元。リトルエンディアンの float32 を base64 にしたもの） |
| `delete_docs` | 丸ごと消す文書の識別子 |
| `reset` | 真なら collection を作り直す（`tokenizer` を変えるとき） |

- 語彙検索のトークンは呼び出し側が作る。サーバーは分かち書きの辞書を持たない。検索するときも、`query` に同じ作り方の `query_tokens` を渡す。
- ベクトルがないチャンクは、サーバーが「検索文書: 」の接頭辞を付けて埋め込む。
- 渡したチャンクの `doc` ごとに、`generation` より古い世代の行を消す。同じ `id` を渡すと置き換える。
- 1 回の要求の本文は 64 MiB まで。ベクトルつきなら 1,000〜2,000 件ずつに分けて渡す。
- 同じ `id` と `generation` で渡し直しても結果は変わらない。中継は、サーバーが呼び出しの途中で止まると、つなぎ直して同じ呼び出しを 1 回だけやり直す。

## 置き場所

| OS | 場所 |
| --- | --- |
| Windows | `%LOCALAPPDATA%\info-hive\` |
| macOS、Linux | `$XDG_DATA_HOME/info-hive/`（未設定なら `~/.local/share/info-hive/`） |

その下に次を置く。

- `server.json`: 動いているサーバーのポート、トークン、pid、コードの版。中継だけが読む。
- `index/<wiki のハッシュ>/`: wiki ごとの索引。wiki のルートの絶対パスから作る。ユーザースコープとプロジェクトスコープの wiki は別の索引になる。wiki の中の `.wiki-cache/` には置かない。
- `index/collections/<名前>/`: `index_chunks` の索引
- `models/`: 埋め込みモデルのファイル（固定の revision から取得し、sha256 を確かめる）
- `logs/server.log`: サーバーのログ

索引はいつ消してもよい。次に使うときに作り直す（wiki の再埋め込みは、大きな wiki では時間がかかる）。

## 環境変数

| 変数 | 説明 |
| --- | --- |
| `INFO_HIVE_DATA_DIR` | 置き場所を変える（検証用） |
| `INFO_HIVE_MCP_IDLE_SECONDS` | 要求がなくなってから止まるまでの秒数（既定 900） |
| `INFO_HIVE_EMBED_THREADS` | 埋め込みに使うスレッドの数（既定は onnxruntime の既定で、全コア） |

## MCP が使えないとき

サーバーの依存を取得できない、uv がない、などで MCP が使えないときは、今の CLI がそのまま使える。

```bash
uv run --script "<skill-root>/scripts/wiki_search.py" "<検索語>" --wiki "<WIKI_ROOT>" --json
python "<skill-root>/scripts/wiki_search.py" "<検索語>" --wiki "<WIKI_ROOT>" --json --no-embed
```

CLI の埋め込み検索は、MCP のサーバーとは別のモデル（multilingual-e5-small）と別の索引（wiki の `.wiki-cache/`）を使う。

## 困ったとき

- サーバーが起動しない: `logs/server.log` を見る。`uv run --script "<skill-root>/scripts/wiki_mcp_launch.py" --ensure` を実行すると、サーバーを確かめ（なければ起動し）、トークンを除いた `server.json` の中身を表示する。
- 社内ネットワークで起動しない（`logs/launch.log` か uv の出力に `invalid peer certificate` や `UnknownIssuer` がある）: TLS を検査するプロキシの CA を uv が信頼していない。入口と中継は `UV_SYSTEM_CERTS=true`（古い uv では `UV_NATIVE_TLS=true`）で 1 回だけやり直すが、CLI の `uv run --script` はやり直さない。ユーザーに、環境変数 `UV_SYSTEM_CERTS=true` か、uv の `uv.toml` の `system-certs = true` を設定してもらい、ホストを起動し直す。Windows での設定は[組織の証明書を使う手順](#windows-で組織の証明書を使う)を参照。その場で CLI を動かすときは、`uv run --system-certs --script ...` のように `--system-certs`（古い uv では `--native-tls`）を付ける。
- wiki 0.46.5 以前で「接続済み」と表示されてもツールが出ず、`tools/list` が `127.0.0.1` 宛の HTTP 403 で失敗する場合は、プロキシの除外設定を確かめる。ホストが中継に渡す `NO_PROXY` と `no_proxy` に `127.0.0.1,localhost` を追加し、ホストを起動し直す。修正版の中継はローカルサーバーに直接接続する。
- プラグインを更新した: 中継は `server.json` のコードの版を見て、古いサーバーを止めて起動し直す。
- 「初期化された wiki ではない」のエラーになる: `wiki` に渡したディレクトリに `SCHEMA.md` がない。wiki の場所が正しいかを確かめ、正しければ `/wiki:init` で初期化する。CLI も同じ判定で止まる。
- uv の環境が壊れた（`Failed to read metadata from installed package` のような uv のエラーが出る）: 次の 2 つを実行して入れ直す。入口とサーバーは、起動のたびに同じことを自動で試す。

  ```bash
  uv sync --reinstall --script "<skill-root>/scripts/wiki_mcp_relay.py"
  uv sync --reinstall --script "<skill-root>/scripts/wiki_mcp_server.py"
  ```

- 直したのにツールが出ない: Claude Code は、接続に失敗した MCP のサーバーを覚えていて、しばらく起動しないことがある（`~/.claude/mcp-needs-auth-cache.json` に `plugin:wiki:wiki` が入る）。`/mcp` で wiki のサーバーをつなぎ直す。
- Claude Code と Codex に `wiki@info-hive` プラグインを導入すると、MCP サーバー `wiki` が自動登録される。
- スキル単体など、MCP を自動登録しない導入方法で MCP を使う場合は、ホストの MCP 設定に `uv run --script "<skill-root>/scripts/wiki_mcp_launch.py"` を stdio のサーバーとして登録する。`<skill-root>` は `SKILL.md` があるディレクトリの絶対パスに置き換える。

### 埋め込みモデルの取得で証明書エラーが出る

`stats` の `index.model.error` と `logs/server.log` を確認する。MCP サーバーが Hub に HTTPS で接続するときは OS の証明書ストアを使う。`SSL_CERT_FILE` または `SSL_CERT_DIR` を指定した場合は、モデル本体も Hub の HTTPS 経路で取得し、指定された CA で検証する。`UV_SYSTEM_CERTS` は uv が依存パッケージを取得するときの設定である。

組織の CA が OS の証明書ストアに登録されているかを管理者に確認する。CA バンドルを指定する場合は、ホストの環境変数 `SSL_CERT_FILE` に PEM ファイルのパスを設定する。Ubuntu で組織の CA をシステムのバンドルに追加済みなら、`/etc/ssl/certs/ca-certificates.crt` を指定できる。

設定を反映するには、wiki の MCP を使うホストをすべて終了する。要求も処理もない状態が既定で 900 秒続くと、既存のサーバーが停止する。停止後にホストを開き直し、`stats` の `server.pid` が変わったことを確認する。

ツール一覧の `tools/list` が `127.0.0.1` 宛の HTTP 403 で失敗する場合は、[Issue #81 の `NO_PROXY` の案内](https://github.com/to884/info-hive-wiki/issues/81)を参照する。

ネットワークから取得できない環境では、同じ版の wiki が取得・検証済みの `models/ruri-v3-130m-onnx-cbd305d/` を、MCP サーバーのデータの置き場所にコピーできる。個別に配置する場合、取得元の revision、相対パス、SHA-256 は `scripts/wiki_index.py` の `MODEL["files"]` にある。サーバーはすべてのファイルを SHA-256 で照合したあとに `verified.json` を作る。

### Windows で組織の証明書を使う

組織の CA 証明書が Windows の証明書ストアにあることを管理者に確認する。PowerShell で `uv sync --help | Select-String "UV_SYSTEM_CERTS"` を実行し、使っている uv がこの変数に対応することを確かめる。対応していれば、ユーザー環境変数を設定する。

```powershell
[Environment]::SetEnvironmentVariable('UV_SYSTEM_CERTS', 'true', 'User')
```

ホストを終了して起動し直す。新しく開いた PowerShell で `$env:UV_SYSTEM_CERTS` が `true` と表示されることを確認する。
