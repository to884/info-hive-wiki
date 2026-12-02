# /// script
# requires-python = ">=3.12,<3.15"
# dependencies = ["pyyaml==6.0.3"]
# ///
"""wiki の版と引用先を、取得した本文またはその指紋と照合する。"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
import argparse
from importlib.util import find_spec
import json
import sys
import string
from pathlib import Path, PureWindowsPath
import re
from urllib.parse import unquote, urlsplit
from urllib.request import url2pathname

from wiki_apply import digest, encoded, view_info
from wiki_mcp_common import CHECKED_QUERY_TOOLS as READERS
from wiki_pages import (clean_link_target, is_page_path, iter_page_files, new_parser, page_text,
                        read_user_bytes, read_user_file, walk_index_files)
from wiki_search import parse_frontmatter
from wiki_text import posix_rel
from wiki_initialized import NotInitialized, resolve as initialized_wiki

PREFIX = "mcp__plugin_wiki_wiki__"
ARTICLES = {"sources", "concepts", "entities", "synthesis"}
NUMBERED = re.compile(r"^[ \t]*(\d+)[→\t](.*)$")
LINK = re.compile(r"\[\[([^\[\]\n]+)\]\]")
RELEASE_ERROR = ("取り下げ", "版が一致しません", "公開済みの版ではありません", "公開版がありません",
                 "指紋が一致しません", "識別子が不正")


@dataclass
class Call:
    name: str
    args: dict
    start: int
    end: int | None = None
    ok: bool = False
    body: str = ""


@dataclass
class Verdict:
    passed: bool = False
    missing: list[str] = field(default_factory=list)
    reason: str = "版・規約・索引の読み取り順を確認できませんでした。"
    freshness: str = ""


def same(value, path):
    return isinstance(value, str) and Path(value).is_absolute() and Path(value).resolve() == path


def receipt(body):
    try:
        value = json.loads(body)
    except (TypeError, ValueError):
        return {}
    if isinstance(value, dict) and set(value) == {"result"}:
        value = value["result"]
    return value if isinstance(value, dict) else {}


def inside(root, value):
    if not isinstance(value, str) or not Path(value).is_absolute():
        return None
    path = Path(value).resolve()
    return path if path.is_relative_to(root) else None


def article(root, value, *, relative):
    if relative and isinstance(value, str):
        value = str(root / value)
    path = inside(root, value)
    if path is None:
        return None
    parts = path.relative_to(root).parts
    if len(parts) > 1 and parts[0] in ARTICLES and path.suffix.lower() == ".md" and path.is_file():
        return path
    return None


def cited_targets(answer, root):
    """Wikilink と Markdown のローカル記事リンクの参照先を集める。"""
    targets = {link: clean_link_target(link) for link in LINK.findall(answer)}
    parser = new_parser()
    validate_link = parser.validateLink
    # リンクは表示せず照合だけに使う。表示時に無効な file: も、記事の参照先として調べる。
    parser.validateLink = lambda url: validate_link(url) or url.lower().startswith("file:")
    for token in parser.parse(answer):
        for child in token.children or ():
            if child.type not in {"link_open", "image"}:
                continue
            href = child.attrGet("href" if child.type == "link_open" else "src")
            uri = urlsplit(href)
            local = unquote(uri.path).replace("\\", "/")
            remote_file = uri.scheme == "file" and uri.netloc.lower() not in {"", "localhost"}
            if uri.scheme == "file":
                local = url2pathname(uri.path)
            elif len(uri.scheme) == 1 and local.startswith("/") and not uri.netloc:
                local = uri.scheme + ":" + local
            elif uri.scheme or uri.netloc or not local:
                continue
            path = Path(local)
            if path.suffix.lower() != ".md" and (path.suffix or not ARTICLES.intersection(path.parts)):
                continue
            if remote_file or (PureWindowsPath(local).is_absolute() and not path.is_absolute()):
                targets[href] = None
                continue
            resolved = (root / path).resolve()
            if resolved.is_relative_to(root / "raw") or resolved.is_relative_to(root.parent / "raw"):
                continue
            targets[href] = (clean_link_target(resolved.relative_to(root).as_posix())
                             if resolved.is_relative_to(root) else None)
    return targets


def citation_paths(answer, root, *, include_records=False):
    by_path, by_slug = defaultdict(list), defaultdict(list)
    for path in iter_page_files(root):
        by_path[clean_link_target(path.relative_to(root).as_posix())].append(path)
        by_slug[clean_link_target(path.name)].append(path)
    if include_records:
        records = [found.rel for found in walk_index_files(root).files]
        if (root / "log.md").is_file():
            records.append("log.md")
        for name in records:
            by_path[clean_link_target(name)].append(root / name)
    for cite, key in sorted(cited_targets(answer, root).items()):
        if key in {"SCHEMA", "index"}:
            continue
        matches = by_path.get(key) or by_slug.get(key, ())
        yield cite, matches[0] if len(matches) == 1 else None


def texts(root, calls, *, get_page, release, evidence=None):
    """本文と規約・索引の全行が、どの応答で初めてそろったかを返す。"""
    complete = {}
    received = defaultdict(set)
    schema = root / "SCHEMA.md"
    index = root / "index.md"
    for call in sorted(calls, key=lambda item: item.end):
        if not call.ok:
            continue
        response = receipt(call.body)
        if call.name == "Read":
            path = inside(root, call.args.get("file_path"))
            if path not in (schema, index):
                if release is not None and get_page:
                    continue
                path = article(root, call.args.get("file_path"), relative=False)
            if path is None:
                continue
            text = read_user_file(call.args["file_path"], root)
            lines = text.splitlines()
            for line in call.body.splitlines():
                match = NUMBERED.match(line)
                if match:
                    number = int(match[1])
                    if 1 <= number <= len(lines) and match[2] == lines[number - 1]:
                        received[path].add(number)
            if lines and len(received[path]) == len(lines):
                complete.setdefault(path, call)
                if evidence is not None:
                    evidence.setdefault(path, text)
        elif call.name == PREFIX + "list_index" and not call.args.get("name"):
            if response.get("index") == read_user_file(index, root):
                complete.setdefault(index, call)
        elif call.name == PREFIX + "get_page":
            path = article(root, response.get("rel_path"), relative=True)
            body = response.get("body")
            if path is None or not isinstance(body, str) or not body.strip():
                continue
            raw = read_user_bytes(root / response["rel_path"], root)
            query_receipt = response.get("query_receipt")
            if not isinstance(query_receipt, dict) or query_receipt.get("file_sha256") != digest(raw):
                continue
            text = page_text(raw)
            _, expected = parse_frontmatter(text)
            if body.strip() == expected.strip():
                complete.setdefault(path, call)
                if evidence is not None:
                    evidence.setdefault(path, text)
    return complete


def freshness_note(root, evidence):
    """全文を照合した記事から、未決・提案と記録された根拠の更新日を示す。"""
    frontmatter = parse_frontmatter
    has_yaml = find_spec("yaml") is not None
    if evidence and has_yaml:
        from wiki_graph_extract import parse_frontmatter as frontmatter

    lines = []
    for path, text in evidence.items():
        rel_path = path.relative_to(root).as_posix()
        if not is_page_path(rel_path, native=True):
            continue
        meta, _ = frontmatter(text)
        if not has_yaml and "graph" in meta:
            raise ValueError("引用記事のグラフを確認できません。照合を `uv run --script` で実行してください。")
        pending = []
        graph = meta.get("graph")
        if isinstance(graph, dict) and graph.get("node_type") == "open_question":
            pending.append("未決事項")
        if meta.get("status") == "proposed":
            pending.append("提案中")
        if not pending:
            continue
        updated = meta.get("updated")
        try:
            if date.fromisoformat(updated).isoformat() != updated:
                updated = None
        except (ValueError, TypeError):
            updated = None
        recorded = f"更新日 {updated}" if updated else "更新日不明"
        page = clean_link_target(rel_path)
        lines.append(f"- [[{page}]]（{'・'.join(pending)}、{recorded}）")
    if not lines:
        return ""
    return "根拠に未決・提案の記録が含まれます。その後の決定を確認してください。\n\n" + "\n".join(lines) + "\n\n"


def verify(wiki, calls, answer, tools):
    """照合に失敗した候補は返さず、本文だけが不足する場合は修正対象を返す。"""
    calls = sorted(calls, key=lambda call: call.start)
    views = []
    data_calls = []
    for call in calls:
        if call.end is None:
            return Verdict(reason="読み取りの応答を確認できませんでした。")
        if not call.name.startswith(PREFIX):
            if call.name == "Read" and inside(wiki, call.args.get("file_path")) is not None:
                data_calls.append(call)
            continue
        tool = call.name.removeprefix(PREFIX)
        if tool not in READERS or not same(call.args.get("wiki"), wiki):
            return Verdict(reason="読み取りの対象を確認できませんでした。")
        if tool == "view":
            if not call.ok:
                return Verdict(reason="wiki の版を確認できませんでした。")
            views.append(call)
        else:
            data_calls.append(call)

    if not views or any(c.start < views[0].end for c in data_calls):
        return Verdict()
    if views[0].args.get("release_id") is not None:
        return Verdict(reason="最初の版確認で公開版 ID が指定されたため回答を保留しました。")
    first = receipt(views[0].body)
    if "release_id" not in first or not isinstance(first.get("read_root"), str):
        return Verdict()
    release = first["release_id"]
    if release is not None and not isinstance(release, str):
        return Verdict()
    root_value = first["read_root"]
    root = inside(wiki, root_value)
    if root is None or any(
        receipt(call.body) != first or call.args.get("release_id") not in (None, release) for call in views
    ):
        return Verdict(reason="確認した版が一致しないため回答を保留しました。")

    for call in data_calls:
        if call.name == "Read":
            if inside(root, call.args.get("file_path")) is None:
                return Verdict(reason="固定した wiki の版と読み取り先が一致しませんでした。")
            continue
        reply = receipt(call.body)
        if call.args.get("release_id") != release or (call.ok and reply.get("release_id") != release):
            return Verdict(reason="検索・本文取得の版が一致しないため回答を保留しました。")
        if not call.ok and (release is not None and any(text in call.body for text in RELEASE_ERROR)):
            return Verdict(reason="指定した公開版を確認できないため回答を保留しました。")

    get_page = "get_page" in tools
    if not get_page and any(c.name == PREFIX + "get_page" and c.ok for c in data_calls):
        return Verdict(reason="get_page の登録状況を確認できませんでした。")
    evidence = {}
    complete = texts(root, data_calls, get_page=get_page, release=release, evidence=evidence)
    schema = complete.get(root / "SCHEMA.md")
    index = complete.get(root / "index.md")
    if not schema or not index or index.start <= schema.end:
        return Verdict()
    for call in data_calls:
        file_path = inside(root, call.args.get("file_path")) if call.name == "Read" else None
        uses_index_tool = call.name == PREFIX + "list_index"
        reads_index = file_path == root / "index.md" or (uses_index_tool and not call.args.get("name"))
        reads_split = ((file_path is not None and file_path.is_relative_to(root / "indexes"))
                       or (uses_index_tool and call.args.get("name")))
        reads_articles = (call.name in {PREFIX + "query", PREFIX + "get_page", PREFIX + "graph"}
                          or article(root, call.args.get("file_path"), relative=False) is not None)
        if (reads_index and call.start <= schema.end) or ((reads_split or reads_articles) and call.start <= index.end):
            return Verdict()

    bodies = {path: call for path, call in complete.items()
              if path not in {root / "SCHEMA.md", root / "index.md"} and call.start > index.end}
    missing = []
    used = []
    cited = {}
    for cite, path in citation_paths(answer, root):
        if path in bodies:
            used.append(bodies[path])
            cited[path] = evidence[path]
        else:
            missing.append(cite)
    if missing:
        return Verdict(missing=missing, reason="全引用の本文を確認できなかったため回答を保留しました。")
    if not used:
        return Verdict(reason="回答に本文を確認できる記事の引用がありませんでした。")
    if release is not None and not get_page:
        if not any(call.args.get("release_id") == release and call.start > max(c.end for c in used)
                   for call in views[1:]):
            return Verdict(reason="本文取得後に同じ公開版を再確認できませんでした。")
    current = view_info(wiki, release)
    if current.get("release_id") != release or not same(current.get("read_root"), root):
        return Verdict(reason="回答時点で同じ版を確認できませんでした。")
    try:
        freshness = freshness_note(root, cited)
    except ValueError as exc:
        return Verdict(reason=str(exc))
    return Verdict(passed=True, reason="", freshness=freshness)


def page_receipt(wiki, rel_path, release_id, body, meta, *, file_sha256):
    return {"wiki": str(Path(wiki).resolve()), "rel_path": posix_rel(rel_path), "release_id": release_id,
            "body_sha256": digest(body.encode("utf-8")), "meta_sha256": digest(encoded(meta)),
            "file_sha256": file_sha256}


def query_basis(wiki, release_id=None):
    wiki = initialized_wiki(wiki)
    opened = view_info(wiki, release_id)
    root = Path(opened["read_root"]).resolve()
    schema = read_user_file(root / "SCHEMA.md", root)
    index = read_user_file(root / "index.md", root)
    if view_info(wiki, opened["release_id"]) != opened:
        raise ValueError("規約と索引の読み取り中に版が変わりました")
    basis = digest(encoded([str(wiki), opened, schema, index]))
    return {**opened, "wiki": str(wiki), "basis_sha256": basis, "schema": schema, "index": index}


def query_page(wiki, name, release_id=None):
    wiki = initialized_wiki(wiki)
    opened = view_info(wiki, release_id)
    root = Path(opened["read_root"]).resolve()
    target = Path(name)
    if target.is_absolute() or target.drive or ".." in target.parts:
        raise ValueError("wiki の相対パスで記事を指定してください")
    candidate = root / target
    record = (target.as_posix() in {"index.md", "SCHEMA.md", "log.md"} or
              (target.parts and target.parts[0] == "indexes" and target.suffix.casefold() == ".md"
               and not any(component.startswith(".") for component in target.parts)))
    if not record and not is_page_path(target.as_posix(), native=True):
        raise ValueError(f"引用の対象を見つけられない: {name}")
    raw = read_user_bytes(candidate, root)
    meta, body = parse_frontmatter(page_text(raw))
    if view_info(wiki, opened["release_id"]) != opened:
        raise ValueError("本文を読んだ版を確認できません")
    return {"meta": meta, "body": body,
            "query_receipt": page_receipt(wiki, target.as_posix(), opened["release_id"], body, meta,
                                          file_sha256=digest(raw))}


def search_notice(question, searches, release_id):
    shown = []
    reworded = False
    for search in searches:
        if not isinstance(search, dict) or search.get("release_id") != release_id:
            raise ValueError("検索の版が一致しません")
        term = search.get("query")
        if not isinstance(term, str) or not term.strip():
            raise ValueError("実際に検索した語を指定してください")
        if term in question:
            if term not in shown:
                shown.append(term)
        else:
            reworded = True
    if not shown:
        return "言い換えた語で検索しました。" if reworded else ""
    escape = str.maketrans({ch: "\\" + ch for ch in string.punctuation})
    quoted = ["「" + " ".join(term.split()).translate(escape) + "」" for term in shown]
    note = "、".join(quoted) + "で検索し、言い換えた語でも探しました。" if reworded else "、".join(quoted) + "で検索しました。"
    return note


def confidence_levels(conclusions):
    ranks = {"low": 0, "medium": 1, "high": 2}
    labels = ("低", "中", "高")
    results = []
    for conclusion in conclusions:
        if not isinstance(conclusion, dict):
            raise ValueError("結論ごとの前提と上限を指定してください")
        premises, caps = conclusion.get("premises"), conclusion.get("caps", [])
        interpreted = conclusion.get("adds_judgment", False)
        if (not isinstance(premises, list) or not isinstance(caps, list) or not isinstance(interpreted, bool)
                or any(not isinstance(level, str) or level not in ranks for level in premises + caps)):
            raise ValueError("前提と上限には high、medium、low のいずれかを指定してください")
        results.append(labels[min([ranks[level] for level in premises + caps] + [1 if interpreted else 2])]
                       if premises else None)
    return results


def check_answer(wiki, request):
    if not isinstance(request, dict):
        raise ValueError("回答案を JSON オブジェクトで指定してください")
    answer, question = request.get("answer"), request.get("question")
    pages, searches, conclusions = (request.get(key, []) for key in ("pages", "searches", "conclusions"))
    if (not isinstance(answer, str) or not isinstance(question, str) or
            any(not isinstance(values, list) for values in (pages, searches, conclusions)) or
            "release_id" not in request):
        raise ValueError("answer、question と release_id を指定してください")
    release = request["release_id"]
    if release is not None and not isinstance(release, str):
        raise ValueError("版 ID を確認できません")
    basis = query_basis(wiki, release)
    if release != basis["release_id"] or request.get("basis_sha256") != basis["basis_sha256"]:
        raise ValueError("規約・索引または版が変わりました。open から読み直してください")
    root = Path(basis["read_root"]).resolve()
    supplied = {encoded(item) for item in pages if isinstance(item, dict)}
    missing = []
    cited = {}
    for cite, path in citation_paths(answer, root, include_records=True):
        if path is not None:
            rel = path.relative_to(root).as_posix()
            raw = read_user_bytes(path, root)
            text = page_text(raw)
            meta, body = parse_frontmatter(text)
            current = page_receipt(wiki, rel, release, body, meta, file_sha256=digest(raw))
            if encoded(current) in supplied:
                cited[path] = text
                continue
        missing.append(cite)
    if missing:
        return {"status": "rejected", "missing": missing}
    if query_basis(wiki, release)["basis_sha256"] != basis["basis_sha256"]:
        raise ValueError("回答の照合中に規約・索引または版が変わりました")
    levels = confidence_levels(conclusions)

    def format_level(match):
        position = int(match[1]) - 1
        if not 0 <= position < len(levels) or levels[position] is None:
            raise ValueError("信頼度を付ける結論を確認できません")
        return f"**信頼度（confidence）: {levels[position]}**"

    answer = re.sub(r"\{\{confidence:([0-9]+)\}\}", format_level, answer)
    return {"status": "checked", "answer": freshness_note(root, cited) + answer,
            "search_note": search_notice(question, searches, release), "confidence": levels}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("open", "page", "check"):
        action = sub.add_parser(command)
        action.add_argument("--wiki", required=True, type=Path)
        if command == "page":
            action.add_argument("--release-id")
            action.add_argument("--page", required=True)
        if command == "check":
            action.add_argument("--request", required=True, type=Path)
    args = parser.parse_args()
    try:
        args.wiki = initialized_wiki(args.wiki)
        if args.command == "open":
            result = query_basis(args.wiki)
        elif args.command == "page":
            result = query_page(args.wiki, args.page, args.release_id)
        else:
            result = check_answer(args.wiki, json.loads(args.request.read_text(encoding="utf-8-sig")))
        print(json.dumps(result, ensure_ascii=False))
        return 2 if result.get("status") == "rejected" else 0
    except NotInitialized as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (OSError, ValueError) as exc:
        print(json.dumps({"status": "rejected", "reason": str(exc)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    sys.exit(main())
