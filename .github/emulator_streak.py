#!/usr/bin/env python3
"""P2-8：算模擬器 job 的「連續有效通過」次數，用來監看模擬器測試穩不穩定。
（原本用來決定何時把 emulator 改成 required check；2026-12-12 達到 8/5、PR #52 已改成必過。）
規則（docs/mobile/08-P2-8模擬器測試說明.md §5）：
- 只看 Android PoC workflow 裡名為 emulator 的 job，而且只看第 1 次嘗試（attempt 1）：重跑（Re-run）的結果不算。
- 同一個 commit 只算一次（取最早的那次 run）：同一個 commit 再手動觸發、或 push＋pull_request 各跑一次，都不會多算。
- 結果讀 job 的「P2-8 結果」notice：HTTPS_USER_CA_PASS 才 +1；INCONCLUSIVE（環境問題）跳過、不算也不歸零；
  HTTPS_USER_CA_FAIL／HTTP_FALLBACK_PASS／HTTP_FALLBACK_FAIL 歸零（http 備案通過不算 https 通過）。
- 碰到沒有「P2-8 結果」notice 的 run（這套判定上線前的舊 run）就停：新判定上線後第一個有效 run 是起算點。
- 被取消（cancelled）或被跳過（skipped）的 run：沒跑完，略過，不算也不歸零。
用法：python3 .github/emulator_streak.py [owner/repo]（有 GITHUB_TOKEN 環境變數就用，沒有就走公開 API）
"""
import json
import os
import sys
import urllib.request

REPO = sys.argv[1] if len(sys.argv) > 1 else 'dadanny1122/video-helper'
API = 'https://api.github.com/repos/' + REPO
NEED = 5                                         # 當初改成必過的門檻，現在只當參考


def get(url):
    req = urllib.request.Request(url, headers={'Accept': 'application/vnd.github+json', 'User-Agent': 'vh-emulator-streak'})
    if os.environ.get('GITHUB_TOKEN'):
        req.add_header('Authorization', 'Bearer ' + os.environ['GITHUB_TOKEN'])
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def status_of(job_id):
    for a in get(f'{API}/check-runs/{job_id}/annotations?per_page=100'):
        if (a.get('title') or '') == 'P2-8 結果':
            return a['message'].split('｜')[0].strip()
    return None


def main():
    runs = get(f'{API}/actions/workflows/android.yml/runs?per_page=100')['workflow_runs']
    first = {}                                   # 每個 commit 取最早的 run
    for r in sorted(runs, key=lambda r: r['created_at']):
        first.setdefault(r['head_sha'], r)
    rows, streak = [], 0
    for sha, r in sorted(first.items(), key=lambda kv: kv[1]['created_at'], reverse=True):
        jobs = get(f"{API}/actions/runs/{r['id']}/attempts/1/jobs?per_page=100")['jobs']
        job = next((j for j in jobs if j['name'] == 'emulator'), None)
        if job is None:
            continue                             # 這個 run 沒有 emulator job（路徑沒觸發、或 P2-8 以前）
        if job['status'] != 'completed':
            rows.append((sha[:7], r['event'], 'RUNNING', '不算'))
            continue
        if job.get('conclusion') in ('cancelled', 'skipped'):
            # 被取消（例如連續合併，後一次取代前一次）或被跳過：沒跑完，不算通過也不歸零，也不能當成起算點
            rows.append((sha[:7], r['event'], job['conclusion'].upper(), '跳過（沒跑完）'))
            continue
        st = status_of(job['id'])
        if st is None:
            rows.append((sha[:7], r['event'], '（舊判定）', '起算點以前，停'))
            break
        if st == 'HTTPS_USER_CA_PASS':
            streak += 1
            rows.append((sha[:7], r['event'], st, f'+1 → {streak}'))
        elif st == 'INCONCLUSIVE':
            rows.append((sha[:7], r['event'], st, '跳過（不算通過）'))
        else:
            rows.append((sha[:7], r['event'], st, '歸零，停'))
            break
    for row in rows:
        print('  '.join(row))
    print(f'連續有效通過：{streak}/{NEED}' + ('（穩定）' if streak >= NEED else '（未達參考門檻，留意模擬器是否不穩）'))


if __name__ == '__main__':
    main()
