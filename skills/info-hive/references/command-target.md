# コマンドの対象 wiki と raw を決める

書き方は `SKILL.md` の「スクリプトのパス」にある。

利用者の明示指定、最も近いプロジェクトの指示、グローバルな指示から、実際に指定されたパスだけを拾う。
利用者が相対パスを指定した場合は、その指定の作業ディレクトリを基準にする。指示に相対パスがある場合は、その指示が基準を定めていればそれを使い、なければ指示ファイルの親ディレクトリを基準に絶対パスにする。wiki がユーザースコープだと明示されていれば `scope: user`、プロジェクトの wiki と明示されていれば `scope: project` を付ける。記述の置き場所やパス名からスコープを推測しない。

wiki の MCP ツール `resolve_target` に、現在のプロジェクトルートの絶対パスを `start`、次の形でそろえた候補を `candidates` として渡す。ない指定は省く。

```json
{
  "explicit": {"wiki": "<利用者が明示した wiki の絶対パス>"},
  "project": {"wiki": "<プロジェクトの指示の wiki>", "raw": "<同じ wiki の raw>", "scope": "project"},
  "global": {"wiki": "<グローバルな指示の wiki>", "raw": "<同じ wiki の raw>", "scope": "user"}
}
```

MCP ツールが使えない場合は候補を OS の一時領域に、書き込みツールで UTF-8 の JSON として保存する。CLI に値を展開せず、次の形でファイルのパスを渡す。候補がなければ `--target-file` は省ける。

```text
python "<skill-root>/scripts/wiki_workspace.py" --resolve --start "<プロジェクトルートの絶対パス>" --target-file "<候補のファイル>"
```

Python は明示、プロジェクト、グローバル、作業領域、既定の順に wiki を決める。raw は利用者が明示したもの、同じ wiki に対応する指定、同じ wiki を指す作業領域から決める。作業領域の設定がなければ、既定のプロジェクト wiki に対応する raw は同じプロジェクトの `raw/` とする。ユーザー用の作業領域（`INFO_HIVE_HOME` または `~/info-hive`）の wiki と一致した場合は、そこに対応する raw を使う。設定が読めない場合は、同じ場所の既定値で補わない。過去に原本を保存した根の記録は lint で使う。書き出し元をプロジェクトに限定する場合は MCP に `project_only=true`、CLI に `--project-only` を足す。
raw を必要とする操作では MCP に `require_raw=true`、CLI に `--require-raw` を足す。`needs_raw` なら、選んだ wiki に対応する raw の明示指定を得て同じ手順をやり直す。
`ready` の `wiki`、`raw`、`scope` を後続の操作に使う。`warnings` があれば表示する。`uninitialized` なら `message` と `init_command` を示す。スコープが不明で `init_command` がなければ利用者にスコープを確認する。`unverified` やエラーの場合も理由を示す。判断できないときに別の wiki へ切り替えない。一時ファイルは使い終わったら片付ける。
