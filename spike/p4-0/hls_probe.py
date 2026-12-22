#!/usr/bin/env python3
"""P4-0 驗證（不合併）：看各網站的切片影片（HLS）長什麼樣子，並抓幾段樣本給手機測合成。

在使用者電腦上跑（需要 yt_dlp，用 repo 的 requirements.txt 那套就好）：
    python spike/p4-0/hls_probe.py 輸出資料夾 [--start 段數] 網址1 網址2 ...
--start：從第幾段開始抓（片頭常是靜音的片商警告，測聲音要從中間抓）
網址可以是影片頁（交給 yt_dlp 找出 m3u8），也可以直接是 .m3u8。

每個網址做的事：
1. 找出 HLS 總表（master playlist）：有哪些畫質、編碼（CODECS）、聲音是不是另外放（EXT-X-MEDIA TYPE=AUDIO）
2. 挑 720p 以上最高的一個畫質（沒有就挑最高），讀它的片段清單：段數、每段秒數、總長、加密（EXT-X-KEY）、
   fMP4 的開頭（EXT-X-MAP）、BYTERANGE、DISCONTINUITY
3. **有加密（METHOD 不是 NONE）就停**：只記下來，不抓金鑰、不抓片段
4. 沒加密：抓開頭（如果有）＋前 4 段（聲音另外放的話也抓聲音的前 4 段），判斷是 TS 還是 fMP4
5. 寫 <輸出>/<編號>/manifest.json（給手機的合成測試用）和 <輸出>/report.json（全部結果）

紀錄裡不寫完整網址（只寫網域），片段檔名用 v0.ts、a0.aac 這種編號。
"""
import json
import os
import re
import sys
import urllib.parse
import urllib.request

SEGMENTS = 4
START = 0
TIMEOUT = 30


def host(u):
    return urllib.parse.urlsplit(u).hostname or ''


def get(url, headers, rng=None):
    h = dict(headers)
    if rng:
        h['Range'] = rng
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=TIMEOUT) as r:
        return r.read()


def attrs(s):
    """#EXT-X-STREAM-INF 之類後面的 KEY=VALUE,KEY="VALUE" """
    out = {}
    for m in re.finditer(r'([A-Z0-9-]+)=("([^"]*)"|[^,]*)', s):
        out[m.group(1)] = m.group(3) if m.group(3) is not None else m.group(2)
    return out


def parse_master(text, base):
    variants, media, session_keys = [], [], []
    lines = [l.strip() for l in text.splitlines()]
    for i, l in enumerate(lines):
        if l.startswith('#EXT-X-STREAM-INF:'):
            a = attrs(l.split(':', 1)[1])
            uri = next((x for x in lines[i + 1:] if x and not x.startswith('#')), None)
            res = a.get('RESOLUTION', '')
            variants.append({'bw': int(a.get('BANDWIDTH', '0') or 0), 'res': res,
                             'height': int(res.split('x')[1]) if 'x' in res else 0,
                             'codecs': a.get('CODECS', ''), 'audio': a.get('AUDIO'),
                             'url': urllib.parse.urljoin(base, uri) if uri else None})
        elif l.startswith('#EXT-X-MEDIA:'):
            a = attrs(l.split(':', 1)[1])
            media.append({'type': a.get('TYPE'), 'group': a.get('GROUP-ID'), 'name': a.get('NAME'), 'default': a.get('DEFAULT'),
                          'lang': a.get('LANGUAGE'), 'url': urllib.parse.urljoin(base, a['URI']) if a.get('URI') else None})
        elif l.startswith('#EXT-X-SESSION-KEY:'):
            session_keys.append(attrs(l.split(':', 1)[1]).get('METHOD'))
    return variants, media, session_keys


