#!/usr/bin/env python3
"""
init_wiki.py — 指定したファイルシステム上の場所に LLM Wiki を初期化、またはアップグレードする。

通常の初期化では、ディレクトリ構成を作り、基準のディレクトリの .gitignore を作成するか、不足する規則を追記する。
wiki には SCHEMA.md、index.md、log.md、ページのテンプレート、任意のグラフ層
（graph/ontology.yaml、graph/README.md、graph/.gitignore）のテンプレートを置く。
冪等なので、再実行しても既存のファイルは上書きしない。
どちらのモードでも、そのあと `uv` を通じて、バージョンを固定したローカルの実行環境、
モデルのキャッシュ、パースキャッシュ、現在の wiki の全セクションのベクトルをインストールし、検証する。

`--upgrade` モードは、古いバージョンのプラグインで初期化した wiki 向けである。
同じく冪等にファイルを作成したあと、既存の SCHEMA.md に新しいバージョンで加わった
セクションがあるかを調べ、手作業でマージすべき内容をわかりやすく表示する。
SCHEMA.md は決して上書きしない。スキーマはユーザーと一緒に改訂していくものだからである。

使い方:
    python init_wiki.py <base-dir> [--wiki-dir wiki] [--raw-dir raw] [--upgrade]

<base-dir> がまだなく、その親のディレクトリがあれば、初期化では <base-dir> を作る（~/info-hive の初回など）。
親もないときは、パスの誤りとみなして止める。アップグレードでは <base-dir> と、初期化された wiki
（<base-dir>/<wiki-dir>/SCHEMA.md がある）が必要である。なければ、何も作らずに止める（ADR-0019）。

例:
    python init_wiki.py .
    python init_wiki.py . --upgrade
    python init_wiki.py ~/info-hive
    python init_wiki.py ~/research --wiki-dir kb --raw-dir sources
"""

import argparse
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from datetime import date
from collections.abc import Iterable

# スクリプトとして実行したときも、テストから importlib で読み込んだときも、
# 同じディレクトリの wiki_text を import できるようにする。
sys.path.insert(0, str(Path(__file__).resolve().parent))
from wiki_text import display_width, ljust_display, localize_argparse  # noqa: E402
import wiki_initialized  # noqa: E402
from wiki_fsguard import WriteGuard  # noqa: E402
from wiki_pages import absolute_user_path, level_two_sections  # noqa: E402
from wiki_raw_roots import RECORDS, raw_root_pair, register_upgrade_roots  # noqa: E402


SKILL_ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = SKILL_ROOT / "assets"


SUBDIRS = ["sources", "entities", "concepts", "synthesis", "graph", "assets"]

# --upgrade が、特定のプラグインのバージョンで加わった SCHEMA.md のセクションを
# 検出するためのマーカー。各項目は (heading_marker, version_label,
# template_anchor, blurb) である。marker と anchor はテンプレートの英語の見出しや行と一致させるので訳さない。
# label は利用者に見せる説明なので日本語で書く。
SCHEMA_SECTION_MARKERS = [
    {
        "marker": "## Claim destinations",
        "version": "0.8.0",
        "anchor": "## Claim destinations",
        "label": "ソースの要約ページの「取り込んだ内容と載せたページ」の表",
    },
    {
        "marker": "## Skill evolution",
        "version": "3.2.0",
        "anchor": "## Skill evolution",
        "label": "任意の経験の記録と、テストで確かめるスキルの改良",
    },
    {
        "marker": "## Optional graph metadata",
        "version": "0.3.0",
        "anchor": "## Optional graph metadata",
        "label": "任意のグラフのメタデータ（frontmatter の graph: キー）",
    },
    {
        "marker": "## Graph layer",
        "version": "0.3.0",
        "anchor": "## Graph layer",
        "label": "グラフ層（正本と生成物の扱いの方針）",
    },
    {
        "marker": "Graph lint + extract",
        "version": "0.3.0",
        "anchor": "- Graph lint + extract:",
        "label": "グラフの lint と抽出の頻度（lint の頻度の節）",
    },
    {
        "marker": "## Retrieval",
        "version": "2.0.0",
        "anchor": "## Retrieval",
        "label": "検索（セクション検索とキャッシュ）",
    },
    {
        "marker": "- Semantic backend: local FastEmbed + sqlite-vec",
        "version": "3.0.0",
        "anchor": "- Semantic backend: local FastEmbed + sqlite-vec",
        "label": "ローカルの埋め込み検索（FastEmbed と sqlite-vec）",
    },
    {
        "marker": "## Page overviews",
        "version": "0.32.0",
        "anchor": "## Page overviews",
        "label": "ページの概要（検索とグラフに含めないサイドカー）",
    },
]


