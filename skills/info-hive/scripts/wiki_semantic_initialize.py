"""旧 Ossie 成果物のないライブ wiki を、隔離試験で形式2として初回公開する。"""

from dataclasses import dataclass
from pathlib import Path

import wiki_apply as publish
import wiki_live_apply as live
import wiki_semantic_store as store
from wiki_fsguard import WriteGuard, external_raw_guard
from wiki_pages import is_article_path
from wiki_raw_roots import read_raw_roots
from wiki_semantic_definitions import FOLDER, verify_stored
from wiki_semantic_gate import require_distributed_writes, require_isolated
from wiki_semantic_model import ModelError, fingerprint


OPERATION = "initialize_format2"
SEMANTIC_DIR = "ontology/ossie/"
CATALOG = "ontology/definition.json"


@dataclass(frozen=True)
class Initialization:
    """初回公開だけで使う、既存の公開計画とは別の隔離能力。"""
    capability: object
    operation_id: str


def authorize(transition, guard, operation_id):
    if transition.operation_id != operation_id:
        raise ModelError("初期化の操作 ID と公開計画が一致しません")
    if transition.capability is None:
        require_distributed_writes()
    require_isolated(transition.capability, operation=OPERATION, guard=guard, operation_id=operation_id)


def _empty_snapshot(guard, operation_id):
    wiki_id = fingerprint("format2-initial-wiki-v1", [str(guard.root), list(guard.root_id), operation_id])
    return store.snapshot((), wiki_id=wiki_id)


def _require_first_publication(guard):
    area = guard.root / publish.AREA
    publish.check_live_writer(guard, area)
    if publish.mode_marker(guard) != (None, None) or publish.publication_evidence(guard, area):
        raise publish.Conflict("公開履歴のないライブ wiki を初期化してください")


def _source_files(guard):
    from wiki_graph_extract import FORMAT_OUTPUTS

    if guard.entry_info(guard.root / "raw") is not None:
        raise publish.Conflict("wiki 内に raw がある配置は公開の書く段に渡せません")
    guard.file_info(guard.root / CATALOG)
    for directory in (SEMANTIC_DIR, f"ontology/{FOLDER}"):
        guard.directory_info(guard.root / directory)
    files = publish.live_files(guard)
    publish.verify_file_names(files)
    required = {name for name in publish.REQUIRED if not name.startswith("ontology/")}
    if missing := sorted(required - files.keys()):
        raise publish.Conflict("初回公開に必要な既存のファイルがありません: " + "、".join(missing))
    sidecars = {f"graph/graph.sqlite{suffix}" for suffix in ("-wal", "-shm", "-journal")}
    for name in files:
        folded = name.casefold()
        if (folded == CATALOG or folded.startswith((SEMANTIC_DIR, f"ontology/{FOLDER.casefold()}/"))
                or folded == "graph/semantic-projection.json"):
            raise ModelError(f"初期化元に意味成果物があります: {name}")
        if folded in sidecars:
            raise ModelError(f"互換グラフの SQLite に未確定の sidecar があります: {name}")
    graph = {"graph/ontology.yaml", "graph/README.md",
             *(f"graph/{name}" for names in FORMAT_OUTPUTS.values() for name in names)}
    selected = {name: sha for name, sha in files.items()
                if is_article_path(name) or name == "README.md" or name in graph
                or name.startswith("assets/") and not any(p.startswith(".") for p in name.split("/"))}
    return files, selected


def _check_output(wiki, destination, *, stage=False):
    roots, failures = read_raw_roots(wiki.root)
    if failures:
        raise publish.PublicationError("wiki が使った原本の根を確認できません")
    for root in roots:
        external_raw_guard(wiki.root, root)
    if not stage and any(live.overlapping(destination.root, root) for root in (wiki.root, *roots)):
        raise publish.Conflict("初期化候補は wiki と登録原本の根から離れた場所に作ってください")


