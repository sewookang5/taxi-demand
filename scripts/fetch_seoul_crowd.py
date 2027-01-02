#!/usr/bin/env python3
"""서울 실시간 도시데이터(citydata_ppltn) 스냅샷 -> seoul-crowd.json

'서울 쏠까?' 거점 3곳(강남역 · 이태원 관광특구 · 종로·청계 관광특구)의
실시간 인구 혼잡도(여유/보통/약간 붐빔/붐빔)와 추정 인원을 받아 저장합니다.
  - 환경변수 SEOUL_API_KEY (GitHub Actions Secrets) 필요
  - 에러 로그에 인증키가 노출되지 않도록 URL/예외 메시지에서 키를 마스킹합니다.
  - 조회 실패 시 기존 seoul-crowd.json 을 덮어쓰지 않고 exit 0 으로 끝납니다.
"""
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
OUT = Path(__file__).resolve().parent.parent / "seoul-crowd.json"

# taxi-demand-repo/index.html SEOUL_HUBS 키와 동일
HUBS = [
    ("gangnam", "강남역", "강남역"),
    ("itaewon", "이태원", "이태원 관광특구"),
    ("jongno", "종로", "종로·청계 관광특구"),
]


def log(msg):
    print(msg, flush=True)


def mask(text, key):
    if not key:
        return str(text)
    return str(text).replace(key, "***")


def fetch_hub(key, area_name, timeout=15):
    encoded = urllib.parse.quote(area_name)
    url = f"http://openapi.seoul.go.kr:8088/{key}/json/citydata_ppltn/1/5/{encoded}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", "replace")
    data = json.loads(raw)
    rows = data.get("SeoulRtd.citydata_ppltn")
    if not isinstance(rows, list) or not rows:
        res = data.get("RESULT") or {}
        raise ValueError(f"empty ({res.get('CODE', 'NO_DATA')})")
    p = rows[0]
    return {
        "area_nm": str(p.get("AREA_NM") or area_name),
        "area_cd": str(p.get("AREA_CD") or ""),
        "congest_lvl": str(p.get("AREA_CONGEST_LVL") or ""),
        "congest_msg": str(p.get("AREA_CONGEST_MSG") or ""),
        "ppltn_min": int(p.get("AREA_PPLTN_MIN") or 0),
        "ppltn_max": int(p.get("AREA_PPLTN_MAX") or 0),
        "ppltn_time": str(p.get("PPLTN_TIME") or ""),
    }


def main():
    key = (os.environ.get("SEOUL_API_KEY") or "").strip()
    if not key:
        log("[seoul-crowd] SEOUL_API_KEY 미설정 — 기존 파일 유지")
        return 0

    hubs_out = {}
    ok_count = 0
    for hub_key, short_name, area_name in HUBS:
        try:
            row = fetch_hub(key, area_name)
            hubs_out[hub_key] = row
            ok_count += 1
            log(f"[seoul-crowd] {short_name} -> {row['area_nm']} | {row['congest_lvl']} | {row['ppltn_min']:,}~{row['ppltn_max']:,}명 ({row['ppltn_time']})")
        except Exception as e:
            log(f"[seoul-crowd] {short_name} 실패: {mask(e, key)}")

    if ok_count == 0:
        log("[seoul-crowd] 3곳 모두 실패 — 기존 파일 유지")
        return 0

    now_kst = datetime.now(KST).strftime("%Y-%m-%dT%H:%M:%S+09:00")
    out = {
        "updated_at": now_kst,
        "source": "서울 열린데이터광장 실시간 도시데이터 (citydata_ppltn)",
        "hubs": hubs_out,
    }
    text = json.dumps(out, ensure_ascii=False, separators=(",", ":")) + "\n"
    old = OUT.read_text(encoding="utf-8") if OUT.exists() else None
    if old == text:
        log("[seoul-crowd] 변경 없음")
        return 0
    OUT.write_text(text, encoding="utf-8")
    log(f"[seoul-crowd] 저장 완료 ({ok_count}/3곳)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