def parse_media(text, base):
    segs, keys, init, disc, byterange = [], set(), None, 0, False
    dur, br = None, None
    for l in (x.strip() for x in text.splitlines()):
        if l.startswith('#EXTINF:'):
            dur = float(l.split(':', 1)[1].split(',')[0])
        elif l.startswith('#EXT-X-KEY:'):
            keys.add(attrs(l.split(':', 1)[1]).get('METHOD', '?'))
        elif l.startswith('#EXT-X-MAP:'):
            a = attrs(l.split(':', 1)[1])
            init = {'url': urllib.parse.urljoin(base, a['URI']), 'range': a.get('BYTERANGE')}
        elif l.startswith('#EXT-X-BYTERANGE:'):
            byterange, br = True, l.split(':', 1)[1]
        elif l.startswith('#EXT-X-DISCONTINUITY'):
            disc += 1
        elif l and not l.startswith('#'):
            segs.append({'url': urllib.parse.urljoin(base, l), 'dur': dur or 0.0, 'range': br})
            dur, br = None, None
    return {'segments': segs, 'keys': sorted(keys), 'init': init, 'discontinuities': disc, 'byterange': byterange,
            'total': round(sum(s['dur'] for s in segs), 3), 'target': max((s['dur'] for s in segs), default=0)}


def http_range(br, last_end):
    """HLS BYTERANGE 是「長度@起點」，起點省略＝接著上一段"""
    n, _, start = br.partition('@')
    a = int(start) if start else last_end
    return f'bytes={a}-{a + int(n) - 1}', a + int(n)


def kind(b):
    if len(b) >= 189 * 2 and b[0] == 0x47 and b[188] == 0x47:
        return 'ts'
    if len(b) >= 8 and b[4:8] in (b'ftyp', b'styp', b'moof', b'sidx', b'moov'):
        return 'fmp4'
    if len(b) >= 2 and b[0] == 0xFF and (b[1] & 0xF6) == 0xF0:
        return 'adts'
    if b[:3] == b'ID3':
        return 'id3+?'
    return 'unknown:' + b[:8].hex()


def fetch_track(pl, headers, d, prefix):
    """抓開頭＋前幾段，回傳給手機的清單"""
    files, last = [], 0
    if pl['init']:
        rng = None
        if pl['init']['range']:
            rng, _ = http_range(pl['init']['range'], 0)
        b = get(pl['init']['url'], headers, rng)
        open(os.path.join(d, prefix + 'init.mp4'), 'wb').write(b)
        files.append({'file': prefix + 'init.mp4', 'init': True, 'bytes': len(b), 'kind': kind(b)})
    for i, s in enumerate(pl['segments']):
        rng = None
        if s['range']:
            rng, last = http_range(s['range'], last)     # BYTERANGE 的起點要一段一段算，跳過的也要算
        if i < START:
            continue
        if i >= START + SEGMENTS:
            break
        b = get(s['url'], headers, rng)
        ext = {'ts': '.ts', 'fmp4': '.m4s', 'adts': '.aac'}.get(kind(b), '.bin')
        name = f'{prefix}{i}{ext}'
        open(os.path.join(d, name), 'wb').write(b)
        files.append({'file': name, 'dur': s['dur'], 'bytes': len(b), 'kind': kind(b)})
    return files


def find_hls(url):
    """影片頁 → yt_dlp 找出 HLS 的總表網址和要帶的標頭"""
    if '.m3u8' in url.split('?')[0]:
        return url, {'User-Agent': 'Mozilla/5.0', 'Referer': f'https://{host(url)}/'}, None
    import yt_dlp
    with yt_dlp.YoutubeDL({'quiet': True, 'no_warnings': True, 'noplaylist': True}) as ydl:
        info = ydl.extract_info(url, download=False)
    hls = [f for f in info.get('formats', []) if str(f.get('protocol', '')).startswith('m3u8')]
    other = sorted({f"{f.get('height') or '?'}p {f.get('ext')}" for f in info.get('formats', []) if f not in hls and f.get('vcodec') != 'none'})
    if not hls:
        return None, None, other
    f = max(hls, key=lambda f: f.get('height') or 0)
    return f.get('manifest_url') or f['url'], dict(f.get('http_headers') or {}), other


