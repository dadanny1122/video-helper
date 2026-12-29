"""Android Hls.kt（parseMaster／parseMedia／resolve）照原樣翻寫成 Python，只給差異測試用。Kotlin 改了這裡也要改。
對應 android/app/src/main/java/io/github/dadanny1122/videohelper/Hls.kt；沒有做的：MAX_* 以外的 Long 溢位細節。"""
import re

MAX_VARIANTS, MAX_SEGMENTS = 200, 20_000
_ATTR = re.compile(r'([A-Z0-9-]+)\s*=\s*("[^"]*"|[^,]*)', re.ASCII)
_RES, _NAME = re.compile(r"\d+x(\d+)", re.ASCII), re.compile(r"(\d+)p?", re.ASCII)
_NUM = re.compile(r"\d+(\.\d+)?", re.ASCII)
_SCHEME, _HOST = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:.*"), re.compile(r"[A-Za-z0-9.-]+(:[0-9]+)?")


def _lines(t):
    return [x.strip(" \t\n\r\x0b\x0c\x1c\x1d\x1e\x1f\u00a0\ufeff\u2028\u2029\u3000") for x in re.split(r"\r?\n", t)]


def _is_list(ls):
    return next((x for x in ls if x), "").startswith("#EXTM3U")


def _attrs(line):
    out = {}
    for m in _ATTR.finditer(line.partition(":")[2]):
        v = m[2].strip()
        out.setdefault(m[1], v[1:-1] if len(v) >= 2 and v[0] == v[-1] == '"' else v)
    return out


def _locked(line):
    return _attrs(line).get("METHOD") != "NONE"


def _long(s, lo=-(1 << 63), hi=(1 << 63) - 1):
    return int(s) if s is not None and re.fullmatch(r"[+-]?[0-9]+", s) and lo <= int(s) <= hi else None


def parse_master(text, base):
    ls = _lines(text)
    if not _is_list(ls):
        return [], "HLS_NOT_PLAYLIST"
    if any(x.startswith("#EXT-X-SESSION-KEY") and _locked(x) for x in ls):
        return [], "HLS_ENCRYPTED"
    audio, every = {}, []
    for x in ls:
        if x.startswith("#EXT-X-MEDIA:"):
            a = _attrs(x)
            if a.get("TYPE") == "AUDIO" and a.get("GROUP-ID") and a.get("URI"):
                u = resolve(a["URI"], base)
                if u:
                    audio.setdefault(a["GROUP-ID"], u)
    for i, x in enumerate(ls):
        if len(every) >= MAX_VARIANTS:
            break
        if not x.startswith("#EXT-X-STREAM-INF"):
            continue
        j = i + 1
        while j < len(ls) and (not ls[j] or ls[j].startswith("#")) and not ls[j].startswith("#EXT-X-STREAM-INF"):
            j += 1
        if j >= len(ls) or ls[j].startswith("#"):
            continue
        url = resolve(ls[j], base)
        if not url:
            continue
        a = _attrs(x)
        m = (_RES.fullmatch(a["RESOLUTION"]) if "RESOLUTION" in a else None) or (_NAME.fullmatch(a["NAME"]) if "NAME" in a else None)
        every.append({"url": url, "height": _long(m[1], hi=(1 << 31) - 1) or 0 if m else 0, "bw": _long(a.get("BANDWIDTH")) or 0,
                      "audio": audio.get(a["AUDIO"]) if "AUDIO" in a else None})
    best = {}
    for v in [v for v in every if v["height"] > 0] if any(v["height"] > 0 for v in every) else every:
        if v["height"] not in best or v["bw"] > best[v["height"]]["bw"]:
            best[v["height"]] = v
    return list(best.values()), None if best else "HLS_EMPTY"


