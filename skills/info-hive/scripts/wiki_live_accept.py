"""初回公開前のライブ wiki で、承認した現行内容を完了履歴に追加する。"""

from pathlib import Path

import wiki_apply as publish
import wiki_live_apply as live
import wiki_restore as restore
from wiki_fsguard import external_raw_guard
from wiki_semantic_format import require_format1


OPERATION = "accept_live_edits"


def _scope(guard, area, raw_root):
    if publish.publication_evidence(guard, area) or restore.open_bound(guard, area) is not None:
        raise publish.Conflict("初回公開前で独立台帳のないライブ wiki を指定してください")
    require_format1(guard)
    raw = external_raw_guard(guard.root, Path(raw_root))
    return {"wiki": str(guard.root), "wiki_identity": list(guard.root_id),
            "raw_root": str(raw.root), "raw_identity": list(raw.root_id)}


def _latest(receipts):
    values = {}
    for result in receipts:
        values.update(result["after_sha256"])
    return values


def _relative_path(name):
    return Path("log.md") if name == "log.md" else (
        live.index_path(name) if name == "index.md" or name.startswith("indexes/") else live.page_path(name))


def _observed(guard, previous):
    values, unreadable = {}, []
    for name in sorted(previous):
        publish.checked(previous[name])
        try:
            path = live.canonical_target(guard, _relative_path(name))
            data = guard.read_bytes(path)
            if data is not None:
                data.decode("utf-8-sig")
        except (OSError, UnicodeError, publish.Conflict):
            unreadable.append(name)
            continue
        if data is None:
            unreadable.append(name)
        else:
            values[name] = publish.digest(data)
    return values, unreadable


def _basis(guard, receipts, *, exclude=None):
    return {"receipt_chain_sha256": publish.digest(publish.encoded(receipts)),
            "receipt_files_sha256": publish.digest(publish.encoded(publish.live_receipt_fingerprints(guard, exclude=exclude))),
            "generation": len(receipts), "previous": _latest(receipts)}


def _changes(plan):
    return {name: {"previous": plan["previous"][name], "current": plan["current"][name]}
            for name in sorted(plan["current"]) if plan["current"][name] != plan["previous"][name]}


def prepare(wiki, raw_root, operation_id):
    """現行の指紋を読む。記事・原本・受領証・先頭を書き換えない。"""
    publish.checked(operation_id, publish.PLAN_ID)
    guard = live.wiki_guard(wiki)
    area = guard.root / publish.AREA
    publish.check_live_writer(guard, area)
    if live.pending_blockers(guard):
        raise publish.Conflict("保留中のライブ保存を先に処理してください")
    scope = _scope(guard, area, raw_root)
    receipts = live.live_receipts(guard, area)
    basis = _basis(guard, receipts)
    current, unreadable = _observed(guard, basis["previous"])
    if unreadable:
        return {"state": "blocked", "unreadable": unreadable, "applicable": False}
    plan = {"format": 1, "operation": OPERATION, "plan_id": operation_id,
            **scope, **basis, "current": current}
    changes = _changes(plan)
    return {"state": "prepared" if changes else "unchanged", "applicable": bool(changes),
            "plan": plan, "plan_sha256": publish.digest(publish.encoded(plan)), "changes": changes,
            "legacy_receipts": len(publish.live_receipt_fingerprints(guard)) - len(receipts),
            "notice": "旧受領証には過去の本文の全バイトがありません。現行内容を承認してください。"}


def _result(plan, expected):
    changes = _changes(plan)
    if not changes:
        raise publish.Conflict("承認する現行内容の差異がありません")
    return {"state": "applied", "operation": OPERATION, "plan_id": plan["plan_id"],
            "plan_sha256": expected, "generation": plan["generation"] + 1,
            "wiki": plan["wiki"], "wiki_identity": plan["wiki_identity"],
            "prior_receipts_sha256": plan["receipt_chain_sha256"],
            "prior_receipt_files_sha256": plan["receipt_files_sha256"],
            "files": list(changes), "log_entries": [],
            "before_sha256": {name: change["previous"] for name, change in changes.items()},
            "after_sha256": {name: change["current"] for name, change in changes.items()}}


