"""genshin-db 원본 -> RAG 검색용 문서 (P1 기본 단계 1-1 문서 전처리, 1-2 청킹의 입력).

문서 1개 = 검색 단위 1개. 종류(kind)
  character      : 캐릭터 프로필 (원소·무기·성급·지역·소속·칭호·설명)
  talent         : 스킬·고유 특성 1개 (일반 공격 / 원소 스킬 / 원소 폭발 / 고유 특성 N)
  constellation  : 명의 자리 1~6 (캐릭터 1명당 1문서)
  weapon         : 무기 (종류·성급·주옵션·효과·1재련 효과·설명)
  artifact       : 성유물 세트 (1·2·4세트 효과, 부위 이름)
  patch          : 패치 변경 기록 1건 (data/patch_changes.json, collector가 만든 것)
  (심화 1-1에서 추가)
  domain         : 비경 1곳 (I~IV 단계를 하나로: 종류·지역·요일·추천 원소·보상·지맥 이상·등장 적)
  enemy          : 적 1종 (우두머리·정예·일반, 분류, 드랍, 설명)
  material       : 육성 재료 1개 (돌파·특성·무기 돌파 소재, 지역 특산물 등: 성급·종류·획득처)
  growth         : 캐릭터 1명의 육성 재료 합계 (돌파 1~6단계, 특성 1개 Lv.2~10. 모라 제외)

메타데이터 (모든 문서 공통, 심화 1-1): title(제목) · category(카테고리) · data_version(데이터 버전)
  · added_version / added_when / added_date (genshin-db에 처음 수록된 버전·범위·날짜 = 작성일,
    data/first_seen.json, collector/collect_first_seen.py) — 구성표는 data/docs/metadata_schema.md

전처리 규칙 (전후 비교표는 data/docs/preprocess_report.md)
  1. 게임 서식 태그 제거 (<color=...>, <i> 등)
  2. 자리표시자 템플릿({0}) 대신 값이 채워진 1재련 설명 사용
  3. 빈 값·'없음' -> 본문에는 '정보 없음', 메타데이터에는 null (characters_ko.json과 같은 규칙)
  4. 검색에 쓰지 않는 필드 제외: 육성 재료(costs), 성우(cv, 실존 인물 이름), 긴 이야기(story),
     내부 코드(ELEMENT_GEO 같은 type 값, id), 서식 태그가 남은 원문(descriptionRaw)
  5. 공백·빈 줄 정리
  6. 본문이 완전히 같은 문서는 하나만 남김 (예: 같은 이름의 무기)

실행
  python3 -m core.documents --fetch                  # genshin-db 원본을 collector/cache에 받기 (처음 한 번)
  python3 -m core.documents                          # data/docs/documents_ko.jsonl + preprocess_report.md
  python3 -m core.documents --genshin-db 경로         # 원본 위치를 직접 지정
  (작성일 메타데이터: 먼저 collector 폴더에서 python3 collect_first_seen.py -> data/first_seen.json)
"""
import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_COMMIT = "8e5badd"                       # data/*.json과 같은 genshin-db 커밋 (7.2, 바꾸면 python3 -m core.kb_data도 다시)
DATA_VERSION = "7.2"
DEFAULT_GENSHIN_DB = ROOT / "collector" / "cache" / "genshin-db"
OUT_DIR = ROOT / "data" / "docs"
FIRST_SEEN = ROOT / "data" / "first_seen.json"
FOLDERS = ("characters", "talents", "constellations", "weapons", "artifacts", "domains", "enemies", "materials")
EXCLUDED_FIELDS = {
    "costs": "육성 재료 원본 표 (캐릭터별 합계만 growth 문서로, 모라 제외)",
    "cv": "성우 이름 (실존 인물 정보, 서비스에 불필요)",
    "story": "긴 이야기 글 (설정 문장이 검색을 방해)",
    "descriptionRaw": "서식 태그가 남은 원문 (정리된 description과 중복)",
    "effectTemplateRaw": "자리표시자 {0}가 남은 템플릿 (1재련 설명으로 대체)",
    "id / *Type": "내부 코드 (ELEMENT_GEO 등, 한글 값과 중복)",
}

