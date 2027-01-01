#!/usr/bin/env python3
"""
루트탭 (LootTap) 자동 갱신 파이프라인
=====================================
GitHub Actions에서 하루 2회(KST 10:00 / 22:00) 실행되어
 1) 신뢰할 수 있는 공개 피드에서 리딤코드 후보를 수집하고
 2) 규칙 기반 파서(기본값) 또는 Gemini API(환경변수 GEMINI_API_KEY가 있을 때만)로 코드를 추출한 뒤
 3) 서로 다른 3개 이상의 출처에서 같은 (게임, 코드)가 확인되고, 어느 출처도 만료로 표시하지 않은 것만 채택하고
 4) 만료된 항목을 제거·중복 제거·JSON 검증 후 data/items.json 과 data/meta.json 을 저장합니다.

범위
 - 게임 코드·PC/콘솔 보상 전용 사이트입니다. 경품·이벤트(category == "prize") 항목은
   목록에서 제외하며 다시 추가하지 않습니다.

안전 원칙
 - 네트워크 오류·파싱 실패 시 기존 데이터를 그대로 보존합니다. 절대 0건으로 덮어쓰지 않습니다.
 - 마감일이 지난 항목만 제거하며, 살아 있는 기존 항목은 어떤 이유로도 삭제하지 않습니다.
 - 원문 텍스트에 실제로 등장하지 않는 코드는 Gemini가 만들어도 채택하지 않습니다.
 - 비밀값(API 키)은 출력·기록하지 않습니다.

사용법
  python3 scripts/update_codes.py            # 갱신(변경 시 저장)
  python3 scripts/update_codes.py --dry-run  # 저장 없이 결과만 확인
  python3 scripts/update_codes.py --offline  # 네트워크 없이 검증·만료 정리만
"""
from __future__ import annotations

import argparse
import datetime as dt
import html as html_lib
import json
import os
import re
import sys
import tempfile
import urllib.error
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KST = dt.timezone(dt.timedelta(hours=9))
DEFAULT_DATA = ROOT / "data" / "items.json"
DEFAULT_META = ROOT / "data" / "meta.json"
UA = "LootTapCodeUpdater/1.0 (static-site code list updater; contact: repository owner)"
TIMEOUT = 15

# 게임별 신뢰 피드(게임당 2곳 이상). 같은 코드가 서로 다른 2개 이상 출처에서 확인돼야 신규 채택한다.
SOURCES = [
    {"game": "genshin",   "name": "CHCH Wiki 원신",      "url": "https://chchwiki.com/genshin/codes/"},
    {"game": "genshin",   "name": "Tooltip.GG 원신",     "url": "https://tooltip.gg/ko/gacha-games/genshin-impact/codes/"},
    {"game": "genshin",   "name": "게임스킴 원신",       "url": "https://gameskim.com/ko/codes/genshin-impact"},
    {"game": "starrail",  "name": "CHCH Wiki 스타레일",   "url": "https://chchwiki.com/starrail/codes/"},
    {"game": "starrail",  "name": "NextStage 스타레일",   "url": "https://ko.nextstage.tw/codes/honkai-star-rail"},
    {"game": "starrail",  "name": "게임스킴 스타레일",     "url": "https://gameskim.com/ko/codes/honkai-star-rail"},
    {"game": "zzz",       "name": "GachaFeed 젠레스",     "url": "https://gachafeed.moe/ko/zzz/codes/"},
    {"game": "zzz",       "name": "게임스킴 젠레스",      "url": "https://gameskim.com/ko/codes/zenless-zone-zero"},
    {"game": "zzz",       "name": "Tooltip.GG 젠레스",    "url": "https://tooltip.gg/ko/gacha-games/zenless-zone-zero/codes/"},
    {"game": "nikke",     "name": "게임토리 니케",        "url": "https://gametory.kr/coupon/nikke/"},
    {"game": "nikke",     "name": "패치온 니케",          "url": "https://gamepatchkr.com/coupons/nikke"},
    {"game": "nikke",     "name": "GachaFeed 니케",       "url": "https://gachafeed.moe/ko/nikke/codes/"},
    {"game": "wuwa",      "name": "WUWA Base",           "url": "https://wuwabase.com/codes/"},
    {"game": "wuwa",      "name": "Tooltip.GG 명조",      "url": "https://tooltip.gg/ko/wuthering-waves/codes/"},
    {"game": "cookierun-kingdom", "name": "게임토리 쿠키런 킹덤", "url": "https://gametory.kr/coupon/cookierun-kingdom/"},
    {"game": "cookierun-kingdom", "name": "설탕노움의 비밀창고", "url": "https://sugargnome.com/ckk/coupon"},
    {"game": "eversoul",  "name": "CodeDrop 에버소울",    "url": "https://codedropkr.com/guide/lunar-eversoul/"},
    {"game": "eversoul",  "name": "인포파인드 에버소울",  "url": "https://dikr.co.kr/game/coupons/honey-lunar-eversoul/"},
    {"game": "afkjourney","name": "MMODude AFK Journey", "url": "https://www.mmodude.com/codes/afk-journey/"},
    {"game": "baseballgo","name": "CodeDrop 프로야구GO",  "url": "https://codedropkr.com/guide/baseball-go-2026/"},
    {"game": "roblox",    "name": "GeekChamp Roblox",    "url": "https://geekchamp.com/roblox-promo-codes-list/"},
    {"game": "roblox",    "name": "TheWizardGamer Roblox", "url": "https://thewizardgamer.com/codes/roblox"},
    {"game": "valorant",  "name": "GamsGo 발로란트",      "url": "https://www.gamsgo.com/ko/blog/valorant-codes"},
]

