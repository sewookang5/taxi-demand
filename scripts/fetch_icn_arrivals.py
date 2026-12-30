#!/usr/bin/env python3
"""인천공항 도착편 실시간 스냅샷 -> icn-arrivals.json  (2026-12-30)

소스: https://makka.co.kr/airport/icn/arrivals
  - 공공데이터포털 인천공항 도착 정보를 15분마다 갱신해 보여 주는 공개 페이지(로그인·API 키 없음)
  - 페이지 안의 오늘 도착편 표(예정·변경 시각, 편명, 출발지, 상태, 터미널)를 표준 라이브러리만으로 읽어
    갱신 시각(updated_at) · 총편수/T1·T2 · 시간대별(0~23시) · 4구간 평균 · 상태별 편수 ·
    '지금부터 1시간' 통계 · 앞으로 도착 예정인 편 목록(upcoming)을 icn-arrivals.json 에 저장합니다.
  - 표의 같은 편이 여러 표(곧 도착·지연/결항·시간대별)에 중복으로 실리므로 (예정시각, 편명)으로 한 번만 셉니다.
  - 파싱에 실패하거나 값이 이상하면 기존 icn-arrivals.json 을 덮어쓰지 않고 exit 0 으로 끝납니다.
    (GitHub Actions 가 30분마다 실행: .github/workflows/icn-arrivals.yml)
"""
import html
import json
import re
import sys
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
URL = "https://makka.co.kr/airport/icn/arrivals"
OUT = Path(__file__).resolve().parent.parent / "icn-arrivals.json"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

STATUS_KO = {
    "예정": "scheduled",
    "지연": "delayed",
    "도착": "arrived",
    "착륙": "landed",
    "결항": "cancelled",
    "취소": "cancelled",
    "회항": "diverted",
}
# upcoming 목록에 넣을 = 아직 도착하지 않은 편
NOT_YET = {"scheduled", "delayed", "cancelled"}
ST_CODE = {"scheduled": "s", "delayed": "d", "cancelled": "c"}


def log(msg):
    print(msg, flush=True)


def fetch(url, timeout=25):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ko-KR,ko;q=0.9",
        "Cache-Control": "no-cache",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    return raw.decode("utf-8", "replace")


def parse_updated_at(page):
    m = re.search(r'기준\s*시각\s*<time[^>]*dateTime="([^"]+)"', page)
    if m:
        return m.group(1).strip()
    m = re.search(r'<meta\s+property="article:modified_time"\s+content="([^"]+)"', page)
    if m:
        return m.group(1).strip()
    return ""


def parse_rows(page):
    """오늘 도착편 표들에서 (예정시각, 편명) 기준으로 중복 없이 한 줄씩 뽑습니다."""
    rows = {}
    for tm in re.finditer(r'<table class="apt-t"[^>]*>(.*?)</table>', page, flags=re.S):
        seg = tm.group(1)
        for rm in re.finditer(r'<tr[^>]*>(.*?)</tr>', seg, flags=re.S):
            r = rm.group(1)
            mt = re.search(r'<td class="t">\s*<time[^>]*dateTime="([^"]+)"[^>]*>([^<]+)</time>', r)
            if not mt:
                continue
            sched = mt.group(1).strip()
            me = re.search(r'<td class="e">(.*?)</td>', r, flags=re.S)
            revised = ""
            if me:
                m2 = re.search(r'dateTime="([^"]+)"', me.group(1))
                if m2:
                    revised = m2.group(1).strip()
            mf = re.search(r'<td class="f">\s*<strong>([^<]+)</strong>', r)
            if not mf:
                continue
            fn = html.unescape(mf.group(1)).strip()
            ms = re.search(r'<span class="apt-b[^"]*">\s*([^<]+?)\s*</span>', r)
            st_ko = html.unescape(ms.group(1)).strip() if ms else ""
            mterm = re.search(r'data-l="터미널"[^>]*>\s*<b>([^<]+)</b>', r)
            term_raw = html.unescape(mterm.group(1)).strip() if mterm else ""
            term = "T1" if "1" in term_raw else ("T2" if "2" in term_raw else "")
            mc = re.search(r'<td class="c">(.*?)</td>', r, flags=re.S)
            origin = re.sub(r'<[^>]+>', '', mc.group(1)).strip() if mc else ""
            key = (sched, fn)
            if key in rows:
                continue
            rows[key] = {
                "sched": sched,
                "revised": revised,
                "fn": fn,
                "origin": html.unescape(origin),
                "status": STATUS_KO.get(st_ko, st_ko or "unknown"),
                "term": term,
            }
    return list(rows.values())


def to_dt(s):
    return datetime.fromisoformat(s).astimezone(KST)


