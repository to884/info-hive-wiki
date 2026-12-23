#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12,<3.15"
# dependencies = [
#   "jsonschema==4.26.0",
#   "PyYAML==6.0.3",
#   "sqlglot==30.19.0",
#   "referencing==0.37.0",
#   "attrs==26.1.0",
#   "rpds-py==2026.9.1",
#   "jsonschema-specifications==2025.9.1",
#   "typing-extensions==4.16.0",
# ]
# ///
"""Ossie の定義の検査、固定公開版の状態確認、採用計画の試算を行う。"""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys
import unicodedata

from wiki_text import localize_argparse
import wiki_initialized
import wiki_apply as publish
from wiki_fsguard import WriteGuard
import wiki_ossie_contract as adapter
import wiki_semantic_adopt as adopt
import wiki_semantic_definitions as fixed
from wiki_semantic_format import detect
from wiki_semantic_reader import read_semantic_status


def inspect_definition(file, specification):
    path = Path(file).expanduser()
    inspection = adapter.inspect_bundle(path.parent, ontology=path.name, specification=specification)
    result = {"state": inspection.state, "official_state": inspection.official_state,
              "diagnostics": [asdict(item) for item in inspection.diagnostics],
              "definition_snapshot_id": inspection.definition_snapshot_id,
              "processing_context_id": inspection.processing_context_id}
    if inspection.official_state == "not_run" and any(
            "公式仕様の指紋がロックと一致しません" in item.message for item in inspection.diagnostics):
        result["hint"] = "固定コミットを改行変換なし（core.autocrlf=false、core.eol=lf）で取得し直してください"
    frozen = None
    if inspection.state == "ready":
        contract = adapter.compile_contract(inspection)
        frozen = fixed.freeze(inspection)
        result["definition"] = frozen.plan_entry()
        result["concepts"] = [asdict(concept) for concept in contract.concepts]
        result["relationships"] = [asdict(relationship) for relationship in contract.relationships]
    return result, frozen


def require_plan_basis(wiki, release_id):
    view = publish.resolve_publication(wiki)
    if view is None:
        raise ValueError("定義採用の試算には形式2の公開版が必要です。現在は未公開です")
    if view.release_id != release_id:
        raise ValueError("指定した基準公開版と現在の公開版が一致しません")
    guard = WriteGuard(wiki, strict_root=True)
    files = publish.manifest(guard, guard.root / publish.AREA, view.release_id)["files"]
    if detect(WriteGuard(view.root, strict_root=True), files=files) != 2:
        raise ValueError("定義採用の試算は形式2だけに対応しています。現在は形式1です")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Ossie の定義と採用計画を読み取り専用で確認する。")
    commands = parser.add_subparsers(dest="command", required=True)
    inspect = commands.add_parser("inspect", help="候補の定義を公式仕様と初期プロファイルで検査する")
    status = commands.add_parser("status", help="固定公開版の意味状態を確認する")
    plan = commands.add_parser("plan", help="指定した公開版に対する定義採用計画を試算する")
    for command in (status, plan):
        command.add_argument("--wiki", required=True, help="対象 wiki のルート")
        command.add_argument("--release-id", required=command is plan, help="固定公開版 ID")
    for command in (inspect, plan):
        command.add_argument("--file", required=True, help="候補の Ontology JSON ファイル")
        command.add_argument("--specification", required=True, help="固定した公式仕様のチェックアウト")
    plan.add_argument("--operation-id", required=True, help="操作 ID")
    plan.add_argument("--actor", required=True, help="採用案を作成した人")
    plan.add_argument("--reason", required=True, help="定義を採用する理由")
    plan.add_argument("--recorded-at", required=True, help="計画の判断時刻（UTC）")
    localize_argparse(parser)
    args = parser.parse_args(argv)
    try:
        if args.command != "inspect":
            wiki = wiki_initialized.resolve(Path(unicodedata.normalize("NFC", args.wiki)).expanduser())
        if args.command == "status":
            result = read_semantic_status(wiki, release_id=args.release_id)
            code = 0
        else:
            if args.command == "plan":
                require_plan_basis(wiki, args.release_id)
            result, frozen = inspect_definition(args.file, args.specification)
            code = 0 if frozen is not None else 1
            if args.command == "plan" and frozen is not None:
                prepared = adopt.prepare_activation(wiki, args.operation_id, frozen, actor=args.actor,
                                                    reason=args.reason, recorded_at=args.recorded_at,
                                                    specification=args.specification)
                if prepared["plan"]["publication"]["release_id"] != args.release_id:
                    raise ValueError("指定した基準公開版と採用計画の基準公開版が一致しません")
                if prepared["applicable"]:
                    raise ValueError("試算から適用可能な計画を返すことはできません")
                result = prepared
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return code
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    sys.exit(main())
