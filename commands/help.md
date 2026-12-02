---
description: wiki プラグインのコマンドの一覧か、1 つのコマンドの詳しいヘルプを表示する。
argument-hint: "[command]"
argument-description: "コマンド名を `/wiki:` を付けずに書く（`query`）と、そのコマンドの書式、説明、引数、使用例を詳しく表示する。付けなければ、すべてのコマンドの一覧を表示する。"
---

引数: $ARGUMENTS

引数がある場合は、その値を OS の一時領域に新規の UTF-8 ファイルに書き込みツールで保存する。利用者の文字列をシェルのコマンド行に入れない。次のスクリプトにファイルのパスだけを渡す。引数がなければ `--command-file` ごと省く。

```text
python "${CLAUDE_PLUGIN_ROOT}/skills/info-hive/scripts/wiki_help.py" "${CLAUDE_PLUGIN_ROOT}" --command-file "<一時ファイル>"
```

空白やコマンド名の接頭辞の処理は Python が行う。実行後に作成した一時ファイルを片付ける。

標準出力の Markdown をそのまま応答に示す。失敗したときは標準エラーの理由と、スクリプトが返したコマンド名の一覧を示す。