GAME_NAMES = {
    "genshin": ("원신", "gamecode"), "starrail": ("붕괴: 스타레일", "gamecode"),
    "zzz": ("젠레스 존 제로", "gamecode"), "nikke": ("승리의 여신: 니케", "gamecode"),
    "wuwa": ("명조: 워더링 웨이브", "gamecode"), "cookierun-kingdom": ("쿠키런: 킹덤", "gamecode"),
    "eversoul": ("에버소울", "gamecode"), "afkjourney": ("AFK: 새로운 여정", "gamecode"),
    "baseballgo": ("프로야구GO", "gamecode"), "roblox": ("로블록스", "pcconsole"),
    "valorant": ("발로란트", "pcconsole"), "butcherhero": ("버쳐히어로", "gamecode"),
    "brawlstars": ("브롤스타즈", "gamecode"), "clashroyale": ("클래시 로얄", "gamecode"),
}
# 이 사이트는 게임 코드·PC/콘솔 보상 전용이다. 경품·이벤트(category == "prize")는 수집하지 않는다.
EXCLUDED_CATEGORIES = {"prize"}

# 코드가 아닌 흔한 대문자 토큰(오탐 방지)
BLOCKLIST = {
    "HTML", "HTTP", "HTTPS", "JSON", "NULL", "TRUE", "FALSE", "KST", "UTC", "URL", "API",
    "IOS", "ANDROID", "PC", "STEAM", "FAQ", "NEW", "LIVE", "GAME", "CODE", "COUPON",
    "EVENT", "OFFICIAL", "NOTICE", "UPDATE", "GOOGLE", "APPLE", "NEXON", "RIOT",
    "YOUTUBE", "TWITCH", "NAVER", "KAKAO", "EPIC", "PLAY", "STORE", "EVENTS",
    "CODES", "COPY", "REDEEM", "BONUS", "LIVE", "TOOL", "GUIDE", "MENU", "HOME",
    "NOTIFY", "FACEBOOK", "INSTAGRAM", "EXPIRED", "GAMSGO", "GEEKCHAMP", "ROCODES",
    "MMODUDE", "TOOLTIP", "NEXTSTAGE", "SITE", "PAGE", "LOGIN", "SEARCH", "CLICK",
}

CODE_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_#!\-]{2,23}")


# ------------------------------------------------------------------ 유틸
def now_kst(fixed_today: str | None = None) -> dt.datetime:
    if fixed_today:
        y, m, d = (int(x) for x in fixed_today.split("-"))
        return dt.datetime(y, m, d, 16, 0, tzinfo=KST)
    return dt.datetime.now(KST)


def today_str(now: dt.datetime) -> str:
    return now.astimezone(KST).strftime("%Y-%m-%d")