def copy_template(src: Path, dst: Path, substitutions: dict | None = None, *,
                  guard: WriteGuard | None = None) -> bool:
    """テンプレートのファイルを dst にコピーする。ファイルを作成したら True、すでにあれば False を返す。"""
    exists = guard.file_info(dst) is not None if guard is not None else dst.exists()
    if exists:
        return False
    text = src.read_text(encoding="utf-8")
    if substitutions:
        for key, value in substitutions.items():
            text = text.replace(key, value)
    if guard is None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(text, encoding="utf-8")
    else:
        guard.ensure_directory(dst.parent)
        try:
            guard.write_bytes(dst, text.encode("utf-8"))
        except FileExistsError:
            return False  # 並行した初期化で書かれたものを残す
    return True


def update_base_gitignore(base: Path) -> str:
    """基準の .gitignore を作るか、不足する規則を末尾に追記する。"""
    path = base / ".gitignore"
    template = (TEMPLATES / "base_gitignore.template").read_text(encoding="utf-8").encode("utf-8")
    guard = WriteGuard(base)
    created = guard.file_info(path) is None

    def missing_rules(current: bytes) -> list[bytes]:
        # ひな形と同じ規則の否定形があれば、その例外も利用者の設定として扱う。
        rules = {
            line.rstrip(b" ").removeprefix(b"!")
            for line in current.removeprefix(b"\xef\xbb\xbf").splitlines()
        }
        return [line for line in template.splitlines() if line and not line.startswith(b"#") and line not in rules]

    # 同時に実行した init が、どちらも同じ規則を追記しないよう、同じハンドルで読むところから末尾に書くところまでロックする。
    try:
        with guard.hold_lock(path, timeout=5) as fd, os.fdopen(fd, "r+b", closefd=False) as handle:
            current = handle.read()
            missing = missing_rules(current)
            if not missing:
                return "skipped"
            if current:
                newline = b"\r\n" if b"\r\n" in current else b"\n"
                separator = newline if current.endswith(b"\n") else newline * 2
                addition = separator + newline.join([b"# info-hive", *missing, b""])
            else:
                addition = template
            guard.check_lock_file(path, fd)
            if handle.seek(0, os.SEEK_END) != len(current):
                raise OSError("追記前に .gitignore の大きさが変わった")
            handle.write(addition)
    except PermissionError:
        # 読み取り専用でも、規則がそろっていれば追記は不要である。
        existing = guard.read_bytes(path)
        if existing is not None and not missing_rules(existing):
            return "skipped"
        raise
    return "created" if created and not current else "appended"


def detect_schema_gaps(schema_path: Path) -> "list[dict] | None":
    """SCHEMA_SECTION_MARKERS のうち、ユーザーの SCHEMA.md にない項目を返す。調べられなかったら None。

    SCHEMA.md は記事なので、リンクなら読まない（info-hive-dev の ADR-0029）。リンクのときと、リンクかを調べられない
    ときは、理由を標準エラーに出して None を返す（空の並びは「不足なし」なので返さない）。
    """
    import wiki_links
    state, kind = wiki_links.is_link(schema_path)
    if state == "absent":
        return []
    if state != "ok" or kind is not None:
        reason = f"リンクなので読まない（{kind}）" if kind is not None else "調べられない"
        print(f"{schema_path.name} は{reason}。スキーマの不足は調べていない", file=sys.stderr)
        return None
    text = schema_path.read_text(encoding="utf-8-sig")

    def marker_present(marker: str) -> bool:
        if marker.startswith("## "):
            return any(line.strip() == marker for line in text.splitlines())
        return marker in text

    return [entry for entry in SCHEMA_SECTION_MARKERS if not marker_present(entry["marker"])]