TAG = re.compile(r"<[^>]+>")
SPACES = re.compile(r"[ \t]+")
NO_INFO = "정보 없음"
SLOT_NAMES = {"combat1": "일반 공격", "combat2": "원소 스킬", "combat3": "원소 폭발",
              "passive1": "고유 특성 1", "passive2": "고유 특성 2", "passive3": "고유 특성 3",
              "passive4": "고유 특성 4"}
CATEGORY = {"character": "캐릭터", "talent": "스킬", "constellation": "명의 자리", "weapon": "무기",
            "artifact": "성유물", "patch": "패치 변경", "domain": "비경", "enemy": "적", "material": "육성 재료",
            "growth": "캐릭터 육성 재료"}
SOURCE_FOLDER = {"character": "characters", "talent": "talents", "constellation": "constellations",
                 "weapon": "weapons", "artifact": "artifacts", "enemy": "enemies", "material": "materials",
                 "growth": "characters"}
GENERIC_REWARDS = {"모험 경력", "모라", "호감도 경험치"}
ENEMY_TYPE = {"BOSS": "우두머리", "ELITE": "정예", "COMMON": "일반"}
MATERIAL_TYPES = {"캐릭터와 무기 육성 소재", "무기 돌파 소재", "캐릭터 육성 소재", "캐릭터 특성 소재",
                  "캐릭터 돌파 소재", "재련 재료"}              # + '…지역 특산물'. 식자재·낚시·소모품 등은 제외
ROMAN = re.compile(r"\s+(I|II|III|IV|V)$")
PIECES = (("flower", "생명의 꽃"), ("plume", "죽음의 깃털"), ("sands", "시간의 모래"),
          ("goblet", "공간의 성배"), ("circlet", "이성의 왕관"))


# ── 정리 도구 ───────────────────────────────────────────────
class Stats:
    """전처리 전후 비교표에 쓸 숫자를 모은다."""

    def __init__(self):
        self.raw_files = Counter()
        self.raw_chars = Counter()
        self.tags_removed = Counter()
        self.excluded_chars = Counter()
        self.empty_values = Counter()
        self.duplicates = []

    def tag(self, kind, text):
        if isinstance(text, str):
            self.tags_removed[kind] += len(TAG.findall(text))


