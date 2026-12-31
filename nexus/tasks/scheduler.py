"""
排程器（規格 §12、06-V2 §4）：先硬性篩選、再對合格節點評分；決定會存下來（「沒選到」每個任務只留最新一筆），GUI 要能說出「為什麼選這台、別台為什麼不行」。
  ・硬性條件不合格的節點，分數再高也不會被選（安全條件是篩選，不是加分）
  ・資源數字是 Worker 自己報的：只拿來挑，不拿來授權（規格 25.3）
  ・同分：執行中任務少的優先 → device_id 字典序（AT-017：結果可重現）
  ・有問題的節點：拒收／沒來拿／沒確認 → 這個任務暫時避開它（時間加倍）；只有「不支援這種任務」永久避開。
    這個任務在它上面失敗過 → 有別台就換台；它連續失敗幾次 → 暫停派給它一陣子
這裡只把任務指派給節點（QUEUED → SCHEDULED）；真的派出去（建立 lease）是 Worker 來拿的時候（dispatch.py）。
"""
import datetime as dt
import json
import logging
import uuid

from nexus import RETURN_MIN_PROTOCOL, TASKS_MIN_PROTOCOL, version_tuple
from nexus.core.enums import STALE_AFTER_SECONDS
from nexus.core.errors import NexusError
from nexus.core.models import parse_utc, utcnow
from nexus.tasks import adapters
from nexus.tasks.states import TaskStatus

log = logging.getLogger("nexus.scheduler")
S = TaskStatus

# 權重：有版本號，改了要換版本（決策紀錄會寫是哪一版）。總和必須＝1（規格 §12.2）
WEIGHTS = {"w1": {"cpu": 0.25, "memory": 0.25, "disk": 0.10, "queue": 0.25, "reliability": 0.15}}
CURRENT_WEIGHTS = "w1"
MEMORY_REF_MB, DISK_REF_MB = 4096, 10240
# 佔用節點名額的狀態（UNKNOWN 也算：可能還在跑，保守一點）
# V4：UPLOADING 不算（傳回可能要等很久，不佔下載名額；節點那邊傳回也不算在同時下載數裡）
BUSY = (S.SCHEDULED, S.DISPATCHED, S.ACCEPTED, S.PREPARING, S.RUNNING, S.CANCELLING, S.UNKNOWN)

AVOID_FIRST_SECONDS, AVOID_MAX_SECONDS = 30, 600     # 拒收／沒來拿／沒確認：避開多久（每次加倍）
PERMANENT_DECLINE = "ADAPTER_UNSUPPORTED"           # 只有這種拒收是永久的
PAUSE_AFTER_FAILURES, PAUSE_SECONDS = 3, 300         # 同一台連續失敗這麼多次 → 暫停派給它
QUEUE_BATCH = 500                                    # 排隊的一批看幾個；還有節點有空位才往下一批看
SWITCH_ERRORS = ("DISK_FULL", "SANDBOX_UNAVAILABLE")  # 原本不重試；有別台能做才換台重試（仍算次數）
# 任務本身的問題（影片不見了、網站拒絕、內容不合格…）：換哪台都一樣，不算那台節點連續失敗
TASK_ERRORS = ("INVALID_INPUT", "MANIFEST_INVALID", "ADAPTER_UNSUPPORTED", "NOT_FOUND", "SITE_REFUSED", "NET_BLOCKED",
               "TOO_BIG", "OUTPUT_REJECTED", "RESOURCE_LIMIT", "TRANSFER_FAILED", "TRANSFER_EXPIRED")

REASONS = {
    "not_active": "節點不是「已核准」狀態（暫停／撤銷／等待核准）",
    "not_connected": "心跳超過 30 秒沒來",
    "old_protocol": "節點版本太舊，不能接任務（請更新）",
    "no_capabilities": "節點沒回報能力資料",
    "not_accepting": "節點設定成「不接任務」",
    "adapter_missing": "節點不支援這種任務",
    "adapter_version": "節點的任務版本不相容",
    "platform": "平台不符",
    "memory": "可用記憶體不夠",
    "disk": "可用磁碟不夠",
    "full": "節點同時任務數已滿",
    "declined": "這台拒收過：不支援這種任務",
    "avoid": "這台剛剛拒收或沒接這個任務，等一下再派給它",
    "failed_here": "這台做這個任務失敗過，先給別台",
    "paused": "這台連續失敗 3 次，暫停派工 5 分鐘",
    "no_sandbox": "節點的沙箱不能用（下載影片一定要在沙箱裡跑）",
    "no_return": "節點版本太舊，不能把檔案傳回這台（請更新節點）",
    "resource": "節點沒有這個任務要的資源，或已經被別的任務佔滿",
}


