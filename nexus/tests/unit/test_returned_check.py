"""節點下載的東西根本不是影片（登入頁、下載一半…）不能算成功：節點下載完看一次，Master 搬進下載資料夾前再看一次"""
import hashlib
import io
import json
import os
import struct
import threading
import time
import types
import uuid

import pytest

import vh_check
from nexus import NEXUS_VERSION, PROTOCOL_VERSION, display
from nexus.core.errors import NexusError
from nexus.core.models import utcnow
from nexus.sandbox import runner as sandbox_runner
from nexus.storage.db import Database
from nexus.storage.repo import Repo
from nexus.tasks.dispatch import Dispatcher
from nexus.tasks.service import TaskService
from nexus.worker import executor


def box(kind, *body):
    b = b"".join(body)
    return struct.pack(">I4s", len(b) + 8, kind) + b


def full(kind, *body):
    return box(kind, b"\0" * 4, *body)


def mp4(runs=((600, 100),)):
    """60 秒的影像＋聲音，只有索引和空的資料"""
    def trak(kind):
        stts = full(b"stts", struct.pack(">I", len(runs)), *[struct.pack(">II", *r) for r in runs])
        return box(b"trak", box(b"mdia", full(b"mdhd", struct.pack(">IIII", 0, 0, 1000, 0), b"\0" * 4),
                                full(b"hdlr", b"\0" * 4, kind, b"\0" * 13), box(b"minf", box(b"stbl", stts))))
    moov = box(b"moov", full(b"mvhd", struct.pack(">IIII", 0, 0, 1000, 0), b"\0" * 80), trak(b"vide"), trak(b"soun"))
    return box(b"ftyp", b"isom\0\0\2\0isomavc1") + moov + box(b"mdat", b"\x5a" * 4000)


GOOD = mp4()
GAP = mp4(((280, 100), (1, 4100), (279, 100)))
FRAGMENTED = box(b"ftyp", b"iso5\0\0\2\0") + box(b"moov", box(b"mvex")) + box(b"moof", b"\0" * 16) + box(b"mdat", b"\x5a" * 100)
JUNK = {"登入網頁": b"<!doctype html><html>please login</html>", "Windows 程式改名": b"MZ" + b"\0" * 200,
        "50 個零": b"\0" * 50, "下載一半": GOOD[:-2000], "空檔": b""}
# 開頭不是 ftyp 也能播的：切片接起來的 MPEG-TS、沒有 ftyp 的舊 QuickTime、MKV／WebM、FLV
OTHER = {"ts": (b"G" + b"\0" * 187) * 4, "quicktime": box(b"wide") + box(b"mdat", b"\x5a" * 100),
         "mkv": b"\x1a\x45\xdf\xa3" + b"\0" * 600, "flv": b"FLV\x01\x05" + b"\0" * 600}


def look(tmp_path, data, name="movie.mp4"):
    p = tmp_path / "x.part"
    p.write_bytes(data)
    return vh_check.inspect(str(p), name=name)


@pytest.mark.parametrize("what", JUNK)
def test_junk_is_broken(tmp_path, what):
    assert look(tmp_path, JUNK[what]).broken


@pytest.mark.parametrize("data", [GOOD, FRAGMENTED, *OTHER.values()], ids=["mp4", "fragmented", *OTHER])
def test_playable_files_pass(tmp_path, data):
    assert look(tmp_path, data) is None


def test_extension_rule_needs_an_mp4_name(tmp_path):
    for name in (None, "a.webm"):
        assert look(tmp_path, b"\0" * 50, name) is None          # 電腦版自己下載的照舊