def parse_deadline_ms(value: str | None) -> int | None:
    """'YYYY-MM-DD' → 그날 23:59:59 KST, 'YYYY-MM-DDTHH:mm' → 그 시각 KST (ms)."""
    if not value:
        return None
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2}))?$", str(value).strip())
    if not m:
        return None
    y, mo, da = int(m.group(1)), int(m.group(2)), int(m.group(3))
    has_time = m.group(4) is not None
    hh = int(m.group(4)) if has_time else 23
    mi = int(m.group(5)) if has_time else 59
    ss = 0 if has_time else 59
    d = dt.datetime(y, mo, da, hh, mi, ss, tzinfo=KST)
    return int(d.timestamp() * 1000)


def is_expired(item: dict, now: dt.datetime) -> bool:
    ms = parse_deadline_ms(item.get("deadline") or item.get("expires"))
    return ms is not None and int(now.timestamp() * 1000) > ms


def is_excluded_item(item: dict) -> bool:
    """경품·이벤트(prize) 항목인지 — 있으면 목록에서 제거하고 다시 추가하지 않는다."""
    return (item.get("category") in EXCLUDED_CATEGORIES
            or item.get("cat") == "prize"
            or item.get("game") == "prize-events")


def log(msg: str) -> None:
    print(msg, flush=True, file=sys.stderr if msg.startswith("!") else sys.stdout)


# ------------------------------------------------------------------ 수집
class _TextExtractor(HTMLParser):
    """HTML에서 보이는 텍스트만 뽑는다 (script/style 제외)."""
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self._skip += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(raw: str) -> str:
    p = _TextExtractor()
    try:
        p.feed(raw)
    except Exception:
        return re.sub(r"<[^>]+>", " ", raw)
    return html_lib.unescape("\n".join(p.parts))