def prepare_initialization(wiki, output, operation_id, *, capability=None):
    """親が所有する出力先に候補を用意し、基準と全指紋を承認用に返す。"""
    publish.checked(operation_id, publish.PLAN_ID)
    guard = live.wiki_guard(wiki)
    transition = Initialization(capability, operation_id)
    authorize(transition, guard, operation_id)
    _require_first_publication(guard)
    destination = WriteGuard(output, strict_root=True)
    authorize(transition, destination, operation_id)
    _check_output(guard, destination)
    files, selected = _source_files(guard)
    basis = publish.live_fingerprint(guard, files, publish.live_receipt_fingerprints(guard))
    if any(destination.root.iterdir()):
        raise publish.Conflict("初期化候補の出力先には空のディレクトリを指定してください")
    for name, checksum in selected.items():
        path = publish.relative(name)
        contents = publish.read(guard, guard.root / path)
        if publish.digest(contents) != checksum:
            raise publish.Conflict(f"初期化候補の準備中にライブの入力が変わりました: {name}")
        live.write(destination, destination.root / path, contents)
    value = _empty_snapshot(guard, operation_id)
    with store.artifacts(value) as folder:
        for path in sorted(folder.iterdir()):
            live.write(destination, destination.root / SEMANTIC_DIR / path.name, path.read_bytes())
        live.write(destination, destination.root / CATALOG, (folder.parent / "definition.json").read_bytes())
    plan = publish.build_plan(guard.root, destination.root, plan_id=operation_id, live_base=basis, semantic=transition)
    _require_first_publication(guard)
    if publish.fingerprint_live(guard) != basis:
        raise publish.Conflict("初期化候補の準備中にライブの基準が変わりました")
    return {"plan": plan, "plan_sha256": publish.digest(publish.encoded(plan)),
            "semantic_snapshot_id": value.manifest["semantic_snapshot_id"],
            "excluded_files": sorted(files.keys() - selected.keys())}


def apply_initialization(wiki, source, plan, expected, *, capability=None, checkpoint=lambda _: None):
    """承認済み初回公開を適用する。確定後の再試行と復旧は共通の日誌に従う。"""
    if not isinstance(plan, dict):
        raise publish.PublicationError("初期化の公開計画が不正です")
    transition = Initialization(capability, publish.checked(plan.get("plan_id"), publish.PLAN_ID))
    return publish.apply_plan(wiki, source, plan, expected, semantic=transition, checkpoint=checkpoint)


def verify_candidate(transition, *, wiki, candidate, base, stage):
    """承認対象の候補が、ライブの公開対象と正規の空の形式2だけを含むことを照合する。"""
    guard = live.wiki_guard(wiki)
    authorize(transition, guard, transition.operation_id)
    if base is not None:
        raise publish.Conflict("承認時のライブ基準から公開版が進みました")
    _require_first_publication(guard)
    candidate = WriteGuard(Path(candidate), strict_root=True)
    authorize(transition, candidate, transition.operation_id)
    _check_output(guard, candidate, stage=stage)
    _, selected = _source_files(guard)
    files = publish.file_checksums(candidate)
    documents = store.exchange_documents()
    semantic = {CATALOG, *(SEMANTIC_DIR + name for name in ("records.jsonl", "release.json", "wiki-data.sqlite", *documents))}
    copied = {name: checksum for name, checksum in files.items() if name not in semantic}
    if copied != selected or not semantic <= files.keys():
        raise publish.Conflict("初期化候補とライブの公開対象が一致しません。承認を取り直してください")
    folder = candidate.root / SEMANTIC_DIR
    value = store.read_bundle(folder)
    if value != _empty_snapshot(guard, transition.operation_id):
        raise ModelError("初期化候補は、対象 wiki の空で未設定の意味スナップショットに限ります")
    for name, contents in documents.items():
        if candidate.read_bytes(folder / name) != contents:
            raise ModelError(f"初期化候補の交換用文書が正規の生成物と一致しません: {name}")
    verify_stored(candidate, candidate.root / "ontology", value)
    from wiki_republish import check_assets
    try:
        check_assets(candidate)
    except publish.Conflict as error:
        raise publish.Conflict("初回公開で参照する添付は wiki の assets/ に置いてください") from error