def clean(text):
    """서식 태그 제거, 공백·빈 줄 정리. 문자열이 아니면 빈 문자열."""
    if not isinstance(text, str):
        return ""
    text = TAG.sub("", text)
    lines = [SPACES.sub(" ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def value_or_none(value):
    """빈 값과 '없음'은 None (메타데이터용)."""
    if value is None:
        return None
    value = str(value).strip()
    return None if value in ("", "없음") else value


def show(value):
    """본문용: None이면 '정보 없음'."""
    return value if value else NO_INFO


def rarity_text(r):
    return f"{r}성" if isinstance(r, int) else value_or_none(r)


def _doc(kind, key, title, lines, meta):
    text = "\n".join(line for line in lines if line)
    return {"doc_id": f"{kind}:{key}", "kind": kind, "title": title, "text": text,
            "metadata": {"kind": kind, **meta, "source": f"genshin-db {DATA_COMMIT}"}}


# ── 종류별 문서 만들기 ─────────────────────────────────────────
def character_doc(key, d, stats):
    element, region = value_or_none(d.get("elementText")), value_or_none(d.get("region"))
    for f in ("elementText", "region", "affiliation", "title"):
        if not value_or_none(d.get(f)):
            stats.empty_values[f"character.{f}"] += 1
    meta = {"name": d["name"], "element": element, "weapon": value_or_none(d.get("weaponText")),
            "rarity": rarity_text(d.get("rarity")), "region": region}
    lines = [
        d["name"] + (f" ({value_or_none(d.get('title'))})" if value_or_none(d.get("title")) else ""),
        f"원소: {show(element)} / 무기: {show(meta['weapon'])} / 성급: {show(meta['rarity'])} / 지역: {show(region)}",
        f"소속: {show(value_or_none(d.get('affiliation')))} / 운명의 자리: {show(value_or_none(d.get('constellation')))}",
        f"돌파 스탯: {show(value_or_none(d.get('substatText')))} / 생일: {show(value_or_none(d.get('birthday')))}",
        clean(d.get("description")),
    ]
    return _doc("character", key, d["name"], lines, meta)


def talent_docs(key, d, owner, stats):
    docs = []
    for slot, label in SLOT_NAMES.items():
        part = d.get(slot)
        if not part:
            continue
        stats.tag("talent", part.get("descriptionRaw"))
        desc = clean(part.get("description") or part.get("descriptionRaw"))
        meta = {"name": owner, "slot": label, "skill_name": clean(part.get("name"))}
        docs.append(_doc("talent", f"{key}:{slot}", f"{owner} {label}: {meta['skill_name']}",
                         [f"{owner} {label}: {meta['skill_name']}", desc], meta))
    return docs


def constellation_doc(key, d, owner, stats):
    lines = [f"{owner} 명의 자리"]
    for n in range(1, 7):
        part = d.get(f"c{n}")
        if part:
            stats.tag("constellation", part.get("descriptionRaw"))
            lines.append(f"{n}돌파 {clean(part.get('name'))}: {clean(part.get('description') or part.get('descriptionRaw'))}")
    return _doc("constellation", key, f"{owner} 명의 자리", lines, {"name": owner})


def weapon_doc(key, d, stats):
    stats.tag("weapon", d.get("effectTemplateRaw"))
    r1 = clean((d.get("r1") or {}).get("description"))
    meta = {"name": d["name"], "weapon": value_or_none(d.get("weaponText")), "rarity": rarity_text(d.get("rarity")),
            "main_stat": value_or_none(d.get("mainStatText"))}
    main = f"{meta['main_stat']} {d.get('baseStatText') or ''}".strip() if meta["main_stat"] else NO_INFO
    lines = [
        f"{d['name']} ({show(meta['rarity'])} {show(meta['weapon'])})",
        f"기초 공격력: {round(d['baseAtkValue']) if d.get('baseAtkValue') else NO_INFO} / 주옵션: {main}",
        f"효과 「{clean(d.get('effectName'))}」(1재련): {r1}" if d.get("effectName") else "",
        clean(d.get("description")),
    ]
    return _doc("weapon", key, d["name"], lines, meta)


def artifact_doc(key, d, stats):
    rarities = d.get("rarityList") or []
    meta = {"name": d["name"], "rarity": "/".join(f"{r}성" for r in rarities) or None}
    lines = [f"{d['name']} (성유물 세트, {show(meta['rarity'])})"]
    for n in ("1", "2", "4"):
        effect = clean(d.get(f"effect{n}Pc"))
        if effect:
            lines.append(f"{n}세트 효과: {effect}")
    pieces = [f"{label} {clean(d[slot]['name'])}" for slot, label in PIECES if d.get(slot)]
    if pieces:
        lines.append("부위: " + " / ".join(pieces))
    return _doc("artifact", key, d["name"], lines, meta)


def _names(items, skip=GENERIC_REWARDS):
    """보상·등장 적 목록 -> 이름만, 순서 유지, 중복 제거."""
    out = []
    for it in items or []:
        name = clean(it.get("name"))
        if name and name not in skip and name not in out:
            out.append(name)
    return out


def domain_docs(raw_domains):
    """비경: I~IV 단계 파일을 이름(단계 숫자 뺀 것)으로 묶어 1문서. doc_id = 가장 낮은 단계 파일 이름에서 단계 글자를 뺀 것."""
    groups = {}
    for key, d in sorted(raw_domains.items(), key=lambda kv: kv[1].get("recommendedLevel") or 0):
        m = ROMAN.search(d["name"])
        base = ROMAN.sub("", d["name"]).strip()
        g = groups.setdefault(base, {"key": key[: -len(m.group(1))] if m and key.endswith(m.group(1).lower()) else key,
                                     "files": [], "tiers": []})
        g["files"].append(key)
        g["tiers"].append(d)
    docs = []
    for base, g in groups.items():
        first = g["tiers"][0]
        elements, rewards, disorder, monsters, days = [], [], [], [], []
        for d in g["tiers"]:
            elements += [e for e in d.get("recommendedElements") or [] if e not in elements]
            rewards += [r for r in _names(d.get("rewardPreview")) if r not in rewards]
            disorder += [c for c in (clean(x) for x in d.get("disorder") or []) if c and c not in disorder]
            monsters += [n for n in _names(d.get("monsterList"), skip=()) if n not in monsters]
            days += [x for x in d.get("daysOfWeek") or [] if x not in days]
        meta = {"name": base, "domain_type": value_or_none(first.get("domainText")),
                "region": value_or_none(first.get("regionName")), "days": days or None,
                "levels": [d.get("recommendedLevel") for d in g["tiers"]], "files": g["files"]}
        lines = [
            f"{base} ({show(meta['domain_type'])} 비경, {len(g['tiers'])}단계)",
            f"지역: {show(meta['region'])} / 입구: {show(value_or_none(first.get('entranceName')))}"
            + (f" / 열리는 요일: {', '.join(days)}" if days else ""),
            f"추천 원소: {', '.join(elements)}" if elements else "",
            f"보상: {', '.join(rewards)}" if rewards else "",
            "지맥 이상: " + " / ".join(disorder) if disorder else "",
            f"등장 적: {', '.join(monsters)}" if monsters else "",
            clean(first.get("description")),
        ]
        docs.append(_doc("domain", g["key"], base, lines, meta))
    return docs


def enemy_doc(key, d):
    kind = ENEMY_TYPE.get(d.get("enemyType"), value_or_none(d.get("enemyType")))
    others = [n for n in (clean(x) for x in d.get("specialNames") or []) if n and n != d["name"]]
    drops = _names(d.get("rewardPreview"))
    meta = {"name": d["name"], "enemy_type": kind, "family": value_or_none(d.get("categoryText"))}
    lines = [
        f"{d['name']} ({show(kind)}, {show(meta['family'])})",
        f"다른 이름: {', '.join(others)}" if others else "",
        f"드랍: {', '.join(drops)}" if drops else "",
        clean(d.get("description")),
    ]
    return _doc("enemy", key, d["name"], lines, meta)


def is_growth_material(d):
    t = d.get("typeText") or ""
    return t in MATERIAL_TYPES or t.endswith("지역 특산물")


def material_doc(key, d):
    rarity = rarity_text(d.get("rarity"))
    sources = [clean(s) for s in d.get("sources") or [] if s and "{" not in s]
    meta = {"name": d["name"], "material_type": value_or_none(d.get("typeText")), "rarity": rarity,
            "domain": value_or_none(d.get("dropDomainName")), "days": d.get("daysOfWeek") or None}
    head = " ".join(x for x in (rarity, meta["material_type"]) if x)
    desc = clean(d.get("description")).split("\n")[0]           # 첫 줄(용도)만. 뒤는 설정 글
    lines = [
        f"{d['name']} ({head})" if head else d["name"],
        f"획득 비경: {meta['domain']}" + (f" ({', '.join(meta['days'])})" if meta["days"] else "") if meta["domain"] else "",
        f"획득처: {', '.join(sources)}" if sources else "",
        desc,
    ]
    return _doc("material", key, d["name"], lines, meta)


def _sum_costs(stages):
    total = {}
    for items in stages:
        for it in items or []:
            name = clean(it.get("name"))
            if name and name != "모라":
                total[name] = total.get(name, 0) + int(it.get("count") or 0)
    return total


def growth_doc(key, char, talent):
    """캐릭터 육성 재료 합계: 돌파 1~6단계 + 특성 1개 Lv.2~10 (모라 제외, 원본 costs 표에서 계산)."""
    ascend = _sum_costs((char.get("costs") or {}).values())
    skill = _sum_costs(((talent or {}).get("costs") or {}).values())
    if not ascend and not skill:
        return None
    fmt = lambda t: ", ".join(f"{n} {c}개" if c else n for n, c in t.items())   # noqa: E731
    meta = {"name": char["name"], "ascension_materials": list(ascend), "talent_materials": list(skill)}
    lines = [
        f"{char['name']} 육성 재료",
        f"돌파 재료 (1~6단계 합계): {fmt(ascend)}" if ascend else "",
        f"특성 재료 (특성 1개 Lv.2~10 합계): {fmt(skill)}" if skill else "",
    ]
    return _doc("growth", key, f"{char['name']} 육성 재료", lines, meta)


def add_common_metadata(docs, first_seen_path=FIRST_SEEN):
    """모든 문서에 제목·카테고리·데이터 버전·작성일(처음 수록된 버전과 날짜)을 붙인다. 본문은 바꾸지 않는다."""
    path = Path(first_seen_path) if first_seen_path else None
    seen = json.loads(path.read_text(encoding="utf-8"))["items"] if path and path.exists() else {}
    for doc in docs:
        meta, kind = doc["metadata"], doc["kind"]
        meta.update({"title": doc["title"], "category": CATEGORY.get(kind, kind), "data_version": DATA_VERSION})
        if kind == "patch":
            item = {"version": meta.get("version"), "text": meta.get("version"),
                    "date": meta.pop("data_date", None)}
        elif kind == "domain":
            found = [seen[f"domains/{f}"] for f in meta.get("files", []) if f"domains/{f}" in seen]
            item = min(found, key=lambda x: x["date"]) if found else None
        else:
            owner = doc["doc_id"].split(":")[1]
            item = seen.get(f"{SOURCE_FOLDER.get(kind, kind)}/{owner}")
        meta["added_version"] = (item or {}).get("version")
        meta["added_when"] = (item or {}).get("text")
        meta["added_date"] = (item or {}).get("date")
    return docs


def patch_docs(records):
    """패치 변경 기록 -> 문서. 본문 형식은 collector와 같다."""
    sys.path.insert(0, str(ROOT))
    from collector.patchnotes.documents import make_document_text   # noqa: E402
    docs = []
    for r in records:
        meta = {"name": r["entity_name"], "version": r["version"], "folder": r["folder"],
                "change_type": r["change_type"], "data_date": r.get("data_date")}
        docs.append({"doc_id": f"patch:{r['version']}:{r['folder']}:{r['entity_id']}", "kind": "patch",
                     "title": f"{r['version']} {r['entity_name']}", "text": make_document_text(r),
                     "metadata": {"kind": "patch", **meta, "source": f"genshin-db {r.get('data_commit', '')}".strip()}})
    return docs


# ── 전체 만들기 ──────────────────────────────────────────────
def _load_folder(base, folder, stats):
    items = {}
    for path in sorted((base / folder).glob("*.json")):
        text = path.read_text(encoding="utf-8")
        stats.raw_files[folder] += 1
        stats.raw_chars[folder] += len(text)
        data = json.loads(text)
        for field in ("costs", "cv", "story", "descriptionRaw", "effectTemplateRaw"):
            if field in data:
                stats.excluded_chars[field] += len(json.dumps(data[field], ensure_ascii=False))
        for slot in ("flower", "plume", "sands", "goblet", "circlet"):
            if isinstance(data.get(slot), dict) and "story" in data[slot]:
                stats.excluded_chars["story"] += len(data[slot]["story"])
        items[path.stem] = data
    return items


def build_documents(genshin_db, patches_path=ROOT / "data" / "patch_changes.json", first_seen_path=FIRST_SEEN):
    """genshin-db 저장소 경로 -> (문서 목록, Stats)."""
    base = Path(genshin_db) / "src" / "data" / "Korean"
    if not base.is_dir():
        raise FileNotFoundError(f"{base} 가 없습니다. 먼저 'python3 -m core.documents --fetch'로 원본을 받으세요.")
    stats = Stats()
    raw = {f: _load_folder(base, f, stats) for f in FOLDERS}
    owner = {k: d["name"] for k, d in raw["characters"].items()}

    docs = []
    for key, d in raw["characters"].items():
        stats.tag("character", d.get("description"))
        docs.append(character_doc(key, d, stats))
    for key, d in raw["talents"].items():
        docs += talent_docs(key, d, owner.get(key, d.get("name", key)), stats)
    for key, d in raw["constellations"].items():
        docs.append(constellation_doc(key, d, owner.get(key, d.get("name", key)), stats))
    for key, d in raw["weapons"].items():
        docs.append(weapon_doc(key, d, stats))
    for key, d in raw["artifacts"].items():
        docs.append(artifact_doc(key, d, stats))
    docs += domain_docs(raw["domains"])
    for key, d in raw["enemies"].items():
        docs.append(enemy_doc(key, d))
    for key, d in raw["materials"].items():
        if is_growth_material(d):
            docs.append(material_doc(key, d))
    for key, d in raw["characters"].items():
        doc = growth_doc(key, d, raw["talents"].get(key))
        if doc:
            docs.append(doc)
    if Path(patches_path).exists():
        records = json.loads(Path(patches_path).read_text(encoding="utf-8"))
        stats.raw_files["patch_changes"] += len(records)
        docs += patch_docs(records)

    unique, seen = [], {}
    for doc in docs:                                  # 규칙 6: 같은 종류·같은 본문은 하나만
        h = hashlib.sha1((doc["kind"] + "\n" + doc["text"]).encode("utf-8")).hexdigest()
        if h in seen:
            stats.duplicates.append((doc["doc_id"], seen[h]))
            continue
        seen[h] = doc["doc_id"]
        unique.append(doc)
    return add_common_metadata(unique, first_seen_path), stats, raw


# ── 전처리 전후 비교표 ─────────────────────────────────────────
def _pick_examples(raw, docs):
    """비교표 예시: 서식 태그가 있는 스킬 1개, 자리표시자가 있는 무기 1개, 빈 값이 있는 캐릭터 1개."""
    by_id = {d["doc_id"]: d["text"] for d in docs}
    examples = []
    for key, d in raw["talents"].items():
        slot = next((s for s in SLOT_NAMES if TAG.search((d.get(s) or {}).get("descriptionRaw") or "")), None)
        if slot and f"talent:{key}:{slot}" in by_id:
            examples.append(("스킬 (서식 태그)", d[slot]["descriptionRaw"][:400], by_id[f"talent:{key}:{slot}"][:400]))
            break
    for key, d in raw["weapons"].items():
        if "{0}" in (d.get("effectTemplateRaw") or "") and f"weapon:{key}" in by_id:
            examples.append(("무기 효과 (자리표시자)", d["effectTemplateRaw"], by_id[f"weapon:{key}"]))
            break
    for key, d in raw["characters"].items():
        if not value_or_none(d.get("elementText")) or not value_or_none(d.get("region")):
            before = {k: d.get(k) for k in ("name", "title", "elementText", "region", "elementType")}
            if "cv" in d:
                before["cv"] = "(성우 이름 4개 언어, 생략)"
            examples.append(("캐릭터 (빈 값·내부 코드·성우)", json.dumps(before, ensure_ascii=False),
                             by_id[f"character:{key}"]))
            break
    return examples


def make_report(docs, stats, raw):
    kinds = Counter(d["kind"] for d in docs)
    lengths = {}
    for d in docs:
        lengths.setdefault(d["kind"], []).append(len(d["text"]))
    lines = ["# 문서 전처리 전후 비교표", "",
             f"genshin-db 한국어 데이터 커밋 `{DATA_COMMIT}` ({DATA_VERSION}) + 패치 변경 기록 → `data/docs/documents_ko.jsonl`",
             "만드는 코드: `core/documents.py` (`python3 -m core.documents`)", "",
             "## 1. 전체 요약", "",
             "| 종류 | 원본 | 문서 | 문서 평균 길이(자) | 최대 길이(자) |", "| --- | --- | --- | --- | --- |"]
    origin = {"character": ("characters", "파일"), "talent": ("talents", "파일(스킬 6~7개씩)"),
              "constellation": ("constellations", "파일"), "weapon": ("weapons", "파일"),
              "artifact": ("artifacts", "파일"), "patch": ("patch_changes", "기록"),
              "domain": ("domains", "파일(I~IV 단계를 1문서로)"), "enemy": ("enemies", "파일"),
              "material": ("materials", "파일(육성 재료만)"), "growth": ("characters", "캐릭터의 costs 표")}
    for kind in ("character", "talent", "constellation", "weapon", "artifact", "patch",
                 "domain", "enemy", "material", "growth"):
        folder, unit = origin[kind]
        ls = lengths.get(kind, [0])
        lines.append(f"| {kind} | {stats.raw_files[folder]} {unit} | {kinds[kind]} | {sum(ls) // len(ls)} | {max(ls)} |")
    raw_total = sum(stats.raw_chars.values())
    doc_total = sum(len(d["text"]) for d in docs)
    lines += [f"| **합계** | 원본 JSON {raw_total:,}자 | **{len(docs)}** | 본문 합계 {doc_total:,}자 | |", "",
              "## 2. 정제 항목", "",
              "| 규칙 | 전 | 후 |", "| --- | --- | --- |",
              f"| 서식 태그 제거 | 태그 {sum(stats.tags_removed.values()):,}개 (스킬 {stats.tags_removed['talent']:,}, "
              f"명의 자리 {stats.tags_removed['constellation']:,}, 무기 템플릿 {stats.tags_removed['weapon']:,}) | 0개 |",
              f"| 빈 값·'없음' 통일 | 지역 빈칸 {stats.empty_values['character.region']}명, 원소 '없음' "
              f"{stats.empty_values['character.elementText']}명, 칭호 빈칸 {stats.empty_values['character.title']}명, "
              f"소속 빈칸 {stats.empty_values['character.affiliation']}명 | 본문 '정보 없음', 메타데이터 null |",
              f"| 같은 본문 문서 제거 | {len(docs) + len(stats.duplicates)}개 | {len(docs)}개 "
              f"(제거 {len(stats.duplicates)}개: {', '.join(a for a, _ in stats.duplicates[:5]) or '-'}) |", "",
              "## 3. 제외한 필드", "",
              "| 필드 | 이유 | 원본에서 차지한 분량(자) |", "| --- | --- | --- |"]
    for field, reason in EXCLUDED_FIELDS.items():
        amount = stats.excluded_chars.get(field.split(" ")[0])
        lines.append(f"| `{field}` | {reason} | {f'{amount:,}' if amount else '-'} |")

    lines += ["", "## 4. 예시 (전 → 후)", ""]
    for title, before, after in _pick_examples(raw, docs):
        lines += [f"### {title}", "", "전:", "```", before, "```", "후:", "```", after, "```", ""]
    lines += ["## 5. 개인정보", "",
              "게임 데이터라 이용자 개인정보는 없다. 실존 인물 정보인 성우 이름(`cv`)은 서비스에 필요 없어 제외했다.", ""]
    return "\n".join(lines)


COMMON_KEYS = ("kind", "title", "category", "data_version", "added_version", "added_when", "added_date", "source")
COMMON_DESC = {
    "kind": "문서 종류 (영문 키, doc_id 앞부분)", "title": "문서 제목", "category": "카테고리 (한글)",
    "data_version": "데이터 기준 게임 버전", "added_version": "genshin-db에 처음 수록된 버전 (작성일 기준 버전)",
    "added_when": "수록 시점을 사람이 읽는 글로 ('7.2', '6.6 이후 ~ 7.0', '2.5 또는 그 이전')",
    "added_date": "작성일: 처음 수록된 버전 커밋의 날짜 (패치 문서는 변경 기록 커밋 날짜)",
    "source": "원본 (genshin-db 커밋)",
}


def make_metadata_schema(docs):
    """메타데이터 구성표 (심화 1-1 결과물): 공통 칸 + 종류별 칸, 문서 수, 예시."""
    lines = ["# 문서 메타데이터 구성표", "",
             f"`data/docs/documents_ko.jsonl` 문서 {len(docs):,}개의 메타데이터. 만드는 코드: `core/documents.py`", "",
             "## 1. 공통 메타데이터 (모든 문서)", "", "| 칸 | 뜻 | 예시 |", "| --- | --- | --- |"]
    sample = next((d for d in docs if d["kind"] == "character"), docs[0])["metadata"]
    for k in COMMON_KEYS:
        lines.append(f"| `{k}` | {COMMON_DESC[k]} | {sample.get(k)} |")
    lines += ["", "## 2. 종류별 메타데이터", "", "| 종류 (category) | 문서 수 | 작성일 있음 | 종류별 칸 | 예시 문서 |",
              "| --- | --- | --- | --- | --- |"]
    by_kind = {}
    for d in docs:
        by_kind.setdefault(d["kind"], []).append(d)
    for kind, ds in by_kind.items():
        extra = [k for k in ds[0]["metadata"] if k not in COMMON_KEYS]
        dated = sum(1 for d in ds if d["metadata"].get("added_date"))
        lines.append(f"| {kind} ({CATEGORY.get(kind, kind)}) | {len(ds):,} | {dated:,} | "
                     f"{', '.join(f'`{k}`' for k in extra)} | {ds[0]['title']} |")
    lines += ["", "## 3. 작성일을 정한 방법", "",
              "genshin-db 원본에는 버전·날짜 칸이 없다. `collector/collect_first_seen.py`가 버전 커밋(1.5 ~ 7.2)마다 "
              "파일 목록을 비교해 처음 수록된 버전과 그 커밋 날짜를 `data/first_seen.json`에 남기고, 문서를 만들 때 붙인다.", "",
              "- 버전 커밋이 빠진 구간(1.5 다음이 2.5)에 들어온 항목은 범위로 남긴다 (`added_when` = '1.5 이후 ~ 2.5').",
              "- 게임 출시 버전이 아니라 genshin-db 수록 버전이라, 늦게 수록된 항목은 출시보다 늦게 잡힌다.",
              "- 패치 문서는 변경 기록 자체의 버전·날짜를 쓴다.", ""]
    return "\n".join(lines)


def write_outputs(docs, report, out_dir=OUT_DIR):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    with open(out_dir / "documents_ko.jsonl", "w", encoding="utf-8") as f:
        for doc in docs:
            f.write(json.dumps(doc, ensure_ascii=False) + "\n")
    (out_dir / "preprocess_report.md").write_text(report, encoding="utf-8")
    (out_dir / "metadata_schema.md").write_text(make_metadata_schema(docs), encoding="utf-8")
    return out_dir


def fetch_genshin_db(dest=DEFAULT_GENSHIN_DB, commit=DATA_COMMIT):
    """genshin-db에서 필요한 폴더만 받는다 (sparse checkout, 수 MB)."""
    dest = Path(dest)
    if not (dest / ".git").exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "-q", "--filter=blob:none", "--no-checkout",
                        "https://github.com/theBowja/genshin-db.git", str(dest)], check=True)
    patterns = [f"src/data/Korean/{f}/*" for f in FOLDERS]
    subprocess.run(["git", "-C", str(dest), "sparse-checkout", "set", "--no-cone", *patterns], check=True)
    subprocess.run(["git", "-C", str(dest), "checkout", "-q", commit], check=True)
    return dest


def main(argv=None):
    parser = argparse.ArgumentParser(description="genshin-db 원본 -> RAG 문서 + 전처리 전후 비교표")
    parser.add_argument("--genshin-db", default=str(DEFAULT_GENSHIN_DB), help="genshin-db 저장소 경로")
    parser.add_argument("--out", default=str(OUT_DIR), help="결과 폴더 (기본 data/docs)")
    parser.add_argument("--fetch", action="store_true", help="원본을 받은 뒤 만들기")
    args = parser.parse_args(argv)
    if args.fetch:
        fetch_genshin_db(args.genshin_db)
    docs, stats, raw = build_documents(args.genshin_db)
    out = write_outputs(docs, make_report(docs, stats, raw), args.out)
    kinds = Counter(d["kind"] for d in docs)
    print(f"문서 {len(docs)}개 -> {out}/documents_ko.jsonl  ({', '.join(f'{k} {v}' for k, v in kinds.items())})")
    print(f"전처리 전후 비교표 -> {out}/preprocess_report.md, 메타데이터 구성표 -> {out}/metadata_schema.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