def fetch_text(url: str) -> str | None:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/xhtml+xml"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            if getattr(resp, "status", 200) != 200:
                return None
            ctype = resp.headers.get("Content-Type", "")
            charset = "utf-8"
            m = re.search(r"charset=([\w\-]+)", ctype)
            if m:
                charset = m.group(1)
            return resp.read().decode(charset, errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        log(f"! fetch failed: {url} ({type(exc).__name__})")
        return None


def looks_like_code(tok: str) -> bool:
    if tok.upper() in BLOCKLIST:
        return False
    if len(tok) < 4 or len(tok) > 24:
        return False
    if tok.isdigit():
        return False
    if re.fullmatch(r"20\d{2}", tok):  # 연도
        return False
    if re.fullmatch(r"[Dd]-\d{1,3}", tok):  # D-7 같은 D-day 표기
        return False
    upper = sum(1 for ch in tok if ch.isupper())
    has_digit = bool(re.search(r"\d", tok))
    # 숫자가 있거나, 대문자가 2개 이상(ALL CAPS 또는 camelCase 코드)일 때만 코드로 본다
    return has_digit or upper >= 2


def extract_rule_candidates(text: str, game: str) -> dict[str, dict]:
    """결정적 규칙 파서.

    backtick(`CODE`) 또는 따옴표/코드 태그 주변, 그리고 'CODE 복사' 형태로 등장하는
    토큰만 후보로 본다. (본문 아무 단어나 주워 담지 않는다.)
    """
    cands: dict[str, dict] = {}
    patterns = [
        r"`([^`\n]{3,30})`",
        r"[“\"']([A-Za-z0-9][A-Za-z0-9_#!\-]{2,23})[”\"']",
        r"(?:^|\s)([A-Za-z0-9][A-Za-z0-9_#!\-]{2,23})\s*복사",
        r"(?:코드|code)\s*[:：]?\s*([A-Za-z0-9][A-Za-z0-9_#!\-]{3,23})",
        r"(?m)^[ \t]*([A-Za-z0-9][A-Za-z0-9_#!\-]{3,23})[ \t]*$",  # 표/목록에서 한 줄 전체가 코드인 경우
    ]
    for pat in patterns:
        for m in re.finditer(pat, text, flags=re.IGNORECASE if "code" in pat else 0):
            tok = m.group(1).strip()
            if not CODE_TOKEN_RE.fullmatch(tok):
                continue
            if not looks_like_code(tok):
                continue
            key = tok.lower()
            if key not in cands:
                cands[key] = {"code": tok, "game": game}

    # 'CODE 복사' 근처에서 만료/보상 문맥을 느슨하게 읽는다(있으면 보관, 없으면 미발표)
    expired_hints = ("입력 불가", "만료됨", "기간 만료", "종료됨", "종료되었", "만료되었", "expired")
    # 페이지 안에서 "만료된 쿠폰/끝난 코드" 같은 하위 목록이 시작되는 위치 — 그 뒤에 나오는 코드는 만료로 본다
    low_text = text.lower()
    section_markers = ("만료된 쿠폰", "만료된 코드", "종료된 코드", "끝난 코드", "expired codes", "expired coupons")
    expired_from = len(text)
    for mk in section_markers:
        p = low_text.find(mk.lower())
        if 0 <= p < expired_from:
            expired_from = p
    for key, c in cands.items():
        idx = low_text.find(key)
        ctx = text[max(0, idx - 160): idx + 260] if idx >= 0 else ""
        dl = re.search(r"(20\d{2})[.\-](\d{1,2})[.\-](\d{1,2})", ctx)
        if dl and "만료" in ctx:
            c["expires"] = f"{dl.group(1)}-{int(dl.group(2)):02d}-{int(dl.group(3)):02d}"
        low = ctx.lower()
        c["expired"] = any(h in low for h in expired_hints) or (idx >= expired_from)
    return cands


# ------------------------------------------------------------------ Gemini (선택)
def gemini_extract(raw_text: str, game: str, source_url: str) -> list[dict] | None:
    """GEMINI_API_KEY가 있을 때만 호출. 원문에 없는 코드는 호출자가 다시 걸러낸다."""
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        return None
    model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    prompt = (
        "다음은 한국 게임 리딤코드 안내 페이지에서 뽑은 텍스트다. "
        "텍스트에 그대로 적힌, 지금 사용할 수 있는 리딤코드만 JSON 배열로 추출하라. "
        "원문에 없는 코드를 추측하거나 새로 만들지 말라. 만료된 코드는 빼라.\n"
        "형식: [{\"game\":\"%s\",\"code\":\"...\",\"reward\":\"...\",\"expires\":\"YYYY-MM-DD 또는 null\",\"official\":true}]\n"
        "텍스트:\n%s" % (game, raw_text[:12000])
    )
    body = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0, "responseMimeType": "application/json"},
    }).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=body,
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key, "User-Agent": UA},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        log(f"! gemini call failed ({type(exc).__name__}) → 규칙 기반으로 계속")
        return None
    try:
        text_out = payload["candidates"][0]["content"]["parts"][0]["text"]
        text_out = re.sub(r"^```(?:json)?|```$", "", text_out.strip(), flags=re.M).strip()
        arr = json.loads(text_out)
        if not isinstance(arr, list):
            return None
    except (KeyError, IndexError, TypeError, ValueError):
        log("! gemini response parse failed → 규칙 기반으로 계속")
        return None
    out = []
    for row in arr:
        if not isinstance(row, dict):
            continue
        code = str(row.get("code") or "").strip()
        if not code or not CODE_TOKEN_RE.fullmatch(code):
            continue
        # ★ 원문에 없는 코드 생성 금지 검증: 원문(raw_text)에 그대로 있어야만 채택
        if code not in raw_text and code.lower() not in raw_text.lower():
            continue
        out.append({
            "code": code,
            "game": game,
            "reward": str(row.get("reward") or "").strip() or None,
            "expires": row.get("expires") if isinstance(row.get("expires"), str) else None,
            "official": bool(row.get("official")),
        })
    log(f"  gemini({source_url}): {len(out)} candidates")
    return out


