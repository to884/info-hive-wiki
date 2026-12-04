"""
wiki_browse_fs.py — 閲覧（browse）のファイルの入出力の層。

browse のファイルの入出力は、すべてこのモジュールを通す。wiki_browse.py と wiki_browse_core.py は、入出力を
呼ばない。設計は `docs/plans/wiki-browse-structure-2026-11-11.md`（3、6、7.1）にある。

- 口（Os）: OS を呼ぶ決まった口。呼ぶたびに os から引いて呼ぶ。試験は、口の呼び出しの N 回目に手を入れる。
- 失敗の読み替え（x）: 「ない」（Absent）と「分からない」（Unknown）に分ける。読み替えはここだけで行う。
- 書き込みの口（w）: どれも、書き込む場所が Wiki のルートと重ならないことを確かめる（Guard。設計の 6.1）。
  名前そのものに働き、最後の名前のリンクをたどらない。
- 領分（設計の 2.3、6.2）: <data_dir>/browse/ と、--out の書き出し先の隣の作業用のディレクトリ。browse は、
  領分の外では、自分が作ったものだけを置き換え、消す（守ること 1。ADR-0017）。
- 静的の書き出し（build。設計の 6.3、6.4）と、サーバーの記録（設計の 7.1）。

走査、概要、公開版の確認には wiki 内の共通処理を使う。単独では実行しない。
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import secrets
import stat
import sys
import time
from pathlib import Path

import wiki_pages
import wiki_overview
import wiki_workspace

WORK_MARKER = ".browse-work"
SERVER_MARKER = ".browse-server"
MANIFEST = ".browse-generation"
MARKERS = (WORK_MARKER, SERVER_MARKER, MANIFEST)
LEGACY = ("seq", "build-report.json")       # 0.10.0 が作業用のディレクトリに書いたもの。消す
FILTER_KEY_FILE = "filters.key"
STATE_KNOWN = ("server.lock", "server.json", "server.json.new", SERVER_MARKER + ".new", FILTER_KEY_FILE)
O_BINARY = getattr(os, "O_BINARY", 0)
NT = os.name == "nt"
COMMON_LOCK_WAIT = 60.0

# 対照（設計の 9.5。わざと破った規則）の名前。試験だけが足す。空なら、どの対照も働かない。
MUTANTS: set = set()
# 単位の中で出した警告。呼ぶ側が、単位の終わりに標準エラーへ出す。
WARNINGS: list = []


class Unknown(Exception):
    """分からない。ないこととして扱わない（P1）。"""


class Absent(Exception):
    """ない。"""


class TooLarge(Exception):
    """読む上限を超えた（図の svg。図の描画の設計の 6.2）。"""


class Stop(Exception):
    """何も変えずに止まり、利用者に知らせる。"""


def failure(cls, message, path=None, os_error=None):
    """失敗の例外に、対象のパスと、元の OSError の型を持たせる。警告が、どの項目の失敗かを名指せるようにする（設計の 6.2）。"""
    e = cls(message)
    e.path = path
    e.os_error = os_error
    return e


def warn(message: str) -> None:
    WARNINGS.append(message)


# ---------------------------------------------------------------------------
# 口（設計の 3.1）
# ---------------------------------------------------------------------------

_CREATE_NEW, _OPEN_EXISTING, _OPEN_ALWAYS = 1, 3, 4
_WIN = None


def _win():
    """ファイル操作に使う Windows API（ctypes）。1 度だけ用意する。"""
    global _WIN
    if _WIN is None:
        import ctypes
        import msvcrt
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        k32.MoveFileExW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
        k32.MoveFileExW.restype = wintypes.BOOL

        class Info(ctypes.Structure):
            _fields_ = [("attrs", wintypes.DWORD), ("c", wintypes.FILETIME), ("a", wintypes.FILETIME),
                        ("w", wintypes.FILETIME), ("vol", wintypes.DWORD), ("sh", wintypes.DWORD),
                        ("sl", wintypes.DWORD), ("links", wintypes.DWORD), ("ih", wintypes.DWORD),
                        ("il", wintypes.DWORD)]
        k32.GetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.POINTER(Info)]
        k32.GetFileInformationByHandle.restype = wintypes.BOOL
        _WIN = (ctypes, msvcrt, wintypes, k32, Info)
    return _WIN


# FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE。browse が Windows で開くファイルは、どれもこの共有で開く。
# FILE_SHARE_DELETE がないと、ほかのプロセスが名前を付け替えるか消すために DELETE の権利で開いているあいだ
# （os.replace と os.unlink の途中）は共有違反で開けず、開いているあいだは、ほかのプロセスの os.unlink を共有違反で
# 止める（設計の 3.1）
_SHARE_ALL = 0x7


def _win_handle(path, access, disposition, flags, *, share=_SHARE_ALL):
    """CreateFileW のハンドルを返す。失敗は、winerror を持つ OSError にする。"""
    ctypes, msvcrt, wintypes, k32, Info = _win()
    handle = k32.CreateFileW(os.fspath(path), access, share, None, disposition, flags, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        code = ctypes.get_last_error()
        raise OSError(None, ctypes.FormatError(code).strip(), os.fspath(path), code)
    return handle


def _win_open_read(path):
    """Windows で、読むために開く。最後の名前のリンクはたどる（入力の実体はリンクの先でも読む。設計の 5）。

    os.open（CRT の _wopen）は、共有に FILE_SHARE_DELETE を付けないので使わない。サーバーの記録を読む stop が、
    サーバーの置き換えの途中で共有違反になり、読んでいるあいだはサーバーが記録を消せなかった（設計の 3.1）。
    """
    ctypes, msvcrt, wintypes, k32, Info = _win()
    handle = _win_handle(path, 0x80000000, _OPEN_EXISTING, 0x80)       # GENERIC_READ、FILE_ATTRIBUTE_NORMAL
    try:
        return msvcrt.open_osfhandle(handle, os.O_RDONLY | O_BINARY)
    except BaseException:
        k32.CloseHandle(handle)
        raise


def _win_open(path, disposition, flags, *, share=_SHARE_ALL):
    """Windows で、最後の名前の再解析点をたどらずに、ファイルを作るか開く。開いたものが通常のファイルでなければ失敗する。

    CreateFileW に FILE_FLAG_OPEN_REPARSE_POINT を付ける。名前がリンクなら、リンクそのものを開くので、先は作らない
    （os.open の O_CREAT は、O_EXCL を付けても、先のないリンクをたどって先を作る。設計の 3.1）。開いたハンドルの属性で、
    再解析点とディレクトリを拒む（名前を調べてから開く形にしない。設計の 3.2）。
    """
    ctypes, msvcrt, wintypes, k32, Info = _win()
    if flags & os.O_APPEND:
        access = 0x4  # FILE_APPEND_DATA。ハンドルを引き継ぐ子プロセスも末尾に書く。
    else:
        access = {os.O_RDONLY: 0x80000000, os.O_WRONLY: 0x40000000,
                  os.O_RDWR: 0xC0000000}[flags]  # GENERIC_READ / GENERIC_WRITE
    # FILE_ATTRIBUTE_NORMAL、FILE_FLAG_OPEN_REPARSE_POINT
    handle = _win_handle(path, access, disposition, 0x80 | 0x00200000, share=share)
    try:
        info = Info()
        if not k32.GetFileInformationByHandle(handle, ctypes.byref(info)):
            code = ctypes.get_last_error()
            raise OSError(None, ctypes.FormatError(code).strip(), os.fspath(path), code)
        if info.attrs & (0x400 | 0x10):       # 再解析点、ディレクトリ
            raise OSError(errno.EPERM, "開いた名前が、通常のファイルでない", os.fspath(path))
        return msvcrt.open_osfhandle(handle, flags | O_BINARY)
    except BaseException:
        k32.CloseHandle(handle)
        raise


class Os:
    """OS を呼ぶ口。どの口も、呼ぶたびに os から引く。試験は、この口の呼び出しの N 回目に手を入れる。"""

    def lstat(self, path):
        return os.lstat(path)

    def publication(self, path, release_id):
        from wiki_apply import resolve_publication

        return resolve_publication(path, release_id)

    def browse_target(self, wiki):
        start = Path(self.realpath(os.getcwd()))
        return wiki_workspace.resolve_target(start, {"explicit": {"wiki": str(wiki)}})

    def semantic_read(self, path, release_id, claim_id, legacy=None):
        from wiki_semantic_reader import read_legacy_claim, read_semantic_status, read_semantics

        if legacy is not None:
            return read_legacy_claim(path, release_id=release_id, **legacy)
        if claim_id is None:
            return read_semantic_status(path, release_id=release_id)
        return read_semantics(path, release_id=release_id, claim_id=claim_id)

    def stat(self, path):
        return os.stat(path)

    def file_id(self, path):
        """識別子（走査の計画と同じ関数）。リンクの先をたどる。Windows は win_file_id、POSIX は st_dev と st_ino。"""
        if NT:
            return wiki_pages.win_file_id(path)
        st = os.stat(path)
        return st.st_dev, st.st_ino

    def realpath(self, path):
        return os.path.realpath(path, strict=True)

    def scandir_open(self, path):
        return os.scandir(path)

    def scandir_next(self, it):
        """項目を 1 つ取り出す。終わりなら None。閉じる操作は、失敗が見えないので口に入れない（設計の 3.1）。"""
        try:
            return next(it).name
        except StopIteration:
            return None

    def mkdir(self, path, mode=0o777):
        os.mkdir(path, mode)

    def open_excl(self, path, mode=0o644):
        """排他で作る。最後の名前がリンクでも、たどらない（設計の 3.1）。mode は POSIX の権限（Windows では使わない）。"""
        if "follow_on_open" in MUTANTS:
            return os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | O_BINARY, mode)    # 対照: 6 版目の形
        if NT:
            return _win_open(path, _CREATE_NEW, os.O_WRONLY)
        return os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)

    def open_read(self, path):
        """読むために開く。入力の実体はリンクの先でも読む（設計の 5）。Windows では、ほかのプロセスの付け替えと削除を
        妨げない共有で開く（設計の 3.1）。"""
        if NT and "read_without_share_delete" not in MUTANTS:
            return _win_open_read(path)
        return os.open(path, os.O_RDONLY | O_BINARY)       # 対照（read_without_share_delete）は、Windows でもこの形

    def open_plain_read(self, path):
        """最後の名前のリンクをたどらずに、検査に使う読み取り用のハンドルを開く。"""
        if NT:
            return _win_open(path, _OPEN_EXISTING, os.O_RDONLY)
        return os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)

    def open_append(self, path, mode):
        """最後の名前のリンクをたどらずに、追記用に開く。"""
        if NT:
            return _win_open(path, _OPEN_ALWAYS, os.O_WRONLY | os.O_APPEND)
        return os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, mode)

    def open_lock(self, path, create=True, *, share_delete=True):
        """ロックのファイルを開く。create なら、なければ作る。最後の名前がリンクなら、たどらずに失敗する。"""
        if "follow_on_open" in MUTANTS:
            return os.open(path, os.O_RDWR | (os.O_CREAT if create else 0) | O_BINARY, 0o600)  # 対照: 6 版目の形
        if NT:
            return _win_open(path, _OPEN_ALWAYS if create else _OPEN_EXISTING, os.O_RDWR,
                             share=_SHARE_ALL if share_delete else 0x3)
        fd = os.open(path, os.O_RDWR | (os.O_CREAT if create else 0) | os.O_NOFOLLOW, 0o600)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError(errno.EPERM, "ロックのファイルが通常のファイルでない", path)
        except BaseException:
            os.close(fd)
            raise
        return fd

    def write(self, fd, data):
        return os.write(fd, data)

    def read(self, fd, size):
        return os.read(fd, size)

    def close(self, fd):
        os.close(fd)

    def rename(self, src, dst):
        os.rename(src, dst)

    def replace(self, src, dst):
        os.replace(src, dst)

    def move_write_through(self, src, dst, *, replace=False):
        """Windows で、同一ボリューム内の名前の付け替えを同期して返す。"""
        ctypes, _, _, k32, _ = _win()
        # MOVEFILE_WRITE_THROUGH。置き換え時だけ MOVEFILE_REPLACE_EXISTING を加える。
        flags = 0x8 | (0x1 if replace else 0)
        if not k32.MoveFileExW(os.fspath(src), os.fspath(dst), flags):
            code = ctypes.get_last_error()
            raise OSError(None, ctypes.FormatError(code).strip(), os.fspath(src), code, os.fspath(dst))

    def unlink(self, path):
        os.unlink(path)

    def rmdir(self, path):
        os.rmdir(path)

    def stdout_write(self, text):
        """知らせの出力（通信）。確定のあとの失敗は、終了コードを変えない（設計の 7）。"""
        sys.stdout.write(text)
        sys.stdout.flush()
        return len(text)

    def chmod(self, path, mode):      # 対照だけが使う。規則では、属性を変えない
        os.chmod(path, mode)

    def try_lock(self, fd):
        """取れたら真、ほかが持っていれば偽。ロックの操作そのものの失敗は、OSError のまま出す（設計の 3.1）。"""
        if NT:
            import msvcrt
            try:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                return True
            except OSError as e:
                if e.errno in (errno.EACCES, getattr(errno, "EDEADLOCK", 36)):   # ほかが持っている
                    return False
                raise
        import fcntl
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            return False

    def unlock(self, fd):
        if NT:
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_UN)


X = Os()

# 失敗の分け方（設計の 3.2。走査の計画と同じ）。解けないリンク（ELOOP、Windows のエラー 1921）と、正しくない名前
# （Windows のエラー 123）は「ない」。権限、識別子がない、準備のできていないドライブ、そのほかは「分からない」。
_ABSENT_ERRNOS = (errno.ELOOP,)
_ABSENT_WINERRORS = (1921, 123)


def classify(exc: OSError) -> type:
    """OSError を Absent か Unknown に分ける。読み替えは、x() とこの関数だけで行う（設計の 3.2）。"""
    if isinstance(exc, (FileNotFoundError, NotADirectoryError)):
        return Absent
    winerror = getattr(exc, "winerror", None)
    if winerror in _ABSENT_WINERRORS or (winerror is None and exc.errno in _ABSENT_ERRNOS):
        return Absent
    return Unknown


def x(name, *args):
    """口を呼ぶ。失敗の読み替えは、ここだけで行う（設計の 3.2）。例外は、失敗した口と、その対象のパスを持つ。"""
    path = os.fspath(args[0]) if args and isinstance(args[0], (str, os.PathLike)) else None
    try:
        return getattr(X, name)(*args)
    except OSError as e:
        raise failure(classify(e), f"{name}: {type(e).__name__}", path, type(e)) from None


def publication(root, release_id=None):
    """公開の記録を照合し、整合性のエラーを閲覧の停止として伝える。"""
    try:
        return x("publication", root, release_id)
    except ValueError as e:
        raise Stop(str(e)) from e


def semantic_read(root, release_id, claim_id, legacy=None):
    """公開版の意味を専用 reader の規則で読む。"""
    try:
        return x("semantic_read", root, release_id, claim_id, legacy)
    except ValueError as e:
        raise Stop(str(e)) from e


def listdir(path):
    """項目の名前を、最後まで取り出してから返す（並べ替える）。"""
    it = x("scandir_open", path)
    try:
        names = []
        while True:
            name = x("scandir_next", it)
            if name is None:
                return sorted(names)
            names.append(name)
    finally:
        it.close()


def kind(path):
    """'absent'、'file'、'dir'、'link'（シンボリックリンクと、ジャンクションなどの再解析点）、'other'。

    lstat から使うのは種類だけである（識別子は使わない。設計の 3.1）。Windows で種類がブロックデバイスなら、
    属性を取れなかったものとして「分からない」とする。
    """
    try:
        st = x("lstat", path)
    except Absent:
        return "absent"
    if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
        if "follow_links" not in MUTANTS:
            return "link"
        try:
            st = X.stat(path)           # 対照: リンクの先を見る
        except OSError:
            return "link"
    if stat.S_ISDIR(st.st_mode):
        return "dir"
    if stat.S_ISREG(st.st_mode):
        return "file"
    if NT and stat.S_ISBLK(st.st_mode):
        raise failure(Unknown, "lstat: 属性を取れない（S_IFBLK）", os.fspath(path))
    return "other"


def ident(path):
    """識別子。取れなければ Unknown（識別子が 0 のときを含む）。"""
    value = x("file_id", path)
    if NT:
        if not any(value[1]):
            raise failure(Unknown, "file_id: 識別子が 0", os.fspath(path))
    elif value[1] == 0:
        raise failure(Unknown, "file_id: 識別子が 0", os.fspath(path))
    return value


def owner_of(root) -> str:
    """Wiki のルートの識別子を文字にしたもの。目印と記録に書き、触れるたびに照らす（設計の 7.1）。"""
    dev, fid = ident(x("realpath", os.fspath(root)))
    return f"{dev}:{fid.hex() if isinstance(fid, bytes) else fid}"


# ---------------------------------------------------------------------------
# Wiki のルートと重ならないことの確かめ（設計の 6.1）。書き込みの口が、どれもこれを通す。
# ---------------------------------------------------------------------------

class Guard:
    """1 つの仕事の単位のあいだ、Wiki のルートとその祖先の識別子と、確かめの結論を覚えておく。

    ほかのディレクトリの識別子は覚えない。browse は、単位の中で、自分で名前を消し、付け替え、作り直す
    （tmp-N、old-N、del-N、書き出し先）ので、名前の識別子は単位の中でも変わる（設計の 6.1）。
    結論（その名前か、その解いたパスが、Wiki のルートでもその下でもない）は、名前を作り直しても変わらない。
    作り直す名前は、領分の根より下で、リンクを通らずに届き、親が同じだからである（設計の 3.2）。
    """

    def __init__(self, root):
        self.root = None if root is None else os.fspath(root)
        self.root_id = None
        self.root_chain = None
        self.ok = set()          # 確かめた名前
        self.ok_real = set()     # 確かめた解いたパス（そのパスも、その親も、Wiki のルートでない）
        self.ids = {}

    def ident(self, path):
        if "cache_ids_by_name" in MUTANTS:
            # 対照: 8 版目の初めの形（7 版目まで）。名前ごとに識別子を覚え、取り直さない
            if path not in self.ids:
                self.ids[path] = ident(path)
            return self.ids[path]
        return ident(path)

    def _root(self):
        if self.root_chain is None:
            p = x("realpath", self.root)
            ids = []
            while True:
                ids.append(self.ident(p))
                parent = os.path.dirname(p)
                if parent == p:
                    break
                p = parent
            self.root_id = ids[0]
            self.root_chain = set(ids)

    def _under_root(self, r, rid):
        """r（解いたパス。識別子は rid）か、その親のどれかが、Wiki のルートなら True。確かめた解いたパスに着けば止める。"""
        seen, p, pid = [], r, rid
        while p not in self.ok_real:
            if pid == self.root_id:
                return True
            seen.append(p)
            parent = os.path.dirname(p)
            if parent == p or parent in self.ok_real:
                break
            p, pid = parent, self.ident(parent)
        self.ok_real.update(seen)
        return False

    def place(self, directory):
        """directory（今あるディレクトリ）の中に名前を足す、変える、消すことができるか。Wiki のルートかその下なら Stop。

        directory そのものを見て、祖先にはさかのぼらない。書き込みの口は、どれも親がなければ成り立たないので、
        「ない」の答えは、そのまま失敗にする。「ない」という答えから、あとの書き込みが安全だと決めない（設計の 6.1）。
        覚えるのは、あると見て、識別子を取ったディレクトリだけである。
        """
        if "no_root_guard" in MUTANTS or directory in self.ok:
            return
        self._root()
        p = directory
        if "climb_on_absent" in MUTANTS:
            # 対照: 6 版目の初めの形。「ない」なら祖先にさかのぼり、祖先で確かめた結論を、ないと答えた名前に残す
            while kind(p) == "absent":
                parent = os.path.dirname(p)
                if parent == p:
                    raise failure(Unknown, "今ある祖先がない", directory)
                p = parent
        else:
            k = kind(p)
            if k == "absent":
                raise failure(Absent, "lstat: 書き込む場所がない", p)
            if k not in ("dir", "link"):
                raise failure(Unknown, "lstat: 書き込む場所がディレクトリでない", p)
        r = x("realpath", p)
        rid = self.ident(r)
        if rid != self.ident(p):
            raise failure(Unknown, "realpath: 解いたパスの識別子が違う", p)
        if self._under_root(r, rid):
            raise Stop(f"Wiki のルートの下には書かない: {os.path.basename(directory)}")
        self.ok.add(directory)

    def not_root_ancestor(self, path):
        """path（今あるディレクトリ）が、Wiki のルートか、その祖先なら Stop。"""
        if "no_root_guard" in MUTANTS:
            return
        self._root()
        if self.ident(x("realpath", path)) in self.root_chain:
            raise Stop(f"Wiki のルートか、その祖先は動かさない: {os.path.basename(path)}")


G = Guard(None)


def w(name, *args):
    """書き込みの口。対象の場所を確かめてから、x() を呼ぶ（設計の 6.1）。"""
    if name in ("mkdir", "open_excl", "open_lock", "unlink"):
        G.place(os.path.dirname(args[0]))
    elif name == "rmdir":
        G.place(os.path.dirname(args[0]))
        if kind(args[0]) == "dir":
            G.not_root_ancestor(args[0])
    elif name in ("rename", "replace"):
        src, dst = args[:2]
        G.place(os.path.dirname(src))
        G.place(os.path.dirname(dst))
        if kind(src) == "dir":
            G.not_root_ancestor(src)
    return x(name, *args)


# ---------------------------------------------------------------------------
# 読む、作る、消す
# ---------------------------------------------------------------------------

def _close(fd):
    """読み終えたファイルとロックのファイルを閉じる。失敗は捨てる（閉じれば OS が外し、結果を変えない。設計の 9.2）。"""
    try:
        X.close(fd)
    except OSError:
        pass


def read_file(path) -> bytes:
    """ファイルの中身を読む。ないなら Absent、読めなければ Unknown。"""
    fd = x("open_read", path)
    try:
        chunks = []
        while True:
            chunk = x("read", fd, 1 << 20)
            if not chunk:
                return b"".join(chunks)
            chunks.append(chunk)
    finally:
        _close(fd)


def read_file_capped(path, limit: int) -> bytes:
    """ファイルの中身を limit バイトまで読む。超えれば TooLarge、ないなら Absent、読めなければ Unknown。"""
    fd = x("open_read", path)
    try:
        chunks = []
        total = 0
        while True:
            chunk = x("read", fd, min(1 << 20, limit + 1 - total))
            if not chunk:
                return b"".join(chunks)
            chunks.append(chunk)
            total += len(chunk)
            if total > limit:
                raise TooLarge(f"{limit} バイトを超えた")
    finally:
        _close(fd)


def create_file(path, data: bytes, mode: int = 0o644) -> None:
    """排他で作る。今あるファイルは開かない。短い書き込みは、書き終わるまで続ける。"""
    fd = w("open_excl", path, mode)
    try:
        view = memoryview(data)
        while view:
            written = x("write", fd, view)
            view = view[written:]
    except BaseException:
        _close(fd)
        raise
    if "swallow_close" in MUTANTS:
        _close(fd)
        return
    x("close", fd)      # 書いたあとの close の失敗は、書けなかったこととして扱う（設計の 3.2）


def remove_tree(path) -> None:
    """領分の中のものを消す。リンクはたどらず、リンクそのものを外す。属性は変えない。分からなければ止まる。"""
    k = kind(path)
    if k == "absent":
        return
    if k == "link":
        if "fallback_rmdir" in MUTANTS:
            try:
                w("unlink", path)
            except Unknown:
                w("rmdir", path)      # 対照: 0.10.0 と 6 版目の初めの規則の形（どの失敗も rmdir で試し直す）
            return
        # os.unlink は、Windows でもジャンクションとディレクトリのリンクを外す。失敗しても、別の口で試し直さない（設計の 3.2）
        w("unlink", path)
        return
    if k == "dir":
        # 世代の一覧は最後に消す。途中で止まった世代が一覧を持ったまま残る形を、del-N に付け替える規則が
        # 戻す候補から外す（設計の 6.2）
        for name in sorted(listdir(path), key=lambda n: n == MANIFEST):
            remove_tree(os.path.join(path, name))
        w("rmdir", path)
        return
    try:
        w("unlink", path)
    except Unknown:
        if "chmod_on_delete" not in MUTANTS:
            raise
        X.chmod(path, 0o666)          # 対照: 属性を変えて消す
        w("unlink", path)


def move(src, dst) -> None:
    """名前を付け替える。先があれば、付け替えない。"""
    if kind(dst) != "absent":
        raise failure(Unknown, "rename: 付け替える先がある", dst)
    w("rename", src, dst)


def replace_file(path, data: bytes, mode: int = 0o644) -> None:
    """領分の中のファイルを置き換える。前の残りの .new を消し、.new を排他で作り、置き換える。"""
    new = path + ".new"
    remove_tree(new)
    create_file(new, data, mode)
    w("replace", new, path)


def read_text(path) -> "str | None":
    """領分の中の通常のファイルを読む。ないか、通常のファイルでないか、UTF-8 でなければ None。読めなければ Unknown。

    名前がリンクなら読まない（リンクの先の値を、持ち主の証や記録にしない。設計の 6.2）。
    """
    if kind(path) != "file":
        return None
    try:
        return read_file(path).decode("utf-8")
    except Absent:
        return None
    except UnicodeDecodeError:
        return None


# ---------------------------------------------------------------------------
# 領分（設計の 2.3、6.2）
# ---------------------------------------------------------------------------

def use_territory(path, marker, owner=None, lock_name=None, mode=0o777):
    """目印があるか、空なら、領分として使う。目印がなく、空でもないディレクトリは、使わない。

    owner を渡すと、目印に Wiki のルートの識別子を書き、使うたびに照らす。違えば、領分のロックが空いて
    いるときだけ、警告を出して引き継ぐ。ロックが取られていれば（別の Wiki が使っている）、止まる。
    目印の名前がリンクなら、読まずに、持ち主が違うものとして扱う（持ち主を照らさない --out の作業用でも、
    リンクを目印のファイルに置き換えて警告する。設計の 6.2）。
    """
    k = kind(path)
    if k == "absent":
        _mkdir_shared(path, mode)
        k = "dir"
    if k != "dir":
        raise Stop(f"ディレクトリでない（リンクを含む）: {os.path.basename(path)}")
    entries = listdir(path)
    marker_path = os.path.join(path, marker)
    content = (owner or "").encode("utf-8")
    if marker not in entries:
        if entries:
            raise Stop(f"目印がなく、空でもないので使わない: {os.path.basename(path)}")
        try:
            _put_marker(marker_path, content)
            return
        except Unknown as e:
            # ほかの browse が同時に目印を置いた（排他で作る口が「もうある」で失敗した）。目印のある領分として続ける
            if e.os_error is not FileExistsError:
                raise
        entries = listdir(path)
    _check_marker(path, marker_path, marker, entries, content, owner, lock_name)


def _put_marker(marker_path, content):
    """目印を置く。"""
    if "swallow_marker_failure" in MUTANTS:
        try:
            create_file(marker_path, content)
        except Unknown:
            if kind(marker_path) != "file":     # 5 版目の試作の形: ファイルがあれば失敗を捨てる
                raise
    elif "warn_on_marker_close" in MUTANTS:
        try:
            create_file(marker_path, content)
        except Unknown as e:
            warn(f"目印を書けなかった（{e}）")      # 対照: 確定の前の失敗を、警告して続ける
    else:
        create_file(marker_path, content)


def _check_marker(path, marker_path, marker, entries, content, owner, lock_name):
    """目印のある領分を使う前の確かめ（持ち主と、目印の名前のリンク）。"""
    if "refuse_unknown_entries" in MUTANTS:
        # 3 版目の規則: 記録と、ロックと、目印のほかの項目があれば使わない（置き換えの一時ファイルも拒む）
        extra = [e for e in entries if e != marker and e not in STATE_KNOWN and e != "build.lock"
                 or e.endswith(".new")]
        if extra:
            raise Stop(f"決まった名前のほかの項目がある: {extra[0]}")
    marker_kind = kind(marker_path)
    if owner is None or "skip_owner" in MUTANTS:
        if marker_kind == "link" and lock_name is not None and "skip_owner" not in MUTANTS:
            _replace_marker(path, marker_path, content, lock_name, "目印がリンクだったので、ファイルに置き換えた")
        return
    current = read_text(marker_path) if marker_kind == "file" else None
    if current != owner:
        _replace_marker(path, marker_path, content, lock_name,
                        "目印がリンクだったので、ファイルに置き換えた" if marker_kind == "link"
                        else "別の Wiki が使っていた場所を引き継いだ")


def _replace_marker(path, marker_path, content, lock_name, message):
    probe = Lock(os.path.join(path, lock_name))
    if not probe.try_acquire():
        raise Stop("別の Wiki が、同じ場所を使っている")
    try:
        replace_file(marker_path, content)
        warn(message)
    finally:
        probe.release()


class Lock:
    """OS のファイルのロック。プロセスが止まれば OS が外す。ロックのファイルは消さない。"""

    def __init__(self, path):
        self.path = path
        self.fd = None

    def try_acquire(self) -> bool:
        if self.fd is not None:
            return True
        # 領分の中のロックの名前に、利用者が置いたリンクがあれば、たどらずに外してから作る（設計の 6.2）。
        # 外すかどうかは、見た種類で決める。種類の答えが誤っていても、ロックの口がリンクをたどらずに失敗する。
        if kind(self.path) == "link":
            remove_tree(self.path)
        fd = w("open_lock", self.path)
        try:
            got = x("try_lock", fd)
        except BaseException:
            _close(fd)
            raise
        if not got:
            _close(fd)
            return False
        self.fd = fd
        return True

    def acquire(self, wait_seconds: float, interval: float = 0.2) -> bool:
        deadline = time.monotonic() + wait_seconds
        while not self.try_acquire():
            if time.monotonic() >= deadline:
                return False
            time.sleep(interval)
        return True

    def release(self) -> None:
        if self.fd is not None:
            try:
                X.unlock(self.fd)
            except OSError:
                pass          # 閉じれば、OS が外す（設計の 3.1）
            _close(self.fd)
            self.fd = None


def lock_held(path) -> bool:
    """名前が通常のファイルのロックを、作らずに開いて、ほかが持っているかを確かめる。ないかリンクなら偽。

    stop と動いているかの確かめは、何も作らない（設計の 6.2、7.1）。動いているサーバーは、通常のファイルの
    ロックを持つ。分からなければ Unknown。
    """
    if kind(path) != "file":
        return False
    try:
        fd = x("open_lock", path, False)
    except Absent:
        return False
    try:
        got = x("try_lock", fd)
        if got:
            try:
                X.unlock(fd)
            except OSError:
                pass
        return not got
    finally:
        _close(fd)


def enter_root(root_dir, create) -> bool:
    """領分の根（<data_dir>/browse）に入る。根があれば True、なければ False（create なら作って True）。

    <data_dir> は、どうたどって届いても、利用者が browse にデータを置かせる場所である（指定。設計の 2.3）。
    領分は、そこにある実の browse ディレクトリと、その下でリンクを通らずに届くものである。根の名前そのものが
    リンクか、ディレクトリでなければ、その先は利用者が指した場所でないので、使わずに止まる。
    根より上（<data_dir> とその祖先）は、利用者が指した場所への道で、リンクでもよい。ないものだけを作る。
    """
    if "enter_root_unchecked" in MUTANTS:
        # 対照: 7 版目の形。今ある根は、種類を見ずに使う（ジャンクションの先を領分として扱う）
        if kind(root_dir) == "absent" and not create:
            return False
        if create:
            ensure_dirs(root_dir)
        return True
    k = kind(root_dir)
    if k == "absent":
        if not create:
            return False
        ensure_dirs(os.path.dirname(root_dir))
        _mkdir_shared(root_dir)
        return True
    if k != "dir":
        raise Stop(f"browse のデータの場所がディレクトリでない（リンクを含む）。使わずに止める: {root_dir}")
    return True


def ensure_dirs(path) -> None:
    """ない祖先を、上から順に作る（<data_dir> とその上）。今ある祖先は、リンクでもそのまま通る。"""
    missing = []
    p = path
    while kind(p) == "absent":
        missing.append(p)
        parent = os.path.dirname(p)
        if parent == p:
            raise failure(Unknown, "今ある祖先がない", path)
        p = parent
    for d in reversed(missing):
        _mkdir_shared(d)


def _mkdir_shared(path, mode=0o777) -> None:
    """ほかの browse も同時に作りうるディレクトリ（<data_dir> とその祖先、領分の根）を作る。

    作る口が「もうある」で失敗し、名前そのものが実のディレクトリになっていれば、ほかの browse が先に作ったものとして
    使う（0.10.0 と同じ。初めての 2 つの書き出しが同時に走る場合）。種類を見るだけで、別の口で作り直さない。
    """
    try:
        w("mkdir", path, mode)
    except Unknown as e:
        if e.os_error is not FileExistsError or kind(path) != "dir":
            raise
        return
    CREATED.append(path)


# この実行で作ったディレクトリ（<data_dir> とその祖先、領分の根、状態のディレクトリ）。拒むときに取り除いて戻す
CREATED: list = []


def _rollback(start) -> None:
    """この実行で作ったディレクトリのうち、start より後に作ったものを、新しいほうから取り除く。

    拒むときに、拒んだ実行が何も残さないようにする（実装の 5 回目のレビューの重大 1。作る前の判定は、まだない名前の
    別名（Windows の 8.3 の短い名前など）を見分けられない）。取り除くのは空のディレクトリだけで、`rmdir` は空で
    なければ失敗する。ほかのプロセスが中に何かを置いていれば、そこで止めて残し、警告を出す。
    """
    if "no_rollback" in MUTANTS:
        return
    made = CREATED[start:]
    del CREATED[start:]
    for path in reversed(made):
        try:
            w("rmdir", path)
        except (Unknown, Absent, Stop) as e:
            warn(f"拒む前に作ったディレクトリを取り除けなかったので残す: {path}（{e}）")
            return


def _enter_root_then_check(browse_root, check) -> None:
    """領分の根に入り（なければ作り）、作ったあとの場所で check を行う。check が拒めば、この実行で作ったものを
    取り除いてから拒む。作る前の判定で止められなかった重なり（別名で届く場所）も、何も残さずに止まる。"""
    start = len(CREATED)
    enter_root(browse_root, create=True)
    try:
        check()
    except Stop:
        _rollback(start)
        raise


# ---------------------------------------------------------------------------
# 世代と門（設計の 6.3）
# ---------------------------------------------------------------------------

def make_manifest(files: dict, seq: int) -> bytes:
    """一覧。その世代のファイルとディレクトリの名前、ファイルの大きさと SHA-256、記録のための通し番号。"""
    entries = {name: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
               for name, data in files.items()}
    dirs = sorted({"/".join(name.split("/")[:i]) for name in files for i in range(1, name.count("/") + 1)})
    return json.dumps({"published_seq": seq, "files": entries, "dirs": dirs}, sort_keys=True).encode("utf-8")


def read_manifest(directory) -> "dict | None":
    """一覧を読む。ないか、形が違えば None。読めなければ Unknown。"""
    text = read_text(os.path.join(directory, MANIFEST))
    if text is None:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("published_seq"), int):
        return None
    return data


def verify_generation(directory, manifest) -> "str | None":
    """世代の全体を、読んである一覧と照らす。合えば None、合わなければ理由を返す。調べられなければ Unknown。"""
    if manifest is None:
        return "一覧がない"
    files, dirs = manifest.get("files"), manifest.get("dirs")
    if not isinstance(files, dict) or not isinstance(dirs, list):
        return "一覧に名前がない（0.10.0 の書き出し。消してからやり直す）"
    seen = set()

    def walk(rel):
        for name in listdir(os.path.join(directory, *rel.split("/")) if rel else directory):
            child = f"{rel}/{name}" if rel else name
            k = kind(os.path.join(directory, *child.split("/")))
            if child == MANIFEST:
                continue
            if k == "dir" and child in dirs:
                seen.add(child)
                reason = walk(child)
                if reason:
                    return reason
            elif k == "file" and child in files and isinstance(files[child], dict):
                data = read_file(os.path.join(directory, *child.split("/")))
                if hashlib.sha256(data).hexdigest() != files[child].get("sha256"):
                    return f"中身が違う: {child}"
                seen.add(child)
            else:
                return f"一覧にない、または種類が違う: {child}"
        return None

    reason = walk("")
    if reason:
        return reason
    missing = (set(files) | set(dirs)) - seen
    return f"一覧にあるものがない: {sorted(missing)[0]}" if missing else None


def out_state(out, verify):
    """('absent' | 'empty' | 'generation' | 'foreign' | 'present', 理由, 通し番号)。

    verify が偽（既定の書き出し先）なら、前の世代を読まない。'present' を返す。
    一覧は 1 度だけ読み、判定にも通し番号にも、その 1 度の結果を使う。
    """
    k = kind(out)
    if k == "absent":
        return "absent", None, 0
    if k != "dir" and (verify or "accept_out_link" not in MUTANTS):
        # 名前そのものがディレクトリでない（リンクを含む）。--out も既定も、門で止まる（設計の 6.2、6.3）。
        # 書き出しの始めの確かめと同じ決まりである。始めの答えが誤っても、ここで同じ決まりが止める
        return "foreign", "ディレクトリでない（リンクを含む）", 0
    if not verify and "default_verifies" not in MUTANTS:
        if k == "dir" and not listdir(out):
            return "empty", None, 0
        return "present", None, 0
    if not listdir(out):
        return "empty", None, 0
    manifest = read_manifest(out)
    seq = manifest["published_seq"] if manifest is not None else 0
    reason = verify_generation(out, manifest)
    return ("generation", None, seq) if reason is None else ("foreign", reason, seq)


def _number(name) -> int:
    try:
        return int(name.split("-", 1)[1])
    except (IndexError, ValueError):
        return 0


def _numbered(name, *prefixes) -> bool:
    """name が、browse の番号の付いた名前（tmp-N、old-N、del-N）か。番号のないものは、知らない項目として残す
    （設計の 6.2。実装の 2 回目のレビューの軽微）。"""
    head, sep, tail = name.partition("-")
    return bool(sep) and head in prefixes and tail.isdigit() and tail.isascii()


def _planned(path):
    """作られる予定の場所。(今ある、いちばん近い祖先の解いたパスから根までの識別子の並び, まだない名前の並び)。

    書き出し先も browse のデータの場所も、まだないことがある。まだない部分にはリンクがない（ないものはリンクでも
    ない）ので、今ある祖先の識別子と、まだない名前の並びで、場所が決まる（実装の 2 回目のレビューの重大 1）。
    """
    tail = []
    p = path
    while kind(p) == "absent":
        parent = os.path.dirname(p)
        if parent == p:
            raise failure(Unknown, "今ある祖先がない", path)
        tail.insert(0, os.path.basename(p))
        p = parent
    r = x("realpath", p)
    chain = []
    while True:
        chain.append(ident(r))
        parent = os.path.dirname(r)
        if parent == r:
            break
        r = parent
    return chain, tail


def _within(inner, outer) -> bool:
    """作られる予定の場所 inner が、outer と同じか、その中か。

    outer が今あれば、inner の今ある祖先のどれかが outer なら中である（inner のまだない部分は、outer の中にしか
    できない）。outer がまだなければ、inner も同じ今ある祖先の下で、まだない名前の並びが outer の並びで始まるとき
    だけ中である。名前は、大文字と小文字を区別しないファイルシステムに合わせて同一視する。重なりを広く取るのは、
    これが守りではなく、拒む判定だからである（拒みすぎても、何も変えない）。
    """
    inner_chain, inner_tail = inner
    outer_chain, outer_tail = outer
    if not outer_tail:
        return outer_chain[0] in inner_chain
    if inner_chain[0] != outer_chain[0] or len(inner_tail) < len(outer_tail):
        return False
    return [n.casefold() for n in inner_tail[:len(outer_tail)]] == [n.casefold() for n in outer_tail]


def _check_not_nested(place, own=None) -> None:
    """browse が作る場所（領分の根、書き出し先、作業用と状態のディレクトリ）を、ほかの browse のディレクトリ（目印を
    持つディレクトリ）の中に置かない（設計の 6.1 の入れ子）。

    作られる予定の場所そのもの（今あれば）と、その今ある祖先から根までの、解いたパスのそれぞれに、目印があるかを見る。
    場所そのものに置いてよい目印は、その場所の種類の目印（own）だけである。書き出し先は世代の一覧、作業用は
    `.browse-work`、状態のディレクトリは `.browse-server`、領分の根は、どれも置かない（実装の 3 回目と 4 回目の
    レビューの重大 1。データの場所が、ほかの世代の中にあった、ほかの世代そのものだった）。
    """
    p = place
    while kind(p) == "absent":
        parent = os.path.dirname(p)
        if parent == p:
            raise failure(Unknown, "今ある祖先がない", place)
        p = parent
    if p == place:
        for marker in MARKERS:
            if marker != own and kind(os.path.join(place, marker)) != "absent":
                raise Stop(f"ほかの browse のディレクトリを、別の目的で使わない: {place}")
        p = os.path.dirname(place)
    p = x("realpath", p)
    while True:
        for marker in MARKERS:
            if kind(os.path.join(p, marker)) != "absent":
                raise Stop(f"ほかの browse のディレクトリの中には作らない: {place}")
        parent = os.path.dirname(p)
        if parent == p:
            return
        p = parent


def _check_nesting(out, browse_root, default=False) -> None:
    """browse が作る場所を入れ子にしない（設計の 6.1 の入れ子。0.10.0 と同じ）。

    - 領分の根、書き出し先、作業用のディレクトリを、ほかの browse のディレクトリの中に作らない。
    - --out の書き出し先と作業用のディレクトリを、browse のデータの場所と重ねない（中にも、含むにもしない）。

    守りではない。入れ子にすると、外側の世代が「一覧にない項目がある」として次の書き出しで止まるので、先に知らせる。
    何も作る前に呼ぶ。どの場所も、まだなければ、作られる予定の場所で照らす。
    """
    for place, own in ((browse_root, None), (out, MANIFEST), (out + ".browse-work", WORK_MARKER)):
        _check_not_nested(place, own)
    if default:
        return
    data = _planned(browse_root)
    for place in (out, out + ".browse-work"):
        planned = _planned(place)
        if _within(planned, data) or _within(data, planned):
            raise Stop(f"--out は、browse のデータの場所（{browse_root}）と重ならない場所にする")


def _check_out(out) -> None:
    """書き出し先そのものとその親を確かめる（設計の 6.1、6.4 の 1）。書き込みの口も確かめるが、ここで止めれば作業用も
    作らない。書き出し先の名前そのものが、ないか実のディレクトリでなければ止まる。"""
    G.place(os.path.dirname(out))
    k = kind(out)
    if k == "dir":
        G.not_root_ancestor(out)
    elif k != "absent" and "accept_out_link" not in MUTANTS:
        raise Stop(f"書き出し先がディレクトリでない（リンクを含む）: {out}")


def build(root, out, files: dict, default: bool, owner: str, browse_root, report_text: str = "",
          lock_wait: float = COMMON_LOCK_WAIT) -> int:
    """静的の書き出し（設計の 6.4）。0 を返せば、書き出し先は新しい世代である。Stop と Unknown は、前のままで止まる。

    files は {出力の / 区切りの相対パス: 中身のバイト列}。report_text は、確定のあとに標準出力へ出す知らせである。

    拒むかどうかの判定（書き出し先とその親、入れ子、browse のデータの場所との重なり）は、何かを作る前に済ませる。
    拒む書き出し先と、Wiki のルートと重なる書き出し先では、砂場の全体が変わらない（設計の 9.1）。既定の書き出し先は、
    親が領分の根なので、根に入ってから確かめる（根を作る口も、Wiki のルートとの重なりを確かめる）。
    """
    global G
    G = Guard(root)
    CREATED.clear()
    out, browse_root = os.fspath(out), os.fspath(browse_root)
    work = out + ".browse-work"

    def check():
        _check_out(out)
        _check_nesting(out, browse_root, default)
    if default:
        _check_not_nested(browse_root)
    if default or "enter_root_first" in MUTANTS:     # 対照: 実装の 1 回目の形（--out も、根に入ってから確かめる）
        if "enter_root_first" in MUTANTS:
            enter_root(browse_root, create=True)
            check()
        else:
            _enter_root_then_check(browse_root, check)
    else:
        # 作る前に判定し、--out の書き出しも根の共通のロックを取るので根に入り、作ったあとの場所でもう一度判定する
        # （設計の 6.4 の 1）。作ったあとの判定で拒めば、作ったものを取り除いて戻す。どちらも、共通のロックの
        # ファイルを作る前に行うので、取り除くのは空のディレクトリだけである
        check()
        _enter_root_then_check(browse_root, check)
    common = Lock(os.path.join(browse_root, "build.lock"))
    if not common.acquire(lock_wait):
        raise Stop("ほかの書き出しが終わらない。終わってからやり直す")
    try:
        # ほかの書き出しの結果（入れ子にしようとした外側の世代など）に依る判定は、共通のロックの中でもう一度行う。
        # ロックの前の判定は、作る前に止めるためで、ほかの書き出しと並んで走りうる（0.10.0 と同じ）
        _check_out(out)
        _check_nesting(out, browse_root, default)
        use_territory(work, WORK_MARKER, owner=owner if default else None, lock_name="build.lock")
        lock = Lock(os.path.join(work, "build.lock"))
        if not lock.try_acquire():
            raise Stop("同じ書き出し先に、ほかの書き出しが動いている")
        try:
            return _build_locked(out, work, files, default, report_text)
        finally:
            lock.release()
    finally:
        common.release()


def _discard(work, names) -> None:
    """領分の残りを消す。消せなければ、警告して残す。"""
    for name in names:
        path = os.path.join(work, name)
        try:
            if name.startswith("old-") and "delete_in_place" not in MUTANTS:
                target = os.path.join(work, "del-" + name[4:])
                move(path, target)
                path = target
            remove_tree(path)
        except (Unknown, Absent, Stop) as e:
            if "coarse_warning" in MUTANTS:
                warn(f"消せなかったので残す: {name}（{e}）")      # 対照: 6 版目の初めの形（付け替える前の名前だけ）
            elif "silent_post_commit" not in MUTANTS:
                # 残した項目の今の名前（付け替えたあとなら del-N）と、失敗した口とその対象を書く（設計の 6.2）
                failed = getattr(e, "path", None)
                target = os.path.relpath(failed, work).replace(os.sep, "/") if failed else "?"
                warn(f"消せなかったので残す（次の書き出しで消す）: {os.path.basename(path)}（{target} の {e}）")


def _build_locked(out, work, files, default, report_text) -> int:
    # 2. 作業用の残りを消す
    entries = listdir(work)
    leftover = ("tmp", "del", "old") if "discard_old_first" in MUTANTS else ("tmp", "del")   # 対照: 退避の世代も消す
    _discard(work, [n for n in entries if _numbered(n, *leftover) or n in LEGACY])
    olds = [n for n in listdir(work) if _numbered(n, "old")]
    state, reason, _seq = out_state(out, verify=not default)

    # 3. 途中で止まった入れ替えから、最後に退避した世代を戻す。番号は、作業用にあるどの名前よりも大きく取るので、
    # 作業用にある old-N のあいだでは、番号の大きいほうが新しい。一覧（published_seq）には頼らない。
    if state in ("absent", "empty") and olds:
        if "recover_by_published_seq" in MUTANTS:
            seqs = {n: (read_manifest(os.path.join(work, n)) or {}).get("published_seq", 0) for n in olds}
            best = max(olds, key=lambda n: seqs[n])
        else:
            best = max(olds, key=_number)
        restored = _restorable(os.path.join(work, best), default)
        if restored is not None:
            if state == "empty":
                w("rmdir", out)
            move(os.path.join(work, best), out)
            warn(f"前の書き出しが途中で止まっていたので、最後に公開した世代を戻した（{best}）")
            if default or restored[0] == "unchecked":
                state, reason, _seq = out_state(out, verify=not default)
            else:
                state, reason, _seq = restored      # 門の読み取りは、戻す前の 1 度だけ（設計の 6.3）

    # 4. 門: 書き出し先が browse の書き出しと確かめられなければ、止まる。既定の書き出し先は領分なので、通さない。
    if state == "foreign" and "skip_gate" not in MUTANTS:
        raise Stop(f"書き出し先に、browse が作っていないものがある（{reason}）。書き出し先を確かめる: {out}")

    # 5. 通し番号は、作業用にある名前の番号だけで決める
    used = [_number(n) for n in listdir(work) if _numbered(n, "tmp", "old", "del")]
    seq = max(used, default=0) + 1

    # 6. 世代を作る。7. 入れ替える
    tmp = os.path.join(work, f"tmp-{seq}")
    try:
        w("mkdir", tmp)
        create_file(os.path.join(tmp, MANIFEST), make_manifest(files, seq))
        for name in sorted(files):
            parts = name.split("/")
            for i in range(1, len(parts)):
                sub = os.path.join(tmp, *parts[:i])
                if kind(sub) == "absent":
                    w("mkdir", sub)
            create_file(os.path.join(tmp, *parts), files[name])
        old = None
        if state == "empty":
            w("rmdir", out)
        elif state != "absent":
            old = os.path.join(work, f"old-{seq}")
            move(out, old)
        try:
            move(tmp, out)              # 確定の点
        except (Unknown, Absent):
            if old is not None:
                try:
                    move(old, out)
                except (Unknown, Absent):
                    pass                # 次の書き出しが戻す
            raise
    except (Unknown, Absent, Stop):
        try:
            remove_tree(tmp)
        except (Unknown, Absent, Stop):
            pass                        # 片付けの失敗で、元の失敗を隠さない。残りは次の書き出しが消す
        raise

    # 8〜9. 確定のあと。どの失敗も、単位を失敗にしない（設計の 7）。片付けと知らせを 1 つの境界で囲む。書き込みの
    # 守りの Stop（片付けが Wiki のルートの祖先を動かそうとした、など）や、知らせの出力の ValueError も、警告にする
    # （実装の 2 回目のレビューの重大 2）
    if MUTANTS & {"commit_then_fail", "raise_post_listdir", "report_fails_unit"}:
        _after_commit(work, report_text)       # 対照: 確定のあとの失敗を、単位の失敗にする形
        return 0
    try:
        _after_commit(work, report_text)
    except Exception as e:  # noqa: BLE001  確定のあとの境界
        warn(f"確定のあとの片付けか知らせに失敗した（{type(e).__name__}: {e}）。新しい世代は書き出してある")
    return 0


def _after_commit(work, report_text) -> None:
    leftovers = [n for n in _listdir_after_commit(work) if _numbered(n, "old")]
    before = len(WARNINGS)
    _discard(work, leftovers)
    if "commit_then_fail" in MUTANTS and len(WARNINGS) > before:
        raise Unknown("確定のあとの片付けに失敗した")
    report(report_text)


def _restorable(path, default):
    """途中で止まった入れ替えから戻せる世代か（設計の 6.4 の 3）。戻せれば out_state の形の結果、戻せなければ None。

    戻すのは、名前そのものが実のディレクトリで、--out の書き出し先なら、その場で門（6.3）を通るものだけである。
    戻せないものは、戻さずに残し、確定のあとの片付けで、ほかの old-N と一緒に消す（リンクは、たどらずに外す）。
    既定の書き出し先は、前の世代を読まないので、種類だけを見る。
    """
    if "recover_unchecked" in MUTANTS:
        return ("unchecked", None, 0)       # 対照: 8 版目の初めの形。確かめずに戻し、付け替えたあとで門を通す
    if kind(path) != "dir":
        return None
    if default:
        return ("present", None, 0)
    result = out_state(path, verify=True)
    return result if result[0] == "generation" else None


def report(text: str) -> None:
    """知らせを出す。確定のあとなので、失敗しても終了コードを変えない（設計の 7）。"""
    if not text:
        return
    try:
        x("stdout_write", text)
    except (Unknown, Absent) as e:
        if "report_fails_unit" in MUTANTS:
            raise
        warn(f"知らせを出せなかった（{e}）")
    except ValueError as e:      # 閉じた標準出力（通信の失敗）
        if "report_fails_unit" in MUTANTS:
            raise
        warn(f"知らせを出せなかった（{type(e).__name__}）")


def _listdir_after_commit(work):
    """確定のあとの一覧。作れなければ、片付けをあきらめて警告する（単位は失敗にしない）。"""
    if "raise_post_listdir" in MUTANTS:
        return listdir(work)        # 対照: 確定のあとの一覧の失敗を、単位の失敗にする
    try:
        return listdir(work)
    except (Unknown, Absent) as e:
        warn(f"作業用のディレクトリの一覧を作れない（{e}）。残りは次の書き出しで消す")
        return []


# ---------------------------------------------------------------------------
# サーバーの記録（設計の 7.1）
# ---------------------------------------------------------------------------

class Server:
    def __init__(self, state_dir, lock, owner, root, browse_root):
        self.state_dir, self.lock, self.owner, self.root = state_dir, lock, owner, root
        self.browse_root = browse_root


def _enter_state(root, browse_root, state_dir, owner, create=False) -> bool:
    """状態のディレクトリに触れる前の確かめ（設計の 6.2、7.1）。使えば True、使う状態のディレクトリがなければ False。

    起動（create）だけは、ない祖先と領分の根を上から作り、目印を置く。stop と動いているかの確かめは、何も作らない。
    根か状態のディレクトリがないか、状態のディレクトリが目印のない空のディレクトリなら「動いていない」（False）。
    目印がなく、空でもなければ止まる。根か状態のディレクトリの名前がリンクなら、どの操作も止まる。
    """
    global G
    G = Guard(root)
    CREATED.clear()
    if create:
        _check_not_nested(browse_root)
        _enter_root_then_check(browse_root, lambda: _check_not_nested(state_dir, SERVER_MARKER))
    elif not enter_root(browse_root, create):
        return False
    if create:
        # 状態のディレクトリと記録は、ほかの利用者に読ませない（トークンを持つ。POSIX の権限。0.10.0 と同じ）
        use_territory(state_dir, SERVER_MARKER, owner=owner, lock_name="server.lock", mode=0o700)
        return True
    k = kind(state_dir)
    if k == "absent":
        return False
    if k != "dir":
        raise Stop(f"サーバーの状態のディレクトリがディレクトリでない（リンクを含む）: {state_dir}")
    entries = listdir(state_dir)
    if SERVER_MARKER not in entries:
        if entries:
            raise Stop(f"目印がなく、空でもないので使わない: {state_dir}")
        return False
    return True


def read_record(state_dir) -> "dict | None":
    """記録を読む。ないか、形が違えば None。読めなければ Unknown。"""
    text = read_text(os.path.join(state_dir, "server.json"))
    if text is None:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def browse_filter_secret(state_dir) -> bytes | None:
    """状態のディレクトリのロックを持つ起動処理だけが、絞り込み用の鍵を読むか作る。"""
    path = os.path.join(state_dir, FILTER_KEY_FILE)
    try:
        found = kind(path)
        if found == "file":
            try:
                key = read_file_capped(path, 32)
            except TooLarge:
                key = b""
            if len(key) == 32:
                return key
        elif found != "absent":
            return None
        key = secrets.token_bytes(32)
        replace_file(path, key, 0o600)
        return key
    except (Absent, Unknown):
        return None


def _record_while_locked(state_dir):
    """ロックが取られているときに記録を読む。(記録か None, 読めなかった Unknown か None) を返す。

    記録を読めない（分からない）なら、ロックがあるので「動いているが、届かない」とし、呼ぶ側が待つ（設計の 7.1）。
    サーバーが記録を消している途中（Windows で、名前が削除待ちのあいだ）は、どの共有で開いても読めない。
    読めなかった答えは、ないこと（None）にしない。呼ぶ側は、待つあいだに読めた記録だけで続け、時間が切れたら、
    読めなかった理由を知らせる。
    """
    try:
        return read_record(state_dir), None
    except Unknown as e:
        return None, e


def serve_start(root, browse_root, state_dir, owner, make_record):
    """起動。('started', Server)、('reuse', 記録か None)、('unreadable', Unknown) のどれかを返す。別の Wiki のものなら Stop。

    ロックを取る、待ち受けを始める（make_record。記録の中身を返す）、記録を置き換える、の順にする。記録を
    書けなければ、ロックを離して失敗する（呼ぶ側が待ち受けを閉じる）。動いているサーバーがあれば、記録を返す
    （まだないなら None）。記録を読めなければ、読めなかった失敗を返す。どちらも、呼ぶ側が待つ（設計の 7.1）。
    """
    _enter_state(root, browse_root, state_dir, owner, create=True)
    lock = Lock(os.path.join(state_dir, "server.lock"))
    if not lock.try_acquire():
        rec, unreadable = _record_while_locked(state_dir)
        if unreadable is not None:
            return "unreadable", unreadable
        if rec is not None and rec.get("owner") != owner and "skip_owner" not in MUTANTS:
            raise Stop("動いているのは、別の Wiki のサーバーである。使い回さない")
        return "reuse", rec
    try:
        record = make_record()
        record = dict(record, owner=owner)
        replace_file(os.path.join(state_dir, "server.json"), json.dumps(record, ensure_ascii=False).encode("utf-8"),
                     0o600)
    except Unknown as e:
        if "warn_on_record_failure" not in MUTANTS:
            lock.release()
            raise
        warn(f"記録を書けなかった（{e}）")              # 対照: 起動の失敗を、警告して続ける
    except BaseException:
        lock.release()
        raise
    return "started", Server(state_dir, lock, owner, root, browse_root)


def serve_finish(server) -> None:
    """終了。待ち受けを閉じたあとに呼ぶ。記録を消し、ロックを離す。記録を消せなくても、ロックは離す。"""
    try:
        # 起動のときに確かめた名前でも、終了のときにもう一度、領分の根と状態のディレクトリを確かめてから触れる
        # （設計の 7.1。実装の 2 回目のレビューの重大 3。サーバーが動いているあいだに、名前がリンクに置き換わりうる）
        if _enter_state(server.root, server.browse_root, server.state_dir, server.owner):
            marker = os.path.join(server.state_dir, SERVER_MARKER)
            if (read_text(marker) if kind(marker) == "file" else None) != server.owner:
                raise Stop("状態のディレクトリの目印が、このサーバーのものでない")
            w("unlink", os.path.join(server.state_dir, "server.json"))
    except Absent:
        pass
    except (Unknown, Stop) as e:
        warn(f"記録を消せなかった（{e}）。次の起動が置き換える")
    finally:
        server.lock.release()


def probe_server(root, browse_root, state_dir, owner):
    """動いているか。('not-running', None)、('running', 記録か None)、('unreadable', Unknown) のどれかを返す。
    何も作らない（設計の 6.2、7.1）。

    真実はロックである。記録は手がかりで、Wiki のルートの識別子（owner）が今の Wiki と違えば、止める相手に
    しないで Stop にする。目印の持ち主が違い、ロックが取られていれば、別の Wiki が今使っている（Stop）。
    ロックが取られていて記録を読めなければ、'unreadable' で、動いているが届かない（呼ぶ側が待つ。設計の 7.1）。
    """
    if not _enter_state(root, browse_root, state_dir, owner):
        return "not-running", None
    if not lock_held(os.path.join(state_dir, "server.lock")):
        return "not-running", None
    marker = os.path.join(state_dir, SERVER_MARKER)
    current = read_text(marker) if kind(marker) == "file" else None
    if current != owner and "skip_owner" not in MUTANTS:
        raise Stop("動いているのは、別の Wiki のサーバーである。止めない")
    if "unreadable_record_fails" in MUTANTS:
        rec = read_record(state_dir)        # 対照: 0.18.0 までの形（stop が、置き換えの途中の記録で止まる）
    else:
        rec, unreadable = _record_while_locked(state_dir)
        if unreadable is not None:
            return "unreadable", unreadable
    if rec is not None and rec.get("owner") != owner and "skip_owner" not in MUTANTS:
        raise Stop("動いているのは、別の Wiki のサーバーである。止めない")
    return "running", rec


def remove_record(root, browse_root, state_dir, owner, instance) -> None:
    """stop が止めたサーバーの記録を消す（設計の 7.1。終了と stop は、記録を消す）。

    サーバーが終わり（ロックが空き）、記録がその instance のもので、持ち主が今の Wiki のときだけ消す。サーバー
    自身の終了が消せなかった記録（Windows で、読んでいるほかのプロセスがいると消せない）を残さないためである。
    何も作らない。消せなければ、警告を出して続ける（次の起動が置き換える）。
    """
    # サーバーは止まっている。ここから先は片付けなので、どの失敗も警告にする（設計の 7.1。実装の 4 回目のレビュー）
    try:
        if not _enter_state(root, browse_root, state_dir, owner):
            return
        if lock_held(os.path.join(state_dir, "server.lock")):
            return
        rec = read_record(state_dir)
        if rec is None or rec.get("instance") != instance or rec.get("owner") != owner:
            return
        w("unlink", os.path.join(state_dir, "server.json"))
    except Absent:
        pass
    except Exception as e:  # noqa: BLE001  止めたあとの片付けの境界
        warn(f"記録を消せなかった（{type(e).__name__}: {e}）。次の起動が置き換える")


# ---------------------------------------------------------------------------
# 読む側（設計の 4、5）
# ---------------------------------------------------------------------------

def walk_inputs(root, raw_root=None):
    """入力の一覧（設計の 4）。(entries, problem) を返す。

    entries は (種類, ディスク上の / 区切りの相対パス, 大きさ, 更新時刻) の並びで、ページ、索引、リンク、オントロジーの順。
    リンク（種類 "link"）は、走査がリンクなので読まなかった記事と記事までの道で、大きさは None、4 つ目はリンクの種類である。
    ページと索引の集合は、lint と同じ走査の関数（wiki_pages.walk_pages、walk_index_files）が決める。オントロジーは、
    層の stat で種類、大きさ、更新時刻を得る（ないなら入れない。調べられなければ、大きさと更新時刻を None にする）。
    problem は、名前の集合が分からないとき（走査が送出した、一覧を作れない場所、種類を調べられない項目）に、
    その理由の短い文字。そのときは全体を採らない（設計の 4.1）。
    """
    root = os.fspath(root)
    try:
        pages = wiki_pages.walk_pages(root)
        indexes = wiki_pages.walk_index_files(root)
        assets = wiki_pages.walk_assets(root)
    except OSError as e:
        return [], f"Wiki をたどれない（{type(e).__name__}）"
    if "drop_unlistable" not in MUTANTS:
        # walk_assets の "." は、ルートの一覧を作れなかったこと。ページの集合も分からないので、全体を採らない
        if pages.unlistable or indexes.unlistable or "." in assets.unlistable:
            return [], "一覧を作れないディレクトリがある"
        if pages.unknown or indexes.unknown:
            return [], "種類を調べられない項目がある"
    entries = [("page", f.rel, f.size, f.mtime_ns) for f in pages.files]
    entries += [("index", f.rel, f.size, f.mtime_ns) for f in indexes.files]
    # 記事か記事までの道がリンクなので、走査が読まなかったもの（ADR-0029）。読まず、診断に出す。4 つ目は種類
    entries += [("link", item["path"], None, item["kind"]) for item in wiki_pages.link_warnings(pages, indexes)]
    if "drop_ontology" not in MUTANTS:
        onto = wiki_pages.ONTOLOGY_REL if hasattr(wiki_pages, "ONTOLOGY_REL") else "graph/ontology.yaml"
        try:
            st = x("stat", os.path.join(root, *onto.split("/")))
        except Absent:
            st = None
        except Unknown:
            entries.append(("ontology", onto, None, None))
            st = None
        else:
            if NT and stat.S_ISBLK(st.st_mode):
                entries.append(("ontology", onto, None, None))
                st = None
        if st is not None and stat.S_ISREG(st.st_mode):
            entries.append(("ontology", onto, st.st_size, st.st_mtime_ns))
    # 図の svg（ADR-0030）は最後に足す。svg のない Wiki の一覧と印は、今までと同じになる。
    # svg は飾りなので、assets/ の一覧を作れなくても閲覧は止めない（入力でない最上位のディレクトリと同じ）。
    # 一覧を作れないことは、大きさのない "asset_dir" の項目で表す。写しはそれを読めない入力にし、一覧を
    # 作れるようになれば印が変わって作り直す。種類を調べられない svg は、大きさのない "asset" の項目にする
    # （オントロジーと同じ扱い。図の描画の設計の 6.1）。
    if wiki_pages.ASSETS_DIR in assets.unlistable or wiki_pages.ASSETS_DIR in assets.unknown:
        entries.append(("asset_dir", wiki_pages.ASSETS_DIR, None, None))
    found = [("asset", f.rel, f.size, f.mtime_ns) for f in assets.files]
    found += [("asset", rel, None, None) for rel in assets.unknown if rel != wiki_pages.ASSETS_DIR]
    entries += sorted(found, key=lambda e: wiki_pages._sort_key(e[1]))
    overviews = wiki_overview.walk_sidecars(root)
    if overviews.directory_state in ("unreadable", "unsafe"):
        entries.append(("overview_dir", "assets/overview", None, overviews.directory_state))
    entries += [("overview", item.disk_rel, item.size, f"unsafe:{item.mtime_ns}" if item.unsafe else item.mtime_ns)
                for item in overviews.files]
    entries += [("overview_entry", item.disk_rel, item.size, item.mtime_ns) for item in overviews.unexpected]
    if raw_root is not None:
        entries.extend(_walk_raw_inputs(raw_root))
    return entries, None


def read_overview(root, rel):
    """概要の読み取りも、生成側と同じ道の検査と上限を通す。"""
    name = rel.rsplit("/", 1)[-1]
    match = wiki_overview.SIDECAR.fullmatch(name)
    if match is None or rel != f"assets/overview/{name}":
        return wiki_overview.Sidecar("unreadable", reason="invalid_name")
    return wiki_overview.read_sidecar(root, match[1])


def _walk_raw_inputs(root):
    """設定された raw の根を読み、Markdown の相対パスを raw/ 名前空間に載せる。"""
    entries = []
    directories = [(os.fspath(root), "raw")]
    while directories:
        directory, prefix = directories.pop()
        try:
            names = listdir(directory)
        except Absent:
            continue
        except Unknown:
            entries.append(("raw_dir", prefix, None, None))
            continue
        for name in names:
            if name.startswith(".") or (prefix == "raw" and name.casefold() == "assets"):
                continue
            path = os.path.join(directory, name)
            rel = f"{prefix}/{name}"
            is_markdown = name.lower().endswith(".md")
            try:
                st = x("lstat", path)
            except Absent:
                continue
            except Unknown:
                entries.append(("raw" if is_markdown else "raw_dir", rel, None, None))
                continue
            if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
                entries.append(("raw_link", rel, None, None))
            elif stat.S_ISDIR(st.st_mode):
                directories.append((path, rel))
            elif is_markdown and stat.S_ISREG(st.st_mode):
                if st.st_nlink > 1:
                    entries.append(("raw_link", rel, None, None))
                else:
                    entries.append(("raw", rel, st.st_size, st.st_mtime_ns))
    return sorted(entries, key=lambda entry: wiki_pages._sort_key(entry[1]))


def browse_raw_root(wiki, raw_root: str | None) -> tuple[str | None, str | None]:
    """閲覧する wiki に対応する raw と、起動時に知らせる読み取りの問題を返す。"""
    if raw_root is None:
        try:
            target = x("browse_target", wiki)
        except (wiki_workspace.WorkspaceError, Absent, Unknown, ValueError, RuntimeError) as exc:
            notice = "作業領域の設定やパスを確認できないため、添付を表示できません。"
            path = getattr(exc, "path", None)
            detail = f"{exc}（{path}）" if path else str(exc)
            return None, f"{notice}\n{detail}"
        raw_root = target["raw"]
        if target["status"] != "ready" or raw_root is None:
            notice = "選んだ wiki に対応する raw の保存先を特定できません。添付を表示できません。"
            return None, "\n".join([notice, *target["warnings"]])
    raw_root = os.path.abspath(os.path.expanduser(raw_root))
    try:
        listdir(raw_root)
    except Absent:
        return raw_root, "raw の保存先のディレクトリが見つかりません。添付を表示できません。"
    except Unknown:
        return raw_root, "raw の保存先を読み取れないため、添付を表示できません。"
    return raw_root, None


def read_raw_input(root, rel, limit=None):
    """raw の根より下のリンクを拒み、閲覧に使う原本や添付を読む。"""
    parts = rel.split("/")[1:]  # 先頭の raw/ は閲覧用の名前空間
    for pos in range(1, len(parts)):
        if kind(os.path.join(root, *parts[:pos])) != "dir":
            raise Absent(rel)
    path = os.path.join(root, *parts)
    st = x("lstat", path)
    if not stat.S_ISREG(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400 or st.st_nlink > 1:
        raise Absent(rel)
    return read_file(path) if limit is None else read_file_capped(path, limit)


def read_input(root, rel) -> bytes:
    """入力の実体の中身を読む。実体がどこにあっても、Wiki の内容として読む（設計の 5）。"""
    return read_file(os.path.join(os.fspath(root), *rel.split("/")))


def read_input_capped(root, rel, limit: int) -> bytes:
    """入力の中身を、limit バイトまで読む。超えれば TooLarge（図の描画の設計の 6.2）。

    走査で見た大きさではなく、読む口が上限を強制する。走査と読み取りのあいだに大きくなっても、limit + 1 バイトより
    先は読まない。
    """
    return read_file_capped(os.path.join(os.fspath(root), *rel.split("/")), limit)


def resolve(path) -> str:
    """解いたパス（公開の前の検査で、Wiki の外の入力を探すため）。分からなければ Unknown、ないなら Absent。"""
    return x("realpath", os.fspath(path))


def server_tokens(browse_root) -> "tuple[list, list]":
    """<data_dir>/browse/ の下のすべての状態のディレクトリの記録から、トークンを集める（設計の 5）。

    (トークンの並び, 読めなかった記録の名前の並び) を返す。何も作らない。根がないか、ディレクトリでなければ空。
    """
    tokens, unreadable = [], []
    try:
        if kind(browse_root) != "dir":
            return tokens, unreadable
        names = listdir(browse_root)
    except (Unknown, Absent):
        return tokens, ["<data_dir>/browse"]
    for name in names:
        if not name.endswith(".server"):
            continue
        state_dir = os.path.join(browse_root, name)
        try:
            if kind(state_dir) != "dir":
                continue
            rec = read_record(state_dir)
        except (Unknown, Absent):
            unreadable.append(name)
            continue
        if rec is None:
            continue
        for key in ("view_token", "control_token"):
            value = rec.get(key)
            if isinstance(value, str) and len(value) >= 8:
                tokens.append(value)
    return tokens, unreadable
