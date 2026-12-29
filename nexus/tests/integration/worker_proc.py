"""
給 test_reconcile.py 用的「真的節點程序」：另開一個 Python 跑 WorkerAgent，才能真的被強制關掉（SIGKILL／TerminateProcess）。
用法：python -m nexus.tests.integration.worker_proc <節點資料夾> <Master 網址> <配對碼，重開時給 -> <名稱>
每次真的開始跑一個任務就在 <節點資料夾>/runs.log 加一行（測試用它數「到底執行了幾次」）
<節點資料夾>/hold 存在時，記完那一行就停在原地不往下做（測試要在「確定正在執行」的時候強制關掉它，不靠秒數去賭）
"""
import os
import sys
import time


def main():
    root, url, code, name = sys.argv[1:5]
    os.environ["VH_NEXUS_ROOT"] = root
    from nexus.core.config import Config
    from nexus.worker import executor
    from nexus.worker.agent import WorkerAgent
    from nexus.worker.credstore import CredStore

    def counted(kind, fn):
        def run(params, ctx):
            with open(os.path.join(root, "runs.log"), "a", encoding="utf-8") as f:
                f.write(f"{ctx.task_id} {kind}\n")
            while os.path.exists(os.path.join(root, "hold")):
                time.sleep(0.1)
            return fn(params, ctx)
        return run
    for kind, fn in list(executor.RUNNERS.items()):
        executor.RUNNERS[kind] = counted(kind, fn)
    cfg = Config("worker")
    cfg["download_dir"] = os.path.join(root, "dl")
    a = WorkerAgent(cfg, CredStore(os.path.join(root, "identity")), heartbeat_seconds=1, poll_seconds=0.3)
    a.executor.poll_wait = 2
    a.start()
    if code != "-":
        a.pair(url, code, name)
    while True:
        time.sleep(1)


if __name__ == "__main__":
    main()