# ------------------------------------------------------------------ 핵심 로직
def load_items(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and isinstance(data.get("items"), list):
        data = data["items"]
    if not isinstance(data, list) or not data:
        raise ValueError("items.json 이 비어 있거나 배열이 아닙니다")
    for i, it in enumerate(data):
        if not isinstance(it, dict) or not it.get("id") or not it.get("title"):
            raise ValueError(f"items.json[{i}] 스키마 오류")
    return data


def collect_candidates(sources: list[dict], offline: bool) -> tuple[dict[tuple[str, str], dict], int, int]:
    """(game, code_lower) → {code, game, sources:{url}, reward, expires, official} 집계."""
    agg: dict[tuple[str, str], dict] = {}
    ok = failed = 0
    if offline:
        return agg, ok, failed
    for src in sources:
        raw = fetch_text(src["url"])
        if raw is None:
            failed += 1
            continue
        ok += 1
        text = html_to_text(raw)
        found: dict[str, dict] = extract_rule_candidates(text, src["game"])
        if os.environ.get("GEMINI_API_KEY"):
            g = gemini_extract(text, src["game"], src["url"])
            if g:
                for row in g:
                    found.setdefault(row["code"].lower(), row)
        for key, c in found.items():
            k = (src["game"], key)
            slot = agg.setdefault(k, {"code": c["code"], "game": src["game"], "sources": {}, "reward": None,
                                      "expires": None, "official": False, "expired": False})
            slot["sources"][src["url"]] = src["name"]
            if c.get("reward") and not slot["reward"]:
                slot["reward"] = c["reward"]
            if c.get("expires") and not slot["expires"]:
                slot["expires"] = c["expires"]
            if c.get("official"):
                slot["official"] = True
            if c.get("expired"):
                slot["expired"] = True
    return agg, ok, failed


def build_new_item(cand: dict, today: str) -> dict:
    game = cand["game"]
    name, category = GAME_NAMES.get(game, (game, "gamecode"))
    if category in EXCLUDED_CATEGORIES:  # 경품·이벤트는 신규 항목으로 만들지 않는다
        category = "gamecode"
    code = cand["code"]
    slug = re.sub(r"[^a-z0-9]+", "-", code.lower()).strip("-")[:28]
    first_url = sorted(cand["sources"].keys())[0]
    return {
        "id": f"{game}-{slug}-auto",
        "game": game, "gameName": name, "category": category, "cat": game,
        "title": f"{code} 리딤코드", "desc": "자동 수집·교차 검증된 리딤코드 (상세 보상은 원문 확인)",
        "host": None, "prize": None,
        "reward": cand.get("reward") or "보상은 게임에서 확인",
        "code": code, "codeLabel": "리딤코드",
        "url": None, "urlLabel": None,
        "deadline": cand.get("expires"), "expires": cand.get("expires"), "dday": None,
        "deadlineNote": None if cand.get("expires") else "종료일 미발표",
        "recurring": None, "status": "active", "note": None,
        "sourceUrl": first_url,
        "verifiedAt": today, "verifiedDate": today, "checked": today,
        "tags": [game, category, "auto"],
    }


def min_sources() -> int:
    """신규 코드 채택에 필요한 서로 다른 출처 수. 기본 3곳(오탐·만료 혼재를 걸러내기 위해)."""
    try:
        return max(2, int(os.environ.get("LOOTTAP_MIN_SOURCES", "3")))
    except ValueError:
        return 3


def update(items: list[dict], now: dt.datetime, offline: bool) -> tuple[list[dict], dict]:
    today = today_str(now)
    report = {"added": [], "removed": [], "excluded": [], "duplicated": [], "candidates": 0, "sourcesOk": 0, "sourcesFailed": 0}

    # 1) 경품·이벤트(prize) 제외 + 만료된 항목 제거 (마감일이 지난 것만)
    kept: list[dict] = []
    for it in items:
        if is_excluded_item(it):
            report["excluded"].append(it.get("id"))
        elif is_expired(it, now):
            report["removed"].append(it.get("id"))
        else:
            kept.append(it)

    # 2) 중복 제거 — id 중복 및 (게임, 코드 대소문자 무시) 중복
    seen_ids: set[str] = set()
    seen_codes: set[tuple[str, str]] = set()
    deduped: list[dict] = []
    for it in kept:
        if it["id"] in seen_ids:
            report["duplicated"].append(it["id"])
            continue
        code = (it.get("code") or "").strip().lower()
        g = it.get("game") or it.get("cat") or ""
        if code:
            if (g, code) in seen_codes:
                report["duplicated"].append(it["id"])
                continue
            seen_codes.add((g, code))
        seen_ids.add(it["id"])
        deduped.append(it)

    # 3) 신규 후보 수집 — 서로 다른 2개 이상 출처에서 확인된 코드만 채택
    agg, ok, failed = collect_candidates(SOURCES, offline)
    report["sourcesOk"], report["sourcesFailed"] = ok, failed
    report["candidates"] = len(agg)
    need = min_sources()
    for (game, code_lower), cand in sorted(agg.items()):
        if game == "prize-events" or GAME_NAMES.get(game, (game, "gamecode"))[1] in EXCLUDED_CATEGORIES:
            continue
        if len(cand["sources"]) < need:
            continue
        if cand.get("expired"):  # 어느 한 출처라도 만료로 표시하면 채택하지 않는다
            continue
        if (game, code_lower) in seen_codes:
            continue
        if cand.get("expires") and parse_deadline_ms(cand["expires"]) is not None and is_expired({"deadline": cand["expires"]}, now):
            continue
        new_it = build_new_item(cand, today)
        if new_it["id"] in seen_ids:
            continue
        seen_ids.add(new_it["id"])
        seen_codes.add((game, code_lower))
        deduped.append(new_it)
        report["added"].append(new_it["id"])

    return deduped, report


def atomic_write_json(path: Path, payload) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=1) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="LootTap 자동 코드 갱신 파이프라인")
    ap.add_argument("--dry-run", action="store_true", help="저장하지 않고 결과만 출력")
    ap.add_argument("--offline", action="store_true", help="네트워크 수집 없이 검증·만료 정리만")
    ap.add_argument("--data", default=str(DEFAULT_DATA), help="items.json 경로")
    ap.add_argument("--meta", default=str(DEFAULT_META), help="meta.json 경로")
    ap.add_argument("--today", default=None, help="기준 날짜 YYYY-MM-DD (테스트용)")
    args = ap.parse_args(argv)

    data_path, meta_path = Path(args.data), Path(args.meta)
    now = now_kst(args.today)
    mode = "gemini" if os.environ.get("GEMINI_API_KEY") else "rules"

    try:
        items = load_items(data_path)
    except Exception as exc:  # noqa: BLE001
        log(f"! 기존 데이터를 읽을 수 없어 중단합니다(기존 파일 보존): {exc}")
        return 2

    before = len(items)
    updated, report = update(items, now, args.offline)

    # 안전장치: 결과가 0건이거나 살아 있는 항목이 대량으로 사라지면 저장하지 않는다
    if len(updated) == 0:
        log("! 결과가 0건이라 저장하지 않습니다 (기존 데이터 보존)")
        return 3
    if before - len(report["removed"]) - len(report["excluded"]) - len(report["duplicated"]) <= 0:
        log("! 살아 있는 항목이 0건이라 저장하지 않습니다 (기존 데이터 보존)")
        return 3

    # 유효성 검증
    try:
        blob = json.dumps(updated, ensure_ascii=False)
        assert json.loads(blob)[0]["id"] == updated[0]["id"]
    except Exception as exc:  # noqa: BLE001
        log(f"! 결과 JSON 검증 실패 — 저장하지 않습니다: {exc}")
        return 4

    old_meta = {}
    if meta_path.exists():
        try:
            old_meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            old_meta = {}

    games = sorted({it.get("game") for it in updated if it.get("category") != "prize" and it.get("game")})
    meta = dict(old_meta) if isinstance(old_meta, dict) else {}
    meta.update({
        "siteName": "루트탭 (LootTap)",
        "schemaVersion": 1,
        "updatedAt": now.isoformat(timespec="seconds"),
        "checkedDate": today_str(now),
        "mode": mode,
        "generator": "scripts/update_codes.py",
        "count": len(updated),
        "codeCount": sum(1 for it in updated if it.get("code")),
        "games": games,
        "lastRun": {
            "at": now.isoformat(timespec="seconds"),
            "mode": mode,
            "offline": bool(args.offline),
            "sourcesOk": report["sourcesOk"],
            "sourcesFailed": report["sourcesFailed"],
            "candidates": report["candidates"],
            "added": len(report["added"]),
            "removed": len(report["removed"]),
            "duplicated": len(report["duplicated"]),
        },
    })

    log(f"mode={mode} offline={args.offline} today={today_str(now)}")
    log(f"items: {before} → {len(updated)} (added {len(report['added'])}, removed {len(report['removed'])}, excluded {len(report['excluded'])}, dup {len(report['duplicated'])})")
    log(f"sources: ok {report['sourcesOk']} / failed {report['sourcesFailed']}, candidates {report['candidates']}")
    if report["added"]:
        log("added: " + ", ".join(report["added"]))
    if report["removed"]:
        log("removed(expired): " + ", ".join(str(x) for x in report["removed"]))
    if report["excluded"]:
        log("excluded(prize): " + ", ".join(str(x) for x in report["excluded"]))

    if args.dry_run:
        log("--dry-run: 파일을 쓰지 않았습니다.")
        return 0

    changed = updated != items
    if changed:
        atomic_write_json(data_path, updated)
        log(f"saved {data_path} ({len(updated)} items)")
    else:
        log("items.json 변경 없음 (기존 데이터 유지)")
    atomic_write_json(meta_path, meta)
    log(f"saved {meta_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