def probe(n, url, out):
    r = {'n': n, 'site': host(url)}
    try:
        master_url, headers, other = find_hls(url)
        r['mp4_formats'] = other
        if not master_url:
            r['result'] = 'no_hls'
            return r
        r['hls_host'] = host(master_url)
        text = get(master_url, headers).decode('utf-8', 'replace')
        if '#EXT-X-STREAM-INF' in text:
            variants, media, skeys = parse_master(text, master_url)
            r['variants'] = [{k: v[k] for k in ('res', 'bw', 'codecs', 'audio')} for v in sorted(variants, key=lambda v: -v['height'])]
            r['audio_renditions'] = [{k: m[k] for k in ('group', 'name', 'lang', 'default')} | {'has_uri': bool(m['url'])}
                                     for m in media if m['type'] == 'AUDIO']
            r['session_keys'] = skeys
            good = [v for v in variants if v['height'] >= 720] or variants
            v = max(good, key=lambda v: (v['height'], v['bw']))
            r['picked'] = {'res': v['res'], 'codecs': v['codecs'], 'audio_group': v['audio']}
            media_url = v['url']
            group = [m for m in media if m['type'] == 'AUDIO' and m['group'] == v['audio'] and m['url']]
            audio = next((m for m in group if m['default'] == 'YES'), group[0] if group else None)
        else:
            media_url, audio = master_url, None
            r['variants'] = []
        pl = parse_media(get(media_url, headers).decode('utf-8', 'replace'), media_url)
        r['video_playlist'] = {k: pl[k] for k in ('keys', 'discontinuities', 'byterange', 'total', 'target')} | {
            'segments': len(pl['segments']), 'init': bool(pl['init'])}
        apl = None
        if audio:
            apl = parse_media(get(audio['url'], headers).decode('utf-8', 'replace'), audio['url'])
            r['audio_playlist'] = {k: apl[k] for k in ('keys', 'discontinuities', 'byterange', 'total', 'target')} | {
                'segments': len(apl['segments']), 'init': bool(apl['init'])}
        enc = [k for k in pl['keys'] + (apl['keys'] if apl else []) + r.get('session_keys', []) if k and k != 'NONE']
        if enc:
            r['result'] = 'encrypted_stop'
            r['encryption'] = sorted(set(enc))
            return r
        d = os.path.join(out, str(n))
        os.makedirs(d, exist_ok=True)
        man = {'site': r['site'], 'video': fetch_track(pl, headers, d, 'v')}
        if apl:
            man['audio'] = fetch_track(apl, headers, d, 'a')
        json.dump(man, open(os.path.join(d, 'manifest.json'), 'w'), indent=1)
        r['samples'] = {t: [f['kind'] for f in man[t]] for t in ('video', 'audio') if t in man}
        r['result'] = 'ok'
    except Exception as e:
        r['result'] = 'error'
        r['error'] = f'{type(e).__name__}: {e}'[:200]
    return r


def main():
    global START
    out, urls = sys.argv[1], sys.argv[2:]
    if urls[:1] == ['--start']:
        START, urls = int(urls[1]), urls[2:]
    os.makedirs(out, exist_ok=True)
    rs = []
    for n, u in enumerate(urls, 1):
        r = probe(n, u, out)
        rs.append(r)
        v = r.get('video_playlist', {})
        print(f"[{n}] {r['site']}: {r['result']}｜選 {r.get('picked', {}).get('res', '-')} {r.get('picked', {}).get('codecs', '')}"
              f"｜{v.get('segments', '?')} 段、共 {v.get('total', '?')} 秒、每段約 {v.get('target', '?')} 秒"
              f"｜聲音另外放：{'是' if r.get('audio_playlist') else '否'}｜樣本 {r.get('samples', '-')}"
              + (f"｜加密 {r['encryption']}" if 'encryption' in r else '') + (f"｜{r['error']}" if 'error' in r else ''), flush=True)
    json.dump(rs, open(os.path.join(out, 'report.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