def schema_upgrade_plan(guard, selected):
    from wiki_apply import digest, encoded
    from wiki_live_apply import diff_text

    before = guard.read_bytes(guard.root / "SCHEMA.md")
    if before is None:
        raise ValueError("初期化された wiki ではありません。SCHEMA.md がありません")
    current_text = before.decode("utf-8-sig")
    current = level_two_sections(current_text)
    template = level_two_sections((TEMPLATES / "SCHEMA.md.template").read_text(encoding="utf-8-sig"))
    candidates = {}
    manual = []
    for entry in SCHEMA_SECTION_MARKERS:
        marker, anchor = entry["marker"], entry["anchor"]
        if marker.startswith("## "):
            if marker in current:
                continue
            if len(template.get(anchor, [])) == 1:
                candidates[marker] = template[anchor][0]
            else:
                manual.append(entry["label"])
        elif marker not in current_text and not any(marker in part for part in candidates.values()):
            manual.append(entry["label"])
    if len(selected) != len(set(selected)) or set(selected) - candidates.keys():
        raise ValueError("不足している標準セクションの見出しを 1 回ずつ指定してください")
    appended = {name: block for name, block in candidates.items() if not selected or name in selected}
    after = before
    if appended:
        newline = "\r\n" if "\r\n" in current_text else "\n"
        extra = (newline if current_text.endswith(newline) else newline * 2) if current_text else ""
        insertion = (newline * 2).join(block.replace("\n", newline) for block in appended.values())
        after += (extra + insertion + newline).encode("utf-8")
        if appended.keys() - level_two_sections(after.decode("utf-8-sig")).keys():
            raise ValueError("既存の SCHEMA.md の末尾に標準セクションを追加できません。Markdown の構造を確認してください")
    result = {
        "candidates": list(candidates), "manual": manual,
        "diff": diff_text({"SCHEMA.md": (before, after)}) if before != after else "",
        "plan_sha256": digest(encoded([str(guard.root), digest(before), digest(after)])),
    }
    return before, after, result


def schema_upgrade(wiki, *, selected=(), expected=None):
    from wiki_apply import archived_root
    from wiki_live_apply import live_mode, with_gate

    guard = WriteGuard(wiki)
    if archived_root(guard.root):
        raise ValueError("公開版の保存先は直接変更できません")
    live_mode(guard)
    if expected is None:
        return schema_upgrade_plan(guard, selected)[2]
    if not selected:
        raise ValueError("適用する --section を指定してください")
    with with_gate(guard, 180):
        live_mode(guard)
        before, after, result = schema_upgrade_plan(guard, selected)
        if expected != result["plan_sha256"]:
            raise ValueError("承認した SCHEMA.md の差分と一致しません")
        path = guard.root / "SCHEMA.md"

        def unchanged():
            live_mode(guard)
            if guard.read_bytes(path) != before:
                raise ValueError("承認後に SCHEMA.md が変わりました")

        mode = stat.S_IMODE(guard.file_info(path).st_mode)
        guard.write_bytes(path, after, replace=True, before_publish=unchanged, mode=mode, write_through=True)
        return {"state": "applied", "path": str(path), "plan_sha256": expected}


def print_schema_upgrade_guidance(schema_path: Path, gaps: list[dict]) -> None:
    template_path = TEMPLATES / "SCHEMA.md.template"
    print()
    print("=" * 64)
    # commands/upgrade.md がこの行を目印に読むので、英語のまま残す。
    print(f"Upgrade required: {schema_path}")
    print("=" * 64)
    print(
        "この SCHEMA.md には、新しいバージョンのプラグインで加わったセクションや方針のマーカーが欠けている。\n"
        "下の項目を手作業でマージする。\n"
        "SCHEMA.md はユーザーと一緒に改訂していくものなので、このスクリプトは上書きしない。"
    )
    print()
    print("欠けているセクション:")
    for m in gaps:
        print(f"  - [{m['version']}] {m['label']}")
    print()
    print(f"参照するテンプレート: {template_path}")
    print(
        "SCHEMA.md をテンプレートと比べ、欠けているセクションを写す。\n"
        "/wiki:upgrade を実行すれば、Claude が編集を対話しながら提案する\n"
        "（1 セクションずつ提案し、黙って書き換えることはない）。"
    )


