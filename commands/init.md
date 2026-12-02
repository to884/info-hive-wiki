---
description: ユーザースコープの LLM Wiki、またはこのプロジェクトの LLM Wiki を初期化する。
argument-hint: "[--user] [--wiki-dir <name>] [--raw-dir <name>]"
argument-description: "`--user` を付けると `~/info-hive/wiki/` と `~/info-hive/raw/` にユーザースコープの wiki を作り、付けなければ現在のプロジェクトの `wiki/` と `raw/` に作る。`--wiki-dir` と `--raw-dir` で、それぞれのディレクトリ名を変えられる。"
---

新しい LLM Wiki を初期化する。`info-hive` スキルを使う。

引数（あれば）: $ARGUMENTS

`--global` は `--user` に改名して受け付けなくなったので、`--global` が渡されたら何も実行せず、`--user` を使うように伝えて止める。

1. `skills/info-hive/references/retrieval-setup.md` を開き、そこにあるセットアップの質問を1回のやり取りでまとめて聞く。質問するのは、ユーザースコープとプロジェクトのどちらにするか、wiki と raw のパス、モデルキャッシュの場所、グラフを使うか、エージェントのメモリとの連携の5点である。`--user` が指定されていれば、ユーザーが別のパスを指定しない限り、`~/info-hive/wiki/` と `~/info-hive/raw/` を選んだものとして扱う。候補の基準ディレクトリ、必要なら `--wiki-dir` と `--raw-dir` を `python "${CLAUDE_PLUGIN_ROOT}/skills/info-hive/scripts/init_wiki.py" "<BASE_DIR>" --check-target` に渡し、初期化先を事前確認する。`needs_confirmation` なら既存のファイルがあるので、その場所を使うか別名にするか確認する。候補が途中で変わったら新しい場所を確認する。`error` なら理由を示し、パスを確認する。
2. 初期化では、`uv` を通じてローカルの実行環境一式をインストールし、動作を確認することを説明する。対象は、バージョンを固定した FastEmbed、sqlite-vec、PyYAML、`intfloat/multilingual-e5-small` モデル（約 0.25 GB）、パースキャッシュ、既存の全セクションのベクトルである。API キー、プロバイダーへの同意、クエリごとの料金は不要で、wiki やクエリのテキストを外部に送ることもない。
3. ユーザーが答えたら、選んだ場所に対して初期化スクリプトを実行する。プロジェクトの wiki では `python "${CLAUDE_PLUGIN_ROOT}/skills/info-hive/scripts/init_wiki.py" "<absolute-project-root>"` を使う。ユーザースコープの標準の構成では `python "${CLAUDE_PLUGIN_ROOT}/skills/info-hive/scripts/init_wiki.py" "<absolute-home-directory>/info-hive"` を使う（`~/info-hive/` がなければスクリプトが作り、その下に `wiki/` と `raw/` ができる）。プラグインのディレクトリに対して実行してはならない。実行環境の JSON が `"status": "ready"` を示していない限り、セットアップの完了を報告してはならない。
   初期化では、基準のディレクトリに `.gitignore` がなければ作り、すでにあれば不足する規則を末尾に追記する。同じ規則に `!` を付けて除外を解除している場合は、その例外を優先する。基準のディレクトリ配下にある OS の管理ファイルと raw のロックファイルを除外する規則が入る。
4. 生成された `SCHEMA.md` の内容をユーザーと一緒に確認し、場所を記したブロックを選んだパスに設定する。ページの種類、タグ、ワークフローの規約をカスタマイズしたいかをユーザーに聞く。
5. `references/agent-memory-integration.md` に従い、構成に合ったエージェントのメモリとの連携を提案する。ユーザースコープの wiki なら、ユーザーレベルの固定パスを使ってグローバルな指示に書き、プロジェクトの wiki なら、相対パスを使ってプロジェクトの指示に書く。追加する内容をそのまま示し、追記するか、新しく作るか、見送るかを聞く。承認なしに書き込んではならない。
6. この時点ではまだソースを取り込まない。このコマンドの役目は、ユーザーが内容を理解したうえでセットアップを終えることだけである。
