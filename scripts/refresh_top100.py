#!/usr/bin/env python3
"""free-video-gen TOP 100 3일 주기 새로고침 스크립트.

- GitHub REST API(gh cli 인증)로 100개 저장소의 최신 스타 수·라이선스·최근 푸시일·생존(404)을 실측 갱신
- 404/삭제 저장소는 제거하고 reserve(예비 후보)에서 스타 순으로 승격
- 스타 수 기준 재정렬 후 rank 1..N 재부여, starDelta(직전 대비) 기록
- 최근 생성된 신규 급상승 후보를 GitHub Search로 찾아 rising[]에 기록
- data/projects.json, data/projects.js, README.md 갱신, updatedAt(YYYY-MM-DD HH:mm KST) 기록

사용:  python3 projects/261218-free-video-gen/scripts/refresh_top100.py
"""
import json, subprocess, sys, time, urllib.parse, datetime, zoneinfo
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_JSON = ROOT / "data" / "projects.json"
DATA_JS = ROOT / "data" / "projects.js"
README = ROOT / "README.md"
KST = zoneinfo.ZoneInfo("Asia/Seoul")

CATS = ["영상생성 모델", "실행 도구·UI", "자동 제작·편집", "립싱크·모션·캐릭터", "화질·보간·편집보조"]
PERMISSIVE = {"MIT", "Apache-2.0", "BSD-3-Clause", "Unlicense"}
COPYLEFT = {"GPL-3.0", "AGPL-3.0"}
AUTO_COMM = {"상업이용 가능", "조건부 상업이용 (소스공개)", "라이선스 확인 필요"}

def gh(args, retries=3):
    for attempt in range(retries):
        p = subprocess.run(["gh"] + args, capture_output=True, text=True)
        if p.returncode == 0:
            return p.stdout, None
        err = p.stderr.strip()
        if "HTTP 404" in err or "Not Found" in err:
            return None, "404"
        if attempt < retries - 1:
            time.sleep(3 * (attempt + 1))
    return None, err[:200]

def map_license(spdx):
    if spdx in ("MIT", "Apache-2.0", "GPL-3.0", "AGPL-3.0", "BSD-3-Clause", "Unlicense"):
        return spdx
    return "커뮤니티/확인필요"

def auto_commercial(spdx):
    if spdx in PERMISSIVE: return "상업이용 가능"
    if spdx in COPYLEFT: return "조건부 상업이용 (소스공개)"
    return "라이선스 확인 필요"

def fetch_repo(repo):
    out, err = gh(["api", f"repos/{repo}"])
    if out is None:
        return None, err
    try:
        d = json.loads(out)
    except Exception as e:
        return None, f"parse:{e}"
    return {
        "full_name": d.get("full_name") or repo,
        "url": d.get("html_url") or f"https://github.com/{repo}",
        "stars": int(d.get("stargazers_count") or 0),
        "license": (d.get("license") or {}).get("spdx_id"),
        "description": d.get("description") or "",
        "pushed_at": str(d.get("pushed_at") or "")[:10],
        "archived": bool(d.get("archived")),
    }, None

def apply_meta(entry, meta):
    """Update live fields on an entry (curated fields kept)."""
    old_repo = entry.get("repo")
    entry["repo"] = meta["full_name"]
    entry["url"] = meta["url"]
    entry["stars"] = meta["stars"]
    entry["pushedAt"] = meta["pushed_at"]
    if meta.get("description"):
        entry["description"] = meta["description"]
    lic = map_license(meta.get("license"))
    entry["license"] = lic
    labels = entry.setdefault("labels", {})
    labels["license"] = lic
    if labels.get("commercial") in AUTO_COMM:
        labels["commercial"] = auto_commercial(meta.get("license"))
    return old_repo != entry["repo"]