def install_runtime(wiki: Path) -> None:
    """バージョンを固定した依存パッケージをインストールし、モデルをキャッシュし、wiki のインデックスを同期する。"""
    uv = shutil.which("uv")
    if not uv:
        print(
            "エラー: バージョンを固定した LLM Wiki の実行環境を入れるには uv が必要である。"
            "https://docs.astral.sh/uv/getting-started/installation/ の手順で uv をインストールし、"
            "このコマンドを実行し直す。",
            file=sys.stderr,
        )
        raise SystemExit(1)
    setup_script = Path(__file__).resolve().with_name("setup_wiki.py")
    print()
    print("ローカルの検索の実行環境をインストールして検証する……", flush=True)
    try:
        subprocess.run(
            [uv, "run", "--script", str(setup_script), "--wiki", str(wiki), "--cache"],
            check=True,
            # 子の Python も UTF-8 モードで動かし、cp932 の既定に左右されないようにする。
            env={**os.environ, "PYTHONUTF8": "1"},
        )
    except subprocess.CalledProcessError as exc:
        print(
            f"エラー: ローカルの検索の実行環境のセットアップに失敗した（終了コード {exc.returncode}）。",
            file=sys.stderr,
        )
        raise SystemExit(exc.returncode) from exc


def register_upgrade_raw(wiki: Path, raw: Path, previous: Iterable[Path]) -> bool:
    """過去の根を確認し、現在の根を作れたら、その組を wiki に記録する。"""
    past = [raw_root_pair(root) for root in previous]
    guard = WriteGuard(wiki)
    guard.directory_info(guard.root / RECORDS)
    created = False
    try:
        current = raw_root_pair(raw)
    except FileNotFoundError:
        # 現在の根がなければ、従来のアップグレードと同じように作る。
        try:
            raw.mkdir(parents=True)
            created = True
        except FileExistsError:
            pass  # 先に別のアップグレードが作った根も、下で実体を確認する。
        current = raw_root_pair(raw)
    register_upgrade_roots(guard, [current, *past])
    print("現在の raw の根と、指定済みの過去の根を登録した。")
    print('過去に別の根を使っていた場合は、--previous-raw-root "<パス>" を付けてアップグレードを実行できる。')
    return created


def check_init_target(project_root: Path, wiki_dir: str, raw_dir: str) -> dict:
    """初期化前に、予定するパスと既存ディレクトリの状態を読み取り専用で確認する。"""
    base = project_root.resolve()
    wiki, raw = absolute_user_path(base / wiki_dir), absolute_user_path(base / raw_dir)
    for path in (base, wiki, raw):
        try:
            info = path.stat()
        except FileNotFoundError:
            continue
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"初期化先のパスがディレクトリではありません: {path}")
    if not base.is_dir() and not base.parent.is_dir():
        raise ValueError(f"基準のディレクトリの親がありません: {base.parent}")
    finding = wiki_initialized.check(wiki)
    if finding is None:
        state = "initialized"
    elif finding.kind == "missing":
        state = "missing"
    elif finding.kind == "no_marker":
        with os.scandir(wiki) as entries:
            state = "needs_confirmation" if next(entries, None) is not None else "empty"
    else:
        raise ValueError(finding.message)
    return {"status": state, "base": str(base), "wiki": str(wiki), "raw": str(raw)}