def build(page, now=None):
    updated_at = parse_updated_at(page)
    if not updated_at:
        raise ValueError("updated_at(기준 시각)을 찾지 못했습니다")
    upd_dt = to_dt(updated_at)
    rows = parse_rows(page)
    if len(rows) < 100:
        raise ValueError("도착편 표에서 읽은 편이 너무 적습니다: %d편" % len(rows))
    if any(not r["term"] for r in rows):
        bad = sum(1 for r in rows if not r["term"])
        raise ValueError("터미널을 읽지 못한 편이 있습니다: %d편" % bad)

    for r in rows:
        sched_dt = to_dt(r["sched"])
        exp_dt = to_dt(r["revised"]) if r["revised"] else sched_dt
        r["sched_ts"] = int(sched_dt.timestamp() * 1000)
        r["exp_ts"] = int(exp_dt.timestamp() * 1000)
        r["hour"] = exp_dt.hour

    # 하루 시간대별(0~23시) — 도착 예정 시각의 시(0~23) 기준이라 24칸 합이 총편수와 같아요
    hours = [{"h": h, "total": 0, "t1": 0, "t2": 0} for h in range(24)]
    for r in rows:
        hrow = hours[r["hour"]]
        hrow["total"] += 1
        hrow["t1" if r["term"] == "T1" else "t2"] += 1

    bands = []
    for h0, h1, label in ((0, 6, "00~06시"), (6, 12, "06~12시"), (12, 18, "12~18시"), (18, 24, "18~24시")):
        seg = hours[h0:h1]
        tot = sum(x["total"] for x in seg)
        bands.append({
            "label": label, "h0": h0, "h1": h1, "total": tot,
            "t1": sum(x["t1"] for x in seg), "t2": sum(x["t2"] for x in seg),
            "per": round(tot / 6.0, 1),
        })

    st = Counter(r["status"] for r in rows)
    t1 = sum(1 for r in rows if r["term"] == "T1")
    t2 = sum(1 for r in rows if r["term"] == "T2")

    notyet = sorted((r for r in rows if r["status"] in NOT_YET), key=lambda r: (r["exp_ts"], r["fn"]))

    def window_stats(end_ms, start_ms):
        total = t1c = t2c = delayed = cancelled = 0
        for r in notyet:
            ts = r["exp_ts"]
            if ts < start_ms or ts > end_ms:
                continue
            if r["status"] == "cancelled":
                cancelled += 1
                continue
            total += 1
            if r["term"] == "T1":
                t1c += 1
            else:
                t2c += 1
            if r["status"] == "delayed":
                delayed += 1
        return {"total": total, "t1": t1c, "t2": t2c, "delayed": delayed, "cancelled": cancelled}

    upd_ms = int(upd_dt.timestamp() * 1000)
    next60 = window_stats(upd_ms + 3600 * 1000, upd_ms - 5 * 60 * 1000)

    # 앱의 [🔄 실시간 판단]이 지금 시각 기준으로 다시 계산할 수 있게, 아직 도착하지 않은 편을 시각(ms)·터미널·상태로 담아요
    upcoming = [
        {"ts": r["exp_ts"], "term": r["term"], "st": ST_CODE.get(r["status"], "s")}
        for r in notyet
    ]

    out = {
        "updated_at": updated_at,
        "date": upd_dt.strftime("%Y-%m-%d"),
        "source": "makka.co.kr/airport/icn/arrivals (공공데이터포털 인천공항 도착 정보)",
        "total": len(rows),
        "t1": t1,
        "t2": t2,
        "status": {
            "scheduled": st.get("scheduled", 0),
            "delayed": st.get("delayed", 0),
            "arrived": st.get("arrived", 0),
            "landed": st.get("landed", 0),
            "cancelled": st.get("cancelled", 0),
        },
        "hours": hours,
        "bands": bands,
        "next60": next60,
        "upcoming": upcoming,
    }
    return out, rows


def main():
    try:
        page = fetch(URL)
    except Exception as e:  # noqa: BLE001
        log("[icn-arrivals] fetch 실패 — 기존 파일 유지: %r" % (e,))
        return 0
    try:
        data, rows = build(page)
    except Exception as e:  # noqa: BLE001
        log("[icn-arrivals] 파싱 실패 — 기존 파일 유지: %r" % (e,))
        return 0

    text = json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n"
    old = OUT.read_text(encoding="utf-8") if OUT.exists() else None
    if old == text:
        log("[icn-arrivals] 변경 없음 (%s · %d편)" % (data["updated_at"], data["total"]))
        return 0
    OUT.write_text(text, encoding="utf-8")
    n = data["next60"]
    log("[icn-arrivals] 저장 %s · 총 %d편(T1 %d/T2 %d) · 지연 %d · 결항 %d · 다음 1시간 %d편(T1 %d/T2 %d, 지연 %d)"
        % (data["updated_at"], data["total"], data["t1"], data["t2"],
           data["status"]["delayed"], data["status"]["cancelled"],
           n["total"], n["t1"], n["t2"], n["delayed"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