def _clip(x):
    return max(0.0, min(1.0, float(x)))


def named_short(need: dict, have: dict, used: dict) -> dict:
    """缺哪些自訂資源：{名字: 還差幾個}；空＝夠"""
    out = {}
    for k, n in (need or {}).items():
        left = (have or {}).get(k, 0) - (used or {}).get(k, 0)
        if left < n:
            out[k] = n - left
    return out


def evaluate(task: dict, manifest: dict, devices: list[dict], caps: dict, busy: dict, history: dict, declined: set,
             now: dt.datetime | None = None, weights_version: str = CURRENT_WEIGHTS, used: dict | None = None,
             avoid: set = frozenset(), failed: set = frozenset(), paused: set = frozenset()) -> list[dict]:
    """純函式：回傳每台節點的候選資料（eligible、reasons、scores、total），已排序（第一個合格的＝要選的）"""
    now = now or dt.datetime.now(dt.timezone.utc)
    w = WEIGHTS[weights_version]
    spec = adapters.get(task["type"])
    req = manifest.get("requirements", {})
    out = []
    for d in devices:
        did = d["device_id"]
        cap = caps.get(did)
        reasons = []
        if d["status"] != "ACTIVE":
            reasons.append("not_active")
        seen = d.get("last_seen_at")
        if d.get("connection_state") != "CONNECTED" or not seen or (now - parse_utc(seen)).total_seconds() > STALE_AFTER_SECONDS:
            reasons.append("not_connected")
        try:
            if version_tuple(d.get("protocol_version") or "0") < version_tuple(TASKS_MIN_PROTOCOL):
                reasons.append("old_protocol")
        except ValueError:
            reasons.append("old_protocol")
        if (manifest.get("params") or {}).get("return_to_master"):
            try:
                if version_tuple(d.get("protocol_version") or "0") < version_tuple(RETURN_MIN_PROTOCOL):
                    reasons.append("no_return")
            except ValueError:
                reasons.append("no_return")
        if cap is None:
            reasons.append("no_capabilities")
        else:
            res = cap["resources"]
            if not cap["accepting"]:
                reasons.append("not_accepting")
            have = cap["adapters"].get(task["type"])
            if have is None:
                reasons.append("adapter_missing")
            elif spec is None or not adapters.compatible(spec, have):
                reasons.append("adapter_version")
            if adapters.needs_sandbox(task["type"]) and res.get("isolation") != "basic":
                reasons.append("no_sandbox")
            if req.get("platform", "any") != "any" and res.get("platform") != req["platform"]:
                reasons.append("platform")
            if req.get("min_memory_mb", 0) and res.get("memory_available_mb", -1) < req["min_memory_mb"]:
                reasons.append("memory")
            if req.get("min_disk_mb", 0) and res.get("disk_free_mb", -1) < req["min_disk_mb"]:
                reasons.append("disk")
            if busy.get(did, 0) >= cap["max_concurrency"]:
                reasons.append("full")
            if req.get("resources") and named_short(req["resources"], res.get("named"), (used or {}).get(did)):
                reasons.append("resource")
        if did in declined:
            reasons.append("declined")
        if did in avoid:
            reasons.append("avoid")
        if did in paused:
            reasons.append("paused")
        row = {"device_id": did, "name": d["name"], "eligible": not reasons, "reasons": reasons, "busy": busy.get(did, 0)}
        out.append(row)
    # 失敗過的：有別台能做（現在合格，或只是在忙）才讓開；沒有別台就照樣派給它，不會卡住
    if any(r["device_id"] not in failed and r["reasons"] in ([], ["full"]) for r in out):
        for r in out:
            if r["device_id"] in failed:
                r["reasons"].append("failed_here")
                r["eligible"] = False
    for row in out:
        did = row["device_id"]
        if row["eligible"]:
            cap = caps[did]
            res, mc = cap["resources"], cap["max_concurrency"]
            outcomes = history.get(did, [])
            ok = sum(1 for o in outcomes if o == "SUCCEEDED")
            sc = {"cpu": _clip(1 - res["cpu_load"]) if "cpu_load" in res else 0.5,
                  "memory": _clip(res.get("memory_available_mb", 0) / MEMORY_REF_MB),
                  "disk": _clip(res.get("disk_free_mb", 0) / DISK_REF_MB),
                  "queue": _clip(1 - busy.get(did, 0) / mc),
                  "reliability": (ok + 1) / (len(outcomes) + 2)}
            row["scores"] = {k: round(v, 3) for k, v in sc.items()}
            row["total"] = round(100 * sum(w[k] * sc[k] for k in w), 2)
    out.sort(key=lambda r: (not r["eligible"], -r.get("total", 0), r["busy"], r["device_id"]))
    return out