def parse_media(text, base):
    ls = _lines(text)
    segs, inits, total, dur, rng, last = [], [], 0.0, 0.0, None, None
    enc = byterange = ended = False
    bad = []
    for x in ls:
        if not x:
            continue
        if x.startswith("#EXTINF:"):
            m = _NUM.match(x[8:].lstrip())
            dur = float(m[0]) if m else 0.0
            total += dur
        elif x.startswith("#EXT-X-BYTERANGE"):
            byterange, rng = True, x.partition(":")[2]
        elif x.startswith("#EXT-X-MAP"):
            a = _attrs(x)
            r, u = a.get("BYTERANGE"), resolve(a["URI"], base) if "URI" in a else None
            byterange = byterange or r is not None
            part = None if u is None else (u, -1, -1) if r is None else _cut(u, r, None)
            if part is None:
                bad.append("HLS_BAD_INIT")
            else:
                if segs and part not in inits:
                    bad.append("HLS_MULTI_INIT")
                if part not in inits:
                    inits.append(part)
        elif x.startswith(("#EXT-X-KEY", "#EXT-X-SESSION-KEY")):
            enc = enc or _locked(x)
        elif x.startswith("#EXT-X-GAP"):
            bad.append("HLS_GAP")
        elif x.startswith("#EXT-X-I-FRAMES-ONLY"):
            bad.append("HLS_UNSUPPORTED")
        elif x.startswith("#EXT-X-ENDLIST"):
            ended = True
        elif x.startswith("#"):
            continue
        else:
            if len(segs) >= MAX_SEGMENTS:
                bad.append("HLS_TOO_LONG")
                break
            u = resolve(x, base)
            part = None if u is None else _cut(u, rng, last) if rng is not None else (u, -1, -1)
            if part is None:
                bad.append("HLS_BAD_URL" if u is None else "HLS_BAD_RANGE")
            else:
                segs.append((part, dur))
                last = part
            dur, rng = 0.0, None
    problem = ("HLS_NOT_PLAYLIST" if not _is_list(ls) else "HLS_ENCRYPTED" if enc else bad[0] if bad else "HLS_EMPTY" if not segs
               else "HLS_LIVE" if not ended else "HLS_MULTI_INIT" if len(inits) > 1 else None)
    return {"segs": [p[0] for p, _ in segs], "dur": total, "init": inits[-1][0] if inits else None, "encrypted": enc,
            "byterange": byterange, "problem": problem}


def _cut(url, r, last):
    p = r.strip().split("@")
    n = _long(p[0])
    if not n or n <= 0:
        return None
    if len(p) == 2:
        at = _long(p[1])
        if at is None:
            return None
    elif len(p) > 2 or last is None or last[0] != url or last[1] < 0:
        return None
    else:
        at = last[1] + last[2]
    return None if at < 0 or at > (1 << 63) - 1 - n else (url, at, n)


def resolve(ref, base):
    r = ref.strip()
    if not r or any(ord(c) < 0x20 or ord(c) == 0x7F or c == "\\" for c in r):
        return None
    if _SCHEME.fullmatch(r):
        return _normal(r)
    b = _normal(base)
    if b is None:
        return None
    host_end = b.index("/", b.index("://") + 3)
    clean = b.partition("#")[0]
    path = clean.partition("?")[0]
    return _normal(b.partition("//")[0] + r if r.startswith("//") else b[:host_end] + r if r.startswith("/") else path + r if r.startswith("?")
                   else clean + r if r.startswith("#") else path[:path.rindex("/") + 1] + r)


def _end(s, chars):
    return min((i for i in (s.find(c) for c in chars) if i >= 0), default=len(s))


def _normal(url):
    scheme = url.partition(":")[0].lower()
    if scheme not in ("https", "http") or not url.startswith("://", len(scheme)):
        return None
    rest = url[len(scheme) + 3:]
    e = _end(rest, "/?#")
    host, tail = rest[:e], rest[e:]
    if not _HOST.fullmatch(host):
        return None
    pe = _end(tail, "?#")
    parts, out = tail[:pe].removeprefix("/").split("/"), []
    for i, p in enumerate(parts):
        end = i == len(parts) - 1
        if p == ".":
            if end:
                out.append("")
        elif p == "..":
            if out:
                out.pop()
            if end:
                out.append("")
        else:
            out.append(p)
    q, h, frag = tail[pe:].partition("#")
    return f"{scheme}://{host.lower()}/" + _esc("/".join(out), "\"<>^`{}") + _esc(q, "\"<>'") + _esc(h + frag, "\"<>`")


def _esc(s, more):
    return "".join(chr(b) if 0x21 <= b <= 0x7E and chr(b) not in more else f"%{b:02X}" for b in s.encode("utf-8", "replace"))