def _check_plan(guard, area, plan, expected, *, check_scope=True):
    keys = {"format", "operation", "plan_id", "wiki", "wiki_identity", "raw_root", "raw_identity",
            "receipt_chain_sha256", "receipt_files_sha256", "generation", "previous", "current"}
    if (not isinstance(plan, dict) or plan.keys() != keys or type(plan["format"]) is not int or plan["format"] != 1
            or plan["operation"] != OPERATION or publish.digest(publish.encoded(plan)) != publish.checked(expected)
            or type(plan["generation"]) is not int or plan["generation"] < 1
            or not isinstance(plan["previous"], dict) or not isinstance(plan["current"], dict)
            or plan["previous"].keys() != plan["current"].keys()):
        raise publish.Conflict("承認した現行内容の計画が一致しません")
    publish.checked(plan["plan_id"], publish.PLAN_ID)
    publish.checked(plan["receipt_chain_sha256"])
    publish.checked(plan["receipt_files_sha256"])
    if plan["wiki_identity"] != list(guard.root_id):
        raise publish.Conflict("承認した wiki の実体と一致しません")
    if check_scope and not _scope_matches(guard, area, plan):
        raise publish.Conflict("承認した wiki または原本の根の実体と一致しません")
    for name in plan["previous"]:
        _relative_path(name)
        publish.checked(plan["previous"][name])
        publish.checked(plan["current"][name])
    return _result(plan, expected)


def _scope_matches(guard, area, plan):
    try:
        scope = _scope(guard, area, plan["raw_root"])
    except (OSError, ValueError):
        return False
    return all(plan[key] == value for key, value in scope.items())


def _check_basis(guard, area, plan, result):
    records = live.ordered_receipts(guard, area)
    prior = live.load(guard, area / "live-receipts" / f'{result["plan_id"]}.json')
    if prior is not None:
        if prior != result or not records or records[-1] != result:
            raise live.Stuck("現行内容の承認と完了記録が一致しません")
        records = records[:-1]
    basis = _basis(guard, records, exclude=f'{result["plan_id"]}.json' if prior else None)
    if any(plan[key] != value for key, value in basis.items()):
        raise live.Stuck("承認時のライブ受領証と一致しません")
    head = live.load(guard, area / live.LIVE_HEAD)
    previous_head = records[-1] if records else None
    if head != previous_head and (prior is None or head != prior):
        raise live.Stuck("承認時のライブ先頭と一致しません")
    return prior


def _matches(guard, plan):
    current, unreadable = _observed(guard, plan["previous"])
    return not unreadable and current == plan["current"]


def receipt_status(guard, area, result):
    """確定済みの履歴と、現行の整合を別々に返す。後続の手編集を変更しない。"""
    records = live.live_receipts(guard, area)
    generation = result.get("generation")
    if (result.get("wiki_identity") != list(guard.root_id)
            or type(generation) is not int or not 1 <= generation <= len(records)
            or records[generation - 1] != result
            or publish.digest(publish.encoded(records[:generation - 1])) != result.get("prior_receipts_sha256")):
        raise live.Stuck("現行内容の完了記録がありません")
    receipt_files = publish.live_receipt_fingerprints(guard)
    for later in records[generation - 1:]:
        receipt_files.pop(f'{later["plan_id"]}.json', None)
    if publish.digest(publish.encoded(receipt_files)) != result.get("prior_receipt_files_sha256"):
        raise live.Stuck("承認時のライブ完了記録の指紋と一致しません")
    previous = _latest(records)
    current, unreadable = _observed(guard, previous)
    mismatched = sorted(name for name, checksum in current.items() if previous[name] != checksum)
    if unreadable:
        return {**result, "state": "files_unavailable", "unreadable_files": unreadable,
                "mismatched_files": mismatched, "reason": "読めないファイルを戻してから再計画してください"}
    if mismatched:
        return {**result, "state": "reapproval_required", "mismatched_files": mismatched}
    return result