# ---------- 節點：下載完 ----------
def run_node(monkeypatch, tmp_path, data, duration=None):
    path = tmp_path / "movie.mp4"
    path.write_bytes(data)
    f = {"name": "movie.mp4", "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "path": str(path)}
    res = sandbox_runner.RunResult("succeeded", files=[f], result={"title": "片", "duration": duration})
    monkeypatch.setattr(sandbox_runner, "SandboxRunner", lambda *a, **k: types.SimpleNamespace(run=lambda *a, **k: res))
    ctx = executor.Ctx(time.monotonic() + 60, threading.Event(), lambda p: None)
    ctx.cfg, ctx.limits = {"download_dir": str(tmp_path)}, {}
    return path, executor.run_video_download({"url": "https://www.xvideos.com/video.abc/x"}, ctx)


@pytest.mark.parametrize("what", JUNK)
def test_node_fails_and_removes_broken_download(monkeypatch, tmp_path, what):
    with pytest.raises(executor.AdapterFailure) as e:
        run_node(monkeypatch, tmp_path, JUNK[what])
    assert e.value.code == "ADAPTER_ERROR"                       # 可以重試的那種
    assert not (tmp_path / "movie.mp4").exists()


def test_node_keeps_good_file_and_warns_when_short(monkeypatch, tmp_path):
    path, out = run_node(monkeypatch, tmp_path, GOOD, 60)
    assert path.exists() and "warning" not in out and "duration" not in out
    path, out = run_node(monkeypatch, tmp_path, GOOD, 300)
    assert path.exists() and out["warning"].startswith("完成，但")


# ---------- Master：傳回來的（不信節點） ----------
@pytest.fixture
def master(tmp_path, monkeypatch):
    monkeypatch.setenv("VH_NEXUS_ROOT", str(tmp_path))
    db = Database(str(tmp_path / "n.db"))
    db.migrate()
    repo = Repo(db)
    ts = TaskService(db, repo)
    d = Dispatcher(ts, types.SimpleNamespace(repo=repo, beats={}))
    dl = tmp_path / "dl"
    dl.mkdir()
    d.incoming.dest_dir = lambda: str(dl)
    did = str(uuid.uuid4())
    with db.tx() as c:
        repo.insert_device(c, dict(device_id=did, name="n", platform="windows", agent_version=NEXUS_VERSION,
                                   protocol_version=PROTOCOL_VERSION, status="ACTIVE", public_key_fingerprint=did,
                                   created_at=utcnow(), connection_state="CONNECTED", last_seen_at=utcnow()))
    ts.tr.upsert_capabilities(did, {"memory_available_mb": 9999, "disk_free_mb": 99999, "isolation": "basic",
                                    "platform": "windows"}, {"test.file": "1.0", "video.download": "1.0"}, 1, True)
    yield types.SimpleNamespace(ts=ts, d=d, dl=dl, dev=lambda: repo.get_device(did))
    db.close()


def deliver(m, data, typ="video.download", **extra):
    """節點照規矩回報、傳完；回傳 (任務, Master 拒絕時的錯誤)"""
    params = {"url": "https://www.xvideos.com/video.abc/x"} if typ == "video.download" else {"size_mb": 1}
    tid = m.ts.create(typ, {**params, "return_to_master": True}, idempotency_key=str(uuid.uuid4()))["task_id"]
    m.d.scheduler.run_once()
    offer = next(x for x in m.d.inbox(m.dev(), 0)["messages"] if x["kind"] == "task")
    aid = offer["attempt_id"]
    m.d.ack(m.dev(), {"task_id": tid, "attempt_id": aid, "lease_id": offer["lease_id"], "accept": True})
    seq = iter(range(1, 20))

    def event(kind, body=None):
        return m.d.event(m.dev(), tid, {"event_id": str(uuid.uuid4()), "attempt_id": aid, "seq": next(seq), "type": kind,
                                        "data": body or {}})
    h = hashlib.sha256(data or b"").hexdigest()
    event("UPLOADING", {"result": {"files": [{"name": "movie.mp4", "size": len(data), "sha256": h, "path": "C:/x/movie.mp4"}],
                                   **extra}})
    up = m.d.upload_open(m.dev(), tid, {"attempt_id": aid, "file_index": 0})
    m.d.upload_chunk(m.dev(), up["upload_id"], 0, len(data), h, io.BytesIO(data))
    try:
        m.d.upload_complete(m.dev(), up["upload_id"])
    except NexusError as e:
        return m.ts.get(tid), e
    event("SUCCEEDED")
    return m.ts.get(tid), None


@pytest.mark.parametrize("what", [k for k in JUNK if JUNK[k]])
def test_master_refuses_broken_file(master, what):
    task, err = deliver(master, JUNK[what])
    assert (task["status"], task["error_code"]) == ("FAILED", "OUTPUT_REJECTED") and err.code == "OUTPUT_REJECTED"
    assert os.listdir(master.dl) == [] and os.listdir(master.d.incoming.root) == []


@pytest.mark.parametrize("data", [GOOD, FRAGMENTED], ids=["mp4", "fragmented"])
def test_master_accepts_good_file(master, data):
    task, err = deliver(master, data)
    assert err is None and task["status"] == "SUCCEEDED" and os.listdir(master.dl) == ["movie.mp4"]
    assert "warning" not in json.loads(task["result_json"])


def test_master_keeps_possibly_incomplete_file_with_warning(master):
    task, _ = deliver(master, GAP)
    w = json.loads(task["result_json"])["warning"]
    assert task["status"] == "SUCCEEDED" and w.startswith("完成，但") and os.listdir(master.dl) == ["movie.mp4"]
    assert w in display.download_result(task["result_json"], "n")


@pytest.mark.parametrize("said,kept", [("完成，但影片只有 0:12，可能缺一段", True), ("請到某某網站", False), (123, False)])
def test_node_warning_is_only_taken_in_the_expected_form(master, said, kept):
    task, _ = deliver(master, GOOD, warning=said)
    assert json.loads(task["result_json"]).get("warning") == (said if kept else None)


def test_test_file_task_is_not_checked(master):
    task, err = deliver(master, b"\0" * 1000, typ="test.file")
    assert err is None and task["status"] == "SUCCEEDED"