def search_rising(existing, window_days=120, min_stars=100, limit=10):
    """Find recently created, fast-rising AI-video repos not already in the list."""
    since = (datetime.datetime.now(KST) - datetime.timedelta(days=window_days)).strftime("%Y-%m-%d")
    queries = [
        f'"video generation" in:name,description created:>{since} stars:>{min_stars}',
        f'"text to video" OR "text-to-video" in:name,description created:>{since} stars:>{min_stars}',
        f'"image to video" OR "image-to-video" in:name,description created:>{since} stars:>{min_stars}',
        f'lipsync OR "lip sync" OR "talking head" in:name,description created:>{since} stars:>{min_stars}',
        f'"AI video" OR "video editor" OR shorts in:name,description created:>{since} stars:>{min_stars}',
        f'"video upscaler" OR "frame interpolation" OR "video super resolution" in:name,description created:>{since} stars:>{min_stars}',
    ]
    relevant = ("video", "lipsync", "lip sync", "talking", "avatar", "shorts", "film", "movie", "animation",
                "upscal", "interpolat", "frame", "영상", "短剧", "漫剧")
    exclude_words = ("awesome", "prompt", "reverse", "2api", "openai-compatible", "openai compatible",
                     "collection of", "curated", "n8n", "workflow template", "cheat sheet")
    found = {}
    for q in queries:
        enc = urllib.parse.quote(q)
        out, err = gh(["api", f"search/repositories?q={enc}&sort=stars&order=desc&per_page=30"])
        if out is None:
            print(f"[warn] rising search failed: {q[:50]} :: {err}", flush=True)
            time.sleep(2)
            continue
        try:
            items = json.loads(out).get("items", [])
        except Exception:
            continue
        for it in items:
            fn = it.get("full_name", "")
            if not fn or fn in existing or fn in found:
                continue
            desc = (it.get("description") or "")
            text = (fn + " " + desc).lower()
            if not any(k in text for k in relevant):
                continue
            if any(k in text for k in exclude_words):
                continue
            if it.get("archived") or it.get("fork"):
                continue
            found[fn] = {
                "repo": fn,
                "url": it.get("html_url"),
                "stars": int(it.get("stargazers_count") or 0),
                "description": desc,
                "pushedAt": str(it.get("pushed_at") or "")[:10],
                "createdAt": str(it.get("created_at") or "")[:10],
                "license": (it.get("license") or {}).get("spdx_id"),
            }
        time.sleep(1.0)  # search API: 30 req/min
    rising = sorted(found.values(), key=lambda x: -x["stars"])[:limit]
    return rising

def write_readme(data):
    ps = data["projects"]
    from collections import Counter
    cc = Counter(p["category"] for p in ps)
    lines = []
    lines.append("# 🎬 무료 AI 영상생성 GitHub 소스 TOP 100")
    lines.append("")
    lines.append(f"- **마지막 업데이트:** {data['updatedAt']} · **{data.get('updateCycle','3일 주기 자동 업데이트')}**")
    lines.append(f"- **데이터 출처:** {data.get('source','GitHub REST API 실측')} — 스타 수·라이선스·최근 푸시일·생존 여부를 실제 API 응답으로 갱신")
    lines.append(f"- **수록:** 정확히 {len(ps)}개 저장소 · " + " / ".join(f"{c} {cc[c]}개" for c in CATS if cc[c]))
    lines.append("")
    lines.append("`index.html`을 열면 검색·카테고리 탭·해시태그 필터·표시 개수([20개][50개][100개])가 되는 카드 목록으로 볼 수 있습니다.")
    lines.append("")
    lines.append("| # | 프로젝트 | 저장소 | 카테고리 | ★ 스타 | 라이선스 | 사양 | 상업이용 | 해시태그 |")
    lines.append("|---:|---|---|---|---:|---|---|---|---|")
    for p in ps:
        L = p.get("labels", {})
        lines.append("| {} | {} | [{}]({}) | {} | {:,} | {} | {} | {} | {} |".format(
            p["rank"], p["name"].replace("|", "\\|"), p["repo"], p["url"], p["category"], p["stars"],
            L.get("license", p.get("license", "")), L.get("spec", ""), L.get("commercial", ""),
            " ".join(p.get("hashtags", []))))
    lines.append("")
    lines.append("## 주의")
    lines.append("")
    lines.append("- 라이선스와 필요 사양은 GitHub API와 각 저장소 공개 정보 기준 참고값입니다. 상업 이용 전 각 저장소 라이선스 원문을 확인하세요.")
    lines.append("- ⚠️ HunyuanVideo 계열(HunyuanVideo·HunyuanVideo-1.5·HunyuanVideo-I2V)은 커뮤니티 라이선스가 한국·EU·영국을 제외하므로 한국에서 상업 이용이 불가합니다.")
    lines.append("- Wav2Lip 오픈소스 버전과 Sonic(CC BY-NC-SA)은 비상업 한정입니다.")
    lines.append("")
    lines.append("## 3일 주기 자동 업데이트")
    lines.append("")
    lines.append("- `scripts/refresh_top100.py`가 GitHub REST API로 100개 저장소의 스타 수·라이선스·최근 푸시일·404 여부를 다시 확인하고, 404 저장소는 `reserve`에서 대체하며, 신규 급상승 후보를 `rising`에 기록합니다.")
    lines.append("- 실행: `python3 projects/261218-free-video-gen/scripts/refresh_top100.py` → `data/projects.json`·`data/projects.js`·`README.md` 갱신 → GitHub `main` 푸시 → Cloudflare Pages(`free-video-gen`) 배포.")
    lines.append("")
    README.write_text("\n".join(lines), encoding="utf-8")