def finish(guard, area, journal, checkpoint):
    """専用日誌の確定を続ける。記事と原本には書き込まない。"""
    keys = {"wiki_identity", "raw_root", "result", "accept_live_edits"}
    if journal.keys() != keys or list(guard.root_id) != journal["wiki_identity"]:
        raise live.Stuck("現行内容の承認日誌の実体または形式が一致しません")
    plan = journal["accept_live_edits"]
    if not isinstance(journal["result"], dict):
        raise live.Stuck("現行内容の承認日誌の結果が不正です")
    result = _check_plan(guard, area, plan, journal["result"].get("plan_sha256"), check_scope=False)
    if result != journal["result"] or plan["raw_root"] != journal["raw_root"]:
        raise live.Stuck("現行内容の承認日誌と計画が一致しません")
    receipt = area / "live-receipts" / f'{result["plan_id"]}.json'
    temporary = live.receipt_temporary(receipt)
    if guard.clear_exclusive_temp(temporary, receipt):
        publish.sync_directory(receipt.parent)
    prior = _check_basis(guard, area, plan, result)
    marker = live.load(guard, area / publish.LIVE_TRANSACTION)
    if marker is not None and marker != result:
        raise live.Stuck("現行内容の承認日誌と取引記録が一致しません")
    if prior is None:
        reason = _uncommitted_reason(guard, area, plan)
        if reason:
            live.clear_transaction(guard, area, committed=False)
            return {**result, "state": "aborted", "reason": reason}
        if marker is None:
            live.write(guard, area / publish.LIVE_TRANSACTION, publish.encoded(result))
        checkpoint("before_accept_receipt")
        reason = _uncommitted_reason(guard, area, plan)
        if reason:
            live.clear_transaction(guard, area, committed=False)
            return {**result, "state": "aborted", "reason": reason}
        live.write(guard, receipt, publish.encoded(result), temporary=temporary,
                   before_publish=lambda: checkpoint("before_live_receipt"))
        checkpoint("after_accept_receipt")
    live.commit_live_head(guard, area, result)
    checkpoint("after_receipt")
    live.clear_transaction(guard, area)
    return receipt_status(guard, area, result)


def _uncommitted_reason(guard, area, plan):
    if not _scope_matches(guard, area, plan):
        return "承認後に wiki または原本の根・公開状態が変わりました"
    if live.pending_blockers(guard):
        return "承認後に保留中のライブ保存が作られました"
    if not _matches(guard, plan):
        return "承認後に現行内容が変わりました"
    return None


def apply(wiki, plan, expected, *, checkpoint=lambda _: None, timeout=live.WAIT_SECONDS):
    if not isinstance(plan, dict) or publish.digest(publish.encoded(plan)) != publish.checked(expected):
        raise publish.Conflict("承認した現行内容の計画が一致しません")
    guard = live.wiki_guard(wiki)
    area = guard.root / publish.AREA
    with live.with_gate(guard, timeout), guard.hold_lock(area / "pending.lock", timeout=timeout):
        publish.check_live_writer(guard, area)
        result = _check_plan(guard, area, plan, expected, check_scope=False)
        receipt = area / "live-receipts" / f'{result["plan_id"]}.json'
        prior = live.load(guard, receipt)
        if prior is not None:
            if prior != result:
                raise publish.Conflict("同じ操作 ID に別の承認が確定しています")
            status = receipt_status(guard, area, prior)
            return dict(status, state="already_applied") if status["state"] == "applied" else status
        if not _scope_matches(guard, area, plan):
            raise publish.Conflict("承認した wiki または原本の根の実体と一致しません")
        if live.pending_blockers(guard):
            raise publish.Conflict("保留中のライブ保存を先に処理してください")
        _check_basis(guard, area, plan, result)
        if not _matches(guard, plan):
            raise publish.Conflict("承認時から現行内容が変わりました")
        live.restrict_raw(guard, plan["raw_root"])
        journal = {"wiki_identity": plan["wiki_identity"], "raw_root": plan["raw_root"],
                   "result": result, "accept_live_edits": plan}
        live.acquire(guard, area, journal)
        try:
            live.write(guard, area / publish.LIVE_JOURNAL, publish.encoded(journal))
            checkpoint("after_journal")
            return finish(guard, area, journal, checkpoint)
        finally:
            live.remove(guard, area / publish.LIVE_OWNER)