def init_wiki(project_root: Path, wiki_dir: str, raw_dir: str, upgrade: bool = False, *,
              previous_raw_roots: Iterable[Path] = ()) -> None:
    # アップグレードは初期化された wiki（SCHEMA.md がある）だけを対象にする（ADR-0019）。ほかの用途の wiki/ に
    # 一式を作らないよう、ディレクトリもファイルも作らず、実行環境も入れずに止まる。基準のディレクトリを解決する
    # 前に、渡されたとおりのパスで確かめる（解決で縮んだ別の場所を確かめないため）。基準のディレクトリがない
    # ときも、ここで止まって /wiki:init を案内する。
    if upgrade:
        found = wiki_initialized.problem(Path(project_root) / wiki_dir)
        if found is not None:
            print(f"エラー: アップグレードする wiki がない。{found}\n"
                  "/wiki:init で初期化する。既定と違う名前で作った wiki なら、--wiki-dir と --raw-dir で指す。",
                  file=sys.stderr)
            sys.exit(1)
    given_base = project_root
    project_root = project_root.resolve()
    created_base = False
    if not project_root.exists():
        # 初回のユーザースコープの構成（~/info-hive など）では、基準のディレクトリ自体がまだない。
        # 親のディレクトリがあれば作る。親もないときはパスの誤りとみなして止める。
        # アップグレードは既存の wiki が対象なので、基準のディレクトリがなければ止める。
        if upgrade or not project_root.parent.is_dir():
            print(f"エラー: 基準のディレクトリがない: {project_root}", file=sys.stderr)
            sys.exit(1)
        project_root.mkdir()
        created_base = True

    wiki = project_root / wiki_dir
    raw = project_root / raw_dir

    action = "アップグレードする" if upgrade else "初期化する"
    print(f"LLM Wiki を{action}: {project_root}")
    labels = [("wiki のディレクトリ:", wiki), ("raw ソースのディレクトリ:", raw)]
    width = max(display_width(label) for label, _ in labels)
    for label, path in labels:
        print(f"  {ljust_display(label, width)} {path}")
    if created_base:
        print(f"  基準のディレクトリがなかったので作った: {project_root}")
    print()

    created = []
    appended = []
    skipped = []

    if upgrade:
        try:
            base = absolute_user_path(given_base)
            raw_created = register_upgrade_raw(wiki, absolute_user_path(base / raw_dir),
                                               (base / root for root in previous_raw_roots))
        except (OSError, ValueError, RuntimeError) as exc:
            print(f"エラー: raw の根を記録できない: {exc}", file=sys.stderr)
            raise SystemExit(1) from exc
        (created if raw_created else skipped).append(f"{raw_dir}/")

    # wiki のサブディレクトリを作る
    for subdir in SUBDIRS:
        d = wiki / subdir
        if not d.exists():
            d.mkdir(parents=True)
            created.append(f"{wiki_dir}/{subdir}/")
        else:
            skipped.append(f"{wiki_dir}/{subdir}/")

    # raw と raw/assets を作る
    raw_dirs = [] if upgrade else [(raw, raw_dir)]
    for d, label in [*raw_dirs, (raw / "assets", f"{raw_dir}/assets")]:
        if not d.exists():
            d.mkdir(parents=True)
            created.append(f"{label}/")
        else:
            skipped.append(f"{label}/")

    # テンプレートをコピーする
    template_map = [
        ("SCHEMA.md.template", wiki / "SCHEMA.md"),
        ("index.md.template", wiki / "index.md"),
        ("log.md.template", wiki / "log.md"),
        ("page.md.template", wiki / ".page-template.md"),
        ("experience.json.template", wiki / ".experience-template.json"),
        ("pattern.md.template", wiki / ".pattern-template.md"),
        ("evolution_README.md.template", wiki / ".evolution" / "README.md"),
        ("ontology.yaml.template", wiki / "graph" / "ontology.yaml"),
        ("graph_README.md.template", wiki / "graph" / "README.md"),
        ("graph_gitignore.template", wiki / "graph" / ".gitignore"),
        ("wiki-cache_gitignore.template", wiki / ".wiki-cache" / ".gitignore"),
    ]
    for src_name, dst in template_map:
        src = TEMPLATES / src_name
        if not src.exists():
            print(f"警告: テンプレートがない: {src}", file=sys.stderr)
            continue
        if src_name == "wiki-cache_gitignore.template":
            try:
                copied = copy_template(src, dst, guard=WriteGuard(wiki))
            except (OSError, ValueError) as exc:
                print(f"警告: 検索キャッシュ用の .gitignore を書けない（{exc}）", file=sys.stderr)
                continue
        else:
            copied = copy_template(src, dst)
        display = dst.relative_to(project_root) if dst.is_relative_to(project_root) else dst
        (created if copied else skipped).append(str(display))

    if not upgrade:
        paths_by_status = {"created": created, "appended": appended, "skipped": skipped}
        try:
            status = update_base_gitignore(project_root)
            paths_by_status[status].append(".gitignore")
        except (OSError, ValueError) as exc:
            print(f"警告: 基準のディレクトリの .gitignore を更新できない（{exc}）", file=sys.stderr)

    # 結果を報告する
    if created:
        print("作成した:")
        for path in created:
            print(f"  + {path}")
    if appended:
        print("規則を追記した:")
        for path in appended:
            print(f"  + {path}")
    if skipped:
        print("すでにあったので飛ばした:")
        for path in skipped:
            print(f"  = {path}")

    install_runtime(wiki)

    if upgrade:
        gaps = detect_schema_gaps(wiki / "SCHEMA.md")
        if gaps is None:
            print()
            print("SCHEMA.md の不足は調べていない（理由は上の標準エラーにある）。")
        elif gaps:
            print_schema_upgrade_guidance(wiki / "SCHEMA.md", gaps)
        else:
            print()
            print("SCHEMA.md は現在のテンプレートに追いついている。手作業でマージするものはない。")
        return

    print()
    print("次にすること:")
    print(f"  1. {wiki_dir}/SCHEMA.md を読み、扱う分野に合わせて書き換える。")
    print(f"  2. （任意）{wiki_dir}/graph/ontology.yaml に、分野に固有の述語を加える。")
    print(f"  3. 最初のソースを {raw_dir}/ に置く。")
    print("  4. エージェントにそのソースの取り込みを頼む。")