def main():
    if not DATA_JSON.exists():
        print("data/projects.json 이 없습니다:", DATA_JSON); sys.exit(1)
    data = json.loads(DATA_JSON.read_text(encoding="utf-8"))
    projects = data.get("projects", [])
    reserve = data.get("reserve", [])
    now = datetime.datetime.now(KST)
    prev_updated = data.get("updatedAt", "—")

    checked = updated_stars = 0
    dead = []
    renamed = []
    errors = []

    # --- 1) verify top100 ---
    for p in projects:
        checked += 1
        meta, err = fetch_repo(p["repo"])
        if meta is None:
            if err == "404":
                dead.append(p)
                print(f"[dead] 404 {p['repo']} ({p['name']})", flush=True)
            else:
                errors.append((p["repo"], err))
                print(f"[warn] {p['repo']}: {err}", flush=True)
            continue
        old_stars = p.get("stars", 0)
        if apply_meta(p, meta):
            renamed.append((p["name"], meta["full_name"]))
        p["starsPrev"] = old_stars
        p["starDelta"] = p["stars"] - old_stars
        if p["starDelta"] != 0:
            updated_stars += 1

    # --- 2) verify reserve & promote on dead ---
    live_reserve = []
    for r in reserve:
        meta, err = fetch_repo(r["repo"])
        if meta is None:
            print(f"[reserve drop] {r['repo']} :: {err}", flush=True)
            continue
        if meta.get("archived"):
            print(f"[reserve drop] archived {r['repo']}", flush=True)
            continue
        apply_meta(r, meta)
        r["starsPrev"] = r.get("stars", meta["stars"]); r["starDelta"] = 0
        live_reserve.append(r)
    live_reserve.sort(key=lambda x: -x["stars"])

    dead_names = [d["name"] for d in dead]
    dead_repos = {d["repo"] for d in dead}
    projects = [p for p in projects if p["repo"] not in dead_repos]
    promoted = []
    while len(projects) < 100 and live_reserve:
        r = live_reserve.pop(0)
        r["promotedAt"] = now.strftime("%Y-%m-%d")
        projects.append(r); promoted.append(r["name"])
        print(f"[promote] {r['repo']} ({r['stars']:,}★) → TOP100", flush=True)
    if len(projects) < 100:
        print(f"[warn] reserve exhausted — {len(projects)}개만 유지", flush=True)

    # --- 3) sort & rank ---
    projects = projects[:100]
    projects.sort(key=lambda x: -x["stars"])
    for i, p in enumerate(projects, 1):
        p["rank"] = i
        p.setdefault("starsPrev", p["stars"]); p.setdefault("starDelta", 0)

    # --- 4) rising new candidates ---
    existing = {p["repo"] for p in projects} | {r["repo"] for r in live_reserve}
    try:
        rising = search_rising(existing)
    except Exception as e:
        print("[warn] rising search error:", e); rising = data.get("rising", [])
    data["rising"] = rising

    data["projects"] = projects
    data["reserve"] = live_reserve
    data["totalCount"] = len(projects)
    data["updatedAt"] = now.strftime("%Y-%m-%d %H:%M KST")
    data["updateCycle"] = "3일 주기 자동 업데이트"
    data.setdefault("source", "GitHub REST API 실측 (stars·license·pushed_at)")

    js_text = json.dumps(data, ensure_ascii=False, indent=1)
    DATA_JSON.write_text(js_text + "\n", encoding="utf-8")
    DATA_JS.write_text("window.FREE_VIDEO_DATA = " + js_text + ";\n", encoding="utf-8")
    write_readme(data)

    # --- 5) report ---
    print("\n===== refresh report =====")
    print(f"updatedAt      : {prev_updated} → {data['updatedAt']}")
    print(f"projects       : {len(projects)} / 100 (reserve {len(live_reserve)}개)")
    print(f"checked        : {checked} repos, stars changed: {updated_stars}, API errors: {len(errors)}")
    if renamed: print("renamed/moved  :", ", ".join(f"{a}→{b}" for a, b in renamed))
    print("dead removed   :", ", ".join(f"{n}" for n in dead_names) if dead_names else "없음")
    print("promoted       :", ", ".join(promoted) if promoted else "없음")
    gainers = sorted([p for p in projects if p.get("starDelta", 0) > 0], key=lambda x: -x["starDelta"])[:5]
    print("top gainers    :", "; ".join(f"{p['name']} +{p['starDelta']:,} (→{p['stars']:,})" for p in gainers) if gainers else "없음")
    print(f"rising         : {len(rising)}개")
    for r in rising:
        print(f"   - {r['repo']} ★{r['stars']:,} ({r.get('createdAt','')}) {r.get('description','')[:70]}")
    print("files          : data/projects.json, data/projects.js, README.md")
    print("========================")

if __name__ == "__main__":
    main()
