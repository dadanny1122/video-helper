"""節點很多時 Master 要撐得住：回應不等 ACK、等連線的佇列真的有設到、一次心跳少提交一次"""
import socketserver

import pytest

from nexus.tests.integration.conftest import Master


def test_replies_are_not_delayed_by_nagle(master):
    assert master.server.httpd.RequestHandlerClass.disable_nagle_algorithm is True


def test_listen_backlog_is_set_before_listening(tmp_path, monkeypatch):
    seen = []
    real = socketserver.TCPServer.server_activate

    def activate(self):
        seen.append(self.request_queue_size)                    # listen() 用的就是這個值
        real(self)
    monkeypatch.setattr(socketserver.TCPServer, "server_activate", activate)
    m = Master(tmp_path, max_connections=37)
    m.stop()
    assert seen == [37]


def _writes(master, fn):
    """fn 期間這條連線送出的寫入：每一筆交易或單句寫入＝一次提交"""
    sql = []
    master.db.conn().set_trace_callback(sql.append)
    try:
        fn()
    finally:
        master.db.conn().set_trace_callback(None)
    return sql


CAPS = {"resources": {"cpu_count": 4, "memory_available_mb": 4000, "disk_free_mb": 9000, "platform": "windows"},
        "adapters": {"test.echo": "1.0"}, "max_concurrency": 1, "accepting": True, "running": []}


def _beat(master, dev, seq):
    master.registry.heartbeat(dev, seq, dev["agent_version"], dev["protocol_version"], "ok", body=dict(CAPS))


def test_heartbeat_commits_capabilities_and_last_seen_together(master, worker_factory):
    w = worker_factory().onboard()
    w.beat()                                                     # 第一次心跳還會記「連上了」
    dev = master.repo.get_device(w.device_id)
    sql = _writes(master, lambda: _beat(master, dev, 100))
    words = [s.split(None, 1)[0].upper() for s in sql]
    assert [x for x in words if x != "SELECT"] == ["BEGIN", "INSERT", "UPDATE", "COMMIT"], sql


def test_heartbeat_that_fails_to_write_leaves_nothing_half_done(master, worker_factory, monkeypatch):
    w = worker_factory().onboard()
    dev = master.repo.get_device(w.device_id)

    def boom(*a, **k):
        raise RuntimeError("寫不進去")
    monkeypatch.setattr(master.repo, "touch_seen", boom)
    with pytest.raises(RuntimeError):
        _beat(master, dev, 1)
    assert master.registry.tr.capabilities(w.device_id) is None
    assert not master.registry.beats.get(w.device_id)