def main():
    parser = localize_argparse(argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter))
    parser.add_argument("project_root", type=Path, metavar="BASE_DIR", help="wiki と raw ソースのディレクトリを置く基準のディレクトリ（プロジェクトのルートや ~/info-hive など）。初期化では、なければ作る（親のディレクトリが必要）")
    parser.add_argument("--wiki-dir", default="wiki", help="wiki のパス。相対パスは BASE_DIR から（既定: wiki）")
    parser.add_argument("--raw-dir", default="raw", help="raw のパス。相対パスは BASE_DIR から（既定: raw）")
    parser.add_argument("--upgrade", action="store_true",
                        help="既存の wiki をアップグレードする。足りないファイルを冪等に加え、手作業でマージすべき SCHEMA.md のセクションを示す")
    parser.add_argument("--previous-raw-root", type=Path, action="append", default=[],
                        help="アップグレードで登録する過去の raw の根。相対パスは BASE_DIR から。繰り返し指定できる")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-target", action="store_true", help="ファイルを作らずに初期化先を確認する")
    mode.add_argument("--plan-schema", action="store_true", help="SCHEMA.md の標準セクションの差分を表示する")
    mode.add_argument("--apply-schema-sha256", help="承認した SCHEMA.md の差分を適用する")
    parser.add_argument("--section", action="append", default=[], help="選んだ標準セクションの見出し")
    args = parser.parse_args()
    if args.check_target:
        if args.upgrade or args.section or args.previous_raw_root:
            parser.error("--check-target は初期化先だけを確認します")
        try:
            result = check_init_target(args.project_root, args.wiki_dir, args.raw_dir)
        except (OSError, ValueError, RuntimeError) as exc:
            print(json.dumps({"status": "error", "message": str(exc)}, ensure_ascii=False))
            raise SystemExit(1) from None
        print(json.dumps(result, ensure_ascii=False))
        return
    if args.plan_schema or args.apply_schema_sha256 is not None:
        if args.upgrade or args.previous_raw_root:
            parser.error("SCHEMA.md の差分操作は --upgrade と分けて実行してください")
        try:
            wiki = absolute_user_path(args.project_root / args.wiki_dir)
            print(json.dumps(schema_upgrade(wiki, selected=args.section, expected=args.apply_schema_sha256),
                             ensure_ascii=False))
        except (OSError, ValueError) as exc:
            parser.exit(1, f"{exc}\n")
        return
    if args.section:
        parser.error("--section には SCHEMA.md の差分操作が必要です")
    if args.previous_raw_root and not args.upgrade:
        parser.error("--previous-raw-root には --upgrade が必要である")
    init_wiki(args.project_root, args.wiki_dir, args.raw_dir, upgrade=args.upgrade,
              previous_raw_roots=args.previous_raw_root)


if __name__ == "__main__":
    # Windows の既定の文字コード（cp932 など）ではなく、UTF-8 で入出力する。
    for _stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8")
    main()