class Scheduler:
    def __init__(self, service, registry_repo):
        self.svc = service                     # TaskService
        self.tr = service.tr
        self.repo = registry_repo              # V1 Repo（devices）
        self._last_sig = {}                    # task_id → 上次「沒選到」的原因摘要（一樣就不重複存紀錄）
        self._avoid = {}                       # task_id → {device_id: (第幾次, 避開到什麼時候)}；Master 重開就忘掉

    # ---- 暫時避開（派送層呼叫） ----
    def avoid(self, task_id: str, device_id: str):
        devs = self._avoid.setdefault(task_id, {})
        n = devs.get(device_id, (0, None))[0] + 1
        wait = min(AVOID_MAX_SECONDS, AVOID_FIRST_SECONDS * 2 ** min(n - 1, 10))
        devs[device_id] = (n, dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=wait))

    def forget(self, task_id: str):
        self._avoid.pop(task_id, None)

    def _paused(self, devices: list[dict], now: dt.datetime) -> set:
        """最近幾次嘗試全部失敗、最後一次還不到 PAUSE_SECONDS（從資料庫算，Master 重開也記得）"""
        out = set()
        for d in devices:
            last = self.tr.recent_failures(d["device_id"], PAUSE_AFTER_FAILURES, TASK_ERRORS)
            if last and (now - parse_utc(last)).total_seconds() < PAUSE_SECONDS:
                out.add(d["device_id"])
        return out

    def _candidates(self, t: dict, m: dict, inputs, paused: set) -> list[dict]:
        devices, caps, busy, history, used = inputs
        now = dt.datetime.now(dt.timezone.utc)
        attempts = self.tr.attempts_of(t["task_id"])
        declined = {a["device_id"] for a in attempts if a["status"] == "DECLINED" and a["error_code"] == PERMANENT_DECLINE}
        failed = {a["device_id"] for a in attempts if a["status"] == "FAILED"}
        avoid = {d for d, (_, until) in list(self._avoid.get(t["task_id"], {}).items()) if until > now}
        return evaluate(t, m, devices, caps, busy, history, declined, used=used, avoid=avoid, failed=failed, paused=paused)

    def another_node(self, t: dict, device_id: str) -> bool:
        """除了這台，還有沒有節點能做這個任務（現在能接，或只是在忙）"""
        inputs = self._inputs()
        paused = self._paused(inputs[0], dt.datetime.now(dt.timezone.utc))
        cands = self._candidates(t, json.loads(t["manifest_json"]), inputs, paused)
        tried = {a["device_id"] for a in self.tr.attempts_of(t["task_id"]) if a["status"] == "FAILED"} | {device_id}
        return any(c["device_id"] not in tried and c["reasons"] in ([], ["full"]) for c in cands)

    def _inputs(self):
        devices = self.repo.list_devices()
        caps = {d["device_id"]: self.tr.capabilities(d["device_id"]) for d in devices}
        caps = {k: v for k, v in caps.items() if v}
        busy = self.tr.count_tasks_on_devices([s.value for s in BUSY])
        history = {d["device_id"]: self.tr.recent_attempt_outcomes(d["device_id"]) for d in devices}
        return devices, caps, busy, history, self._used_named()

    def _used_named(self) -> dict:
        """每台節點上正在跑的任務佔掉多少自訂資源：{device_id: {名字: 數量}}"""
        used = {}
        for t in self.tr.list_tasks([s.value for s in BUSY], limit=None):
            did = t.get("assigned_device_id")
            need = (json.loads(t["manifest_json"]).get("requirements") or {}).get("resources") if did else None
            for k, n in (need or {}).items():
                used.setdefault(did, {})[k] = used.setdefault(did, {}).get(k, 0) + n
        return used

    @staticmethod
    def _has_room(inputs) -> bool:
        """還有沒有任何一台可能接得下新任務（上線、接任務、名額沒滿）"""
        devices, caps, busy = inputs[:3]
        for d in devices:
            cap = caps.get(d["device_id"])
            if (cap and cap["accepting"] and d["status"] == "ACTIVE" and d.get("connection_state") == "CONNECTED"
                    and busy.get(d["device_id"], 0) < cap["max_concurrency"]):
                return True
        return False

    def run_once(self) -> list[tuple[str, str | None]]:
        """把 QUEUED 的任務分給合格節點；回傳 [(task_id, 選中的 device_id 或 None)]"""
        ids = self.tr.queued_ids(utcnow())
        if not ids:
            return []
        inputs = self._inputs()
        paused = self._paused(inputs[0], dt.datetime.now(dt.timezone.utc))
        out = []
        for start in range(0, len(ids), QUEUE_BATCH):
            # 第一批一定看完（畫面要說得出為什麼沒選到）；後面的只在還有空位時看
            if start and not self._has_room(inputs):
                break
            unchosen = []
            for t in self.tr.queued_by_ids(ids[start:start + QUEUE_BATCH]):
                self._schedule(t, inputs, paused, out, unchosen)
            self._save_unchosen(unchosen)
        return out

    def _schedule(self, t: dict, inputs, paused: set, out: list, unchosen: list):
        busy, used = inputs[2], inputs[4]
        m = json.loads(t["manifest_json"])
        cands = self._candidates(t, m, inputs, paused)
        chosen = cands[0]["device_id"] if cands and cands[0]["eligible"] else None
        sig = json.dumps([(c["device_id"], c["reasons"]) for c in cands])
        if chosen is None and self._last_sig.get(t["task_id"]) == sig:
            out.append((t["task_id"], None))
            return
        decision = {"decision_id": str(uuid.uuid4()), "task_id": t["task_id"], "decided_at": utcnow(),
                    "weights_version": CURRENT_WEIGHTS, "candidates": cands, "chosen_device_id": chosen}
        if chosen is None:
            unchosen.append((decision, sig))                  # 一批一起寫
            out.append((t["task_id"], None))
            return
        try:
            with self.svc.db.tx() as c:
                self.tr.insert_decision(c, decision)
                cur = self.tr.get_task(t["task_id"], c)
                if cur["status"] != S.QUEUED.value:
                    return                                    # 剛被取消之類 → 這次不分（交易照樣提交決策紀錄）
                self.svc._transition(c, cur, S.SCHEDULED, "scheduler",
                                     f"選 {cands[0]['name']}（{cands[0]['total']} 分）", assigned_device_id=chosen)
        except NexusError as e:
            log.info("排程 %s 跳過：%s", t["task_id"][:8], e.code)
            return
        busy[chosen] = busy.get(chosen, 0) + 1                  # 同一輪後面的任務要看到名額少了
        for k, n in ((m.get("requirements") or {}).get("resources") or {}).items():
            used.setdefault(chosen, {})[k] = used.setdefault(chosen, {}).get(k, 0) + n
        self._last_sig.pop(t["task_id"], None)
        self.svc.on_change(self.tr.get_task(t["task_id"]))
        out.append((t["task_id"], chosen))

    def _save_unchosen(self, unchosen: list):
        """「沒選到」的紀錄每個任務只留最新一筆（節點狀態常變，不然會一直長）；選到過的照舊保留"""
        if not unchosen:
            return
        try:
            with self.svc.db.tx() as c:
                for d, _ in unchosen:
                    self.tr.delete_unchosen_decisions(c, d["task_id"])
                    self.tr.insert_decision(c, d)
        except NexusError as e:
            log.info("排程紀錄沒寫進去：%s", e.code)
            return
        for d, sig in unchosen:
            self._last_sig[d["task_id"]] = sig
