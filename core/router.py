"""조건부 워크플로: 질문을 보고 처리 경로를 고른다 (FR-W1).

경로 8개 (판별 순서대로)
  patch   : 버전 또는 '패치·바뀐·변경·신규' 같은 말이 있음      -> 패치 변경 기록 검색 (규칙으로 못 찾으면 doc 검색)
  info    : 캐릭터 이름 + '돌파 재료·육성 재료' 같은 말           -> 그 캐릭터의 육성 재료 문서 (심화 1-1)
  doc     : 캐릭터 이름 + '원소 폭발·고유 특성·명의 자리' 같은 말 -> 그 캐릭터의 스킬·명의 자리 문서 검색 (심화 2단계)
  build   : '추천·빌드·성유물·세팅' 같은 말 + 캐릭터 이름        -> 빌드 카드 검색
  lookup  : 캐릭터 이름이 있음                                  -> 그 캐릭터 문서 1개
  info    : 성유물 이름 + '어디서·파밍·비경' 같은 말             -> 그 성유물이 보상인 비경 (심화 1-1)
  item    : 무기·성유물 이름이 있음                             -> 그 문서 1개
  info    : 비경·적·육성 재료 이름이 있음                        -> 그 문서 1개 (재료 + '어디서·드랍'이면 나오는 비경·드랍하는 적도,
            재료 + '캐릭터·누구'면 그 재료를 쓰는 캐릭터)
  doc     : 이름 없이 설명으로 묻는 스킬·명의 자리·비경·재료·적 질문 -> 문서 검색 (core/doc_search.py)
            ('화염 슬라임을 던지는 츄츄족'처럼 이름이 설명 속에 들어간 질문, '4성 소재'처럼 조건 낱말이 있어도)
  filter  : '불 원소', '5성', '몬드 출신' 같은 조건이 있음        -> 조건으로 여러 캐릭터 검색
  item    : 이름은 없지만 '무기·성유물·창·활' 같은 말이 있음     -> 벡터 검색 (core/vector.py)
  unknown : 위 어디에도 해당하지 않음                            -> 근거 없음 (지어내지 않기)
  ('캐릭터'라는 말이 있으면 조건 질문으로 본다: "활을 쓰는 4성 캐릭터" = filter)

규칙 기반이라 빠르고 결과를 설명할 수 있다. 나중에 LLM 분류기로 바꿔도
route() 의 반환 형식(RouteResult)만 지키면 나머지 코드는 그대로 쓴다.
"""
import re
from dataclasses import dataclass, field

from core.aliases import CONDITION_ALIASES, character_aliases, item_aliases

ROUTES = ("patch", "info", "doc", "build", "lookup", "item", "filter", "unknown")

PATCH_WORDS = ("패치", "바뀐", "바뀌", "변경", "신규", "새로 나온", "새로 추가", "추가된", "상향", "하향", "너프", "버프")
BUILD_WORDS = ("추천", "빌드", "성유물", "세팅", "육성", "주옵", "부옵", "주스탯", "부스탯")
# '뭐가 좋아'처럼 추천을 묻는 말 (12/16 승우님 화면 테스트: '카즈하 뭐 좋아'가 조회로 가서 '답이 없어요').
# '좋아하는'(데이터 밖)은 OUT_OF_DATA_RE가 먼저 거른다
BUILD_HINT_RE = re.compile(r"뭐(?:가|를)? ?좋|어떤 ?(?:게|거|걸|것이|무기|성유물)? ?좋|좋은 ?(?:거|게|걸|무기|성유물|조합)|쓰면 좋")

# lookup 질문에서 무엇을 물었는지
FIELD_WORDS = {
    "element": ("원소", "속성"),
    "weapon": ("무기",),
    "rarity": ("몇 성", "몇성", "성급", "등급", "레어", "5성이야", "4성이야", "5성임", "4성임", "5성인지", "4성인지"),
    "region": ("지역", "출신", "나라", "어디"),
}

# 이름 앞은 문장 시작/공백/따옴표, 뒤는 조사·공백·문장부호일 때만 이름으로 본다.
# (한 글자 이름 '소', '진'이 '원소', '진짜' 같은 단어 안에서 잡히지 않게)
NAME_END = r"(?=$|[\s?!.,\"'”’)]|의|은|는|이|가|을|를|도|랑|와|과|한테|에게|에서|추천|빌드|[1-6] ?돌)"
# 두 글자 이상 정식 이름은 띄어쓰기 없는 질문('에일로이몇성임')도 받는다: 이름 뒤에 한글이 바로 붙어도 된다.
# 별명('사라', '미코')과 한 글자 이름('소', '진')은 '사라진'처럼 다른 단어 안에서 잡히기 쉬워 NAME_END를 그대로 쓴다
NAME_END_LOOSE = r"(?=$|[^A-Za-z0-9]|[1-6] ?돌)"
WORD_END = r"(?=$|[\s?!.,\"'”’)]|의|은|는|이|가|을|를|도|만|에서|출신|지역|캐릭터|쓰는|사용)"
VERSION_RE = re.compile(r"(?<![\d.])(\d+\.\d+)(?![\d.])")

# patch 질문에서 무엇의 변경을 물었는지 (patch_changes.json의 folder). 앞에서부터 먼저 맞는 것
PATCH_FOLDER_WORDS = (
    ("constellations", ("별자리", "명의 자리", "운명의 자리", "명좌")),
    ("talents", ("스킬", "특성", "재능", "일반 공격", "원소 폭발")),
    ("weapons", ("무기",)),
    ("characters", ("캐릭터", "신캐")),
)
ADDED_WORDS = ("신규", "새로", "추가", "신캐", "출시")

# item 질문 낱말: 이름이 없어도 무기·성유물을 묻는 말. 한 글자 낱말(창, 검, 활)은 앞뒤가 한글이 아닐 때만
# ('창고', '검색', '활동' 같은 단어 안에서 잡히지 않게)
ITEM_WORDS_RE = re.compile(r"무기|성유물|재련|[24]세트|세트 효과|장병기|한손검|양손검|대검|법구|"
                           r"(?<![가-힣])(?:창|검|활)(?=$|[\s?!.,]|은|는|이|가|을|를|도|으로|로|중|좀|추천|뭐)")
# '카덴로우는 어떤 무기를 써?'는 아이템이 아니라 캐릭터(모르는 이름)의 무기를 묻는 질문 -> item으로 보내지 않는다
CHARACTER_WEAPON_RE = re.compile(r"무기\s?(를|는|가)?\s?(뭐\s?)?(써|쓰|사용)")
# 데이터에 없는 캐릭터 정보 (원소·무기·성급·지역 말고). 이름이 있어도 기본 정보로 답하지 않고 unknown (rag_v5)
# 예: '카즈하 좋아하는 음식 뭐야?' -> 예전에는 기본 정보(바람, 한손검...)를 답했다 (시연 시나리오 7번)
OUT_OF_DATA_RE = re.compile(r"좋아하는|싫어하는|좋아해|싫어해|생일|성우|취미|나이|몇 ?살|음식|키가|키는|신장|가족|"
                            r"성격|대사|스토리|명함|의상|코스튬")
# 캐릭터 육성 재료를 묻는 말 (심화 1-1: growth 문서가 생겨서 '재료'는 더 이상 데이터 밖이 아니다). build보다 먼저 본다
# 캐릭터 + 특성 책 + 비경: '푸리나 특성 책 나오는 비경 어디야?' -> 그 캐릭터 특성 책이 나오는 비경 (12/14 준규님 DEV domain-05)
BOOK_RE = re.compile(r"특성 ?(책|재료|소재)|(?<![가-힣])책")
BOOK_FARM_RE = re.compile(r"비경|어디서|어디에서|파밍")
GROWTH_RE = re.compile(r"재료|레벨업 ?(재료|소재)|육성 ?소재|돌파 ?소재|특성 ?소재")
# 어디서 얻는지 묻는 말: '청록색 그림자 어디서 파밍해?' -> 그 성유물이 나오는 비경, '바다 불로초 어디서 구해?' -> 드랍하는 적
FARM_RE = re.compile(r"어디서|어디에서|파밍|비경|얻|구해|구하|드랍|드롭|나와|나오는|떨어|주는 ?(적|몹|보스)|누가")

# ── 문서 검색(doc) 경로 (심화 2단계) ─────────────────────────────
# 12/14 준규님 DEV 비교: '나히다 원소 폭발 알려줘'가 lookup으로 가서 원소 '풀'로 답했다 (스킬·명의 자리 28문항 정답 0).
# 스킬·명의 자리를 묻는 말. '특성 재료·특성 책'은 육성 재료라 뺀다 (GROWTH_RE가 먼저)
CONSTELLATION_RE = re.compile(r"명의 ?자리|운명의 ?자리|별자리|명좌|(?<![\d.])[1-6] ?돌(?!파 ?(재료|소재))")
TALENT_RE = re.compile(r"스킬|원소 ?폭발|일반 ?공격|평타|강공격|낙하 ?공격|고유 ?특성|특성(?! ?(재료|소재|책))")
# 스킬 부분 -> talent 문서의 metadata.slot
TALENT_SLOTS = (
    ("원소 폭발", re.compile(r"원소 ?폭발|궁극기")),
    ("원소 스킬", re.compile(r"원소 ?(전투 ?)?스킬")),
    ("일반 공격", re.compile(r"일반 ?공격|평타")),
)
PASSIVE_RE = re.compile(r"(?:고유 ?)?특성 ?([1-4])(?![\d.%])")
# 이름 없이 설명으로 물을 때 어떤 문서를 찾는지. 위에서부터 먼저 맞는 것
# (비경이 성유물·재료보다 먼저: '핏빛 증표 세트 나오는 비경은?'은 비경을 묻는다)
DOC_KIND_RES = (
    ("constellation", CONSTELLATION_RE),
    ("domain", re.compile(r"비경")),
    ("artifact", re.compile(r"성유물|[24]? ?세트")),
    ("material", re.compile(r"소재|재료|특산물|특산품")),
    ("talent", TALENT_RE),
    ("enemy", re.compile(r"보스|츄츄|슬라임|우인단|마물|병사|술사|요원|처리인|몬스터|몹|메이지|골렘|드레이크|"
                         r"(?<![가-힣])적(?=$|[\s?]|은|는|이|을|들)")),
)
# 이름 뒤에 이 말이 오면 그 이름은 설명 속 낱말: '화염 슬라임을 던지는 츄츄족' (화염 슬라임이 아니라 츄츄족을 묻는다)
DESC_AFTER_NAME_RE = re.compile(r"^[」\"']?\s?(을|를|이라는|라는)\s")
# 캐릭터를 묻는 말: '활 쓰는 4성 누구 있어?'는 무기가 아니라 캐릭터 조건 질문 (rag_v5)
CHARACTER_CUE_RE = re.compile(r"캐릭|누구|쓰는|사용하는|들고 있는")
# 아이템을 좁혀 주는 말: 무기 종류 또는 옵션. 이게 있으면 '추천'이 들어가도 아이템 질문으로 본다 (rag_v5)
ITEM_DETAIL_RE = re.compile(r"장병기|한손검|양손검|대검|법구|카탈리스트|(?<![가-힣])(?:창|검|활)(?![가-힣])|(?<![가-힣])활(?=을|이|은)|"
                            r"치명|공격력|방어력|체력|HP|원소 ?마스터리|마스터리|원소 ?충전|충전 ?효율|원충|치유|"
                            r"물리 ?피해|피해 ?보너스|보호막|공퍼|체퍼|방퍼|물피|원피|치보|기초공|기본공")
# 낱말만으로는 못 잡던 변경 질문: '나히다 예전이랑 달라진 거 있어?', '이전에는 어땠어?' (중간발표 피드백)
# '수정'은 재료 이름(자수정)에도 있어서 '수정된·수정 사항'처럼 변경을 뜻할 때만
CHANGE_PHRASE_RE = re.compile(r"달라진|달라졌|바꼈|바꼇|수정(?:된|됐|되었| ?사항| ?내역)|(?:이전|예전)(?:이랑|하고|과|보다)|"
                              r"(?:이전|예전)에.{0,12}어땠")
# 묻는 낱말: 질문 끝에서 '… 특성 뭐야?', '… 비경은?'처럼 물음 바로 앞에 오는 말. 앞쪽 낱말('활이랑 법구 돌파할 때')보다 우선한다
ASKED_TAIL_RE = re.compile(r"^(?:은|는|이|가|을|를|도)?\s*(?:좀\s*)?(?:뭐|뭔|무엇|누구|어디|어떤 ?거|알려|있어|있나|모야|머)?[가-힣]{0,3}\s*[?？.!~]*$")
# 캐릭터와 이름이 같은 보스(타르탈리아): 잡거나 드랍을 물으면 보스
BOSS_RE = re.compile(r"보스|잡으|잡고|처치|드랍|드롭")
# 이름 없는 추천 질문('성유물 추천해줘')은 누구에게 맞는지 몰라 답할 근거가 없다 -> unknown (빌드 카드는 캐릭터별)
RECOMMEND_WORDS = tuple(w for w in BUILD_WORDS if w != "성유물")


@dataclass
class RouteResult:
    route: str
    character: str = None                       # 질문에 나온 캐릭터 이름
    conditions: dict = field(default_factory=dict)   # filter 조건 {항목: 값}
    version: str = None                         # patch 질문의 버전
    asked_field: str = None                     # lookup에서 물은 항목 (없으면 전체)
    patch_folder: str = None                    # patch 질문에서 물은 종류 (characters/weapons/talents/constellations)
    patch_added: bool = False                   # patch 질문이 '신규·추가'를 물었는지
    item: str = None                            # item 질문에 나온 무기·성유물 이름 (없으면 벡터 검색)
    item_kind: str = None                       # 'weapon' / 'artifact'
    info_kind: str = None                       # info: 'growth' / 'growth_domain' / 'domain' / 'enemy' / 'material' / 'domain_reward' / 'material_users'
    info_name: str = None                       # info: 찾을 이름 (캐릭터·비경·적·재료, domain_reward는 성유물)
    farm: bool = False                          # info: '어디서·드랍' 같은 말이 있었는지 (재료 -> 드랍하는 적도)
    doc_kinds: tuple = ()                       # doc: 찾을 문서 종류 (talent, constellation, ...)
    slot: str = None                            # doc: 스킬 부분 ('원소 폭발', '고유 특성 2')
    insufficient: str = None                    # doc: 근거 부족으로 답하지 않은 이유 ('점수' / '수치', 심화 2-3. retrieve가 채움)
    confidence: float = 1.0                     # info: 이름이 질문을 얼마나 설명하는지 (core/route_decide.py가 채움)
    docs: list = None                           # doc: 경로를 확정하면서 이미 찾은 문서 (있으면 다시 검색하지 않는다)
    question: str = ""                          # 질문 원문 (item 벡터 검색에 쓴다)


class Router:
    def __init__(self, kb):
        """캐릭터·아이템 이름(별명 포함)과 조건 값을 찾는 정규식을 미리 만들어 둔다. 긴 이름부터 찾는다."""
        self.kb = kb
        # 긴 이름부터 (예: '카에데하라 카즈하'가 별명 '카즈하'보다 먼저). (찾을 낱말, 정식 이름, 정식 이름인지)
        words = [(n, n, True) for n in kb.char_by_name]
        words += [(a, full, False) for a, full in character_aliases(kb.char_by_name).items()]
        words.sort(key=lambda x: len(x[0]), reverse=True)
        start = r"(?:^|[\s\"'“‘(])"
        self.name_patterns = [(full, re.compile(start + re.escape(w) + (NAME_END_LOOSE if exact and len(w) >= 2
                                                                        else NAME_END)))
                              for w, full, exact in words]
        # (찾을 낱말, 정식 이름, 종류). 별명('회광')은 core/aliases.py ITEM_ALIASES
        items = [(n, n, "weapon") for n in kb.weapon_by_name] + [(n, n, "artifact") for n in kb.artifact_by_name]
        char_words = {w for w, _, _ in words}
        items += [(a, full, k) for a, (full, k) in item_aliases(kb.weapon_by_name, kb.artifact_by_name,
                                                                 exclude=char_words).items()]
        items.sort(key=lambda x: len(x[0]), reverse=True)              # 긴 이름부터 ('페보니우스 검' > '검')
        self.item_patterns = [(full, k, re.compile(r"(?:^|[\s\"'“‘(「])" + re.escape(w) + NAME_END))
                              for w, full, k in items]
        self.condition_patterns = []
        # (찾을 낱말, 정식 이름, 종류) 비경·적·육성 재료 이름 (심화 1-1). 비경은 ':' 뒤 짧은 이름도
        # ('연무 비경: 모래 제단' -> '모래 제단'). 짧은 이름이 두 글자 이하('장인')면 뒤에 '비경'이 붙을 때만
        info = []
        for kind in ("domain", "enemy", "material"):
            for title in getattr(kb, "info_by_name", {}).get(kind, {}):
                if title in kb.char_by_name or title in kb.weapon_by_name or title in kb.artifact_by_name:
                    continue                            # 캐릭터·아이템과 같은 이름('타르탈리아')은 그쪽이 먼저
                info.append((title, title, kind, NAME_END))
                if kind == "domain" and ": " in title:
                    short = title.split(": ", 1)[1]
                    info.append((short, title, kind, NAME_END if len(short) >= 3 else r"\s?비경"))
        info.sort(key=lambda x: len(x[0]), reverse=True)
        self.info_patterns = [(full, k, re.compile(r"(?:^|[\s\"'“‘(「])" + re.escape(w) + end))
                              for w, full, k, end in info]
        for f in ("region", "weapon", "rarity", "element"):
            for value in sorted({c[f] for c in kb.characters if c[f]}):
                self.condition_patterns.append((f, value, self._condition_pattern(f, value)))
            for alias, value in CONDITION_ALIASES.get(f, {}).items():      # '창' -> 장병기 (core/aliases.py)
                self.condition_patterns.append((f, value, self._condition_pattern(f, alias)))

    @staticmethod
    def _condition_pattern(field_name, value):
        """조건 값 하나를 찾는 정규식. 원소는 '불 원소', 성급은 '5성'처럼 붙는 말까지 본다."""
        v = re.escape(value)
        if field_name == "element":            # '불 원소', '불원소', '불 속성'
            return re.compile(r"(?<![가-힣])" + v + r"\s?(원소|속성)")
        if field_name == "rarity":             # '5성', '5성급'
            return re.compile(r"(?<!\d)" + re.escape(value[0]) + r"\s?성")
        return re.compile(r"(?<![가-힣])" + v + WORD_END)

    # rag_v5: 이름·낱말 인식 개선. 확인: python3 -m core.route_check data/eval/style_questions_dev.csv
    #  [o] 띄어쓰기 없는 질문 ('알하이탐몇성임'): 두 글자 이상 정식 이름은 뒤에 한글이 붙어도 이름으로 본다
    #  [o] 줄임 이름·별명 ('카즈하', '이토', '헤이조'): core/aliases.py
    #  [o] 무기 종류 동의어 ('창' -> 장병기, '대검' -> 양손검, '카탈리스트' -> 법구): core/aliases.py
    #  평가용(style_questions_v1.csv)은 고친 뒤 한 번만 확인한다
    def find_character(self, text):
        """질문에서 캐릭터를 찾아 정식 이름을 돌려준다 (별명 '카즈하'도 정식 이름으로). 없으면 None."""
        for name, pattern in self.name_patterns:
            if pattern.search(text):
                return name
        return None

    def find_characters(self, text):
        """질문에 나온 캐릭터를 모두 찾아 나온 순서대로 정식 이름 목록으로. 예: '카즈하랑 벤티 원소' -> 두 명"""
        found = {}
        for name, pattern in self.name_patterns:           # 긴 이름부터. 찾은 자리는 지워서 별명으로 또 잡히지 않게
            for m in list(pattern.finditer(text)):
                found[name] = min(found.get(name, m.start()), m.start())
                text = text[:m.start()] + " " + "_" * (m.end() - m.start() - 1) + text[m.end():]
        return sorted(found, key=found.get)

    def find_item(self, text):
        """무기·성유물 이름 -> (이름, 'weapon'/'artifact'). 없으면 (None, None)."""
        for name, kind, pattern in self.item_patterns:
            if pattern.search(text):
                return name, kind
        return None, None

    def find_info(self, text):
        """비경·적·육성 재료 이름 -> (이름, 종류). 없으면 (None, None)."""
        for name, kind, pattern in self.info_patterns:
            if pattern.search(text):
                return name, kind
        return None, None

    def find_conditions(self, text):
        """질문에서 조건(원소·무기·성급·지역)을 모두 찾는다. 예: '몬드 5성' -> {'region': '몬드', 'rarity': '5성'}"""
        return {f: v for f, v, p in self.condition_patterns if p.search(text)}

    def replace_conditions(self, previous, question):
        """앞 조건 질문에서 지금 질문과 겹치는 조건만 바꾼다. 겹치는 조건이 없으면 None.
        '몬드 출신 5성' + '4성만' -> '몬드 출신 4성' (이어 붙이면 5성과 4성이 같이 있어 5성으로 답했다)"""
        old, new = self.find_conditions(previous), self.find_conditions(question)
        changed = [f for f in new if f in old and old[f] != new[f]]
        if not changed:
            return None
        for f in changed:
            span = next(m.group() for g, v, p in self.condition_patterns
                        if (g, v) == (f, new[f]) for m in [p.search(question)] if m)
            for g, v, p in self.condition_patterns:
                if (g, v) == (f, old[f]):
                    previous = p.sub(lambda _: span, previous)
        # 새로 더한 조건('4성 활만'의 활)이 있으면 뒤에 붙인다
        return previous if self.find_conditions(previous) == {**old, **new} else f"{previous} {question}"

    def find_field(self, text, character=None):
        """질문이 묻는 항목(element/weapon/rarity/region)을 찾는다. 못 찾으면 None."""
        # 이름 안의 글자가 낱말로 잡히지 않게 이름을 지우고 본다 ('클레어디사람임'의 '레어')
        if character:
            for pattern in [p for full, p in self.name_patterns if full == character]:
                text = pattern.sub(" ", text)
        for f, words in FIELD_WORDS.items():
            if any(w in text for w in words):
                return f
        return None

    @staticmethod
    def find_doc_kind(text):
        """설명으로 묻는 질문이 찾는 문서 종류. 없으면 None. 예: '적에게 스칸다 씨앗을 새기는 스킬이 뭐야?' -> talent"""
        return next((kind for kind, pattern in DOC_KIND_RES if pattern.search(text)), None)

    @staticmethod
    def asked_kind(text):
        """질문 끝에서 묻는 문서 종류. 없으면 None. '활이랑 법구 돌파할 때 모라를 절반만 쓰게 해 주는 특성 뭐야?' -> talent"""
        for kind, pattern in DOC_KIND_RES:
            for m in pattern.finditer(text):
                if ASKED_TAIL_RE.match(text[m.end():]):
                    return kind
        return None

    @staticmethod
    def find_slot(text):
        """스킬 부분 -> '원소 폭발' / '원소 스킬' / '일반 공격' / '고유 특성 N'. 없으면 None."""
        m = PASSIVE_RE.search(text)
        if m:
            return f"고유 특성 {m.group(1)}"
        slot = next((slot for slot, pattern in TALENT_SLOTS if pattern.search(text)), None)
        if slot is None and re.search(r"(?<![가-힣])스킬", text):
            return "원소 스킬"                          # '라이덴 스킬은?': 그냥 '스킬'은 보통 원소 스킬(E)을 말한다 (나머지 스킬 문서도 뒤에 붙는다)
        return slot

    def _after_name(self, text, name, patterns):
        """질문에서 그 이름이 끝난 뒤의 글자 (설명 속 이름인지 볼 때)."""
        for full, *_, pattern in patterns:
            if full == name:
                m = pattern.search(text)
                if m:
                    return text[m.end():]
        return ""

    def route(self, text):
        """질문 -> RouteResult. 위에서부터 먼저 맞는 경로로 보낸다:
        패치(버전·패치 낱말) > 빌드 > 모름(데이터 밖 질문) > 조회 > 아이템(이름) > 조건 > 아이템(종류·옵션) > 모름"""
        text = text.strip()
        character = self.find_character(text)
        m = VERSION_RE.search(text)
        version = m.group(1) if m else None

        if version or any(w in text for w in PATCH_WORDS) \
                or (CHANGE_PHRASE_RE.search(text) and not OUT_OF_DATA_RE.search(text)):
            folder = next((f for f, words in PATCH_FOLDER_WORDS if any(w in text for w in words)), None)
            return RouteResult("patch", character=character, version=version, patch_folder=folder,
                               patch_added=any(w in text for w in ADDED_WORDS))
        if character:
            if BOSS_RE.search(text) and character in getattr(self.kb, "info_by_name", {}).get("enemy", {}):
                return RouteResult("info", info_kind="enemy", info_name=character, farm=True, question=text)
            if BOOK_RE.search(text) and BOOK_FARM_RE.search(text):
                return RouteResult("info", character=character, info_kind="growth_domain", info_name=character,
                                   question=text)
            if GROWTH_RE.search(text) or BOOK_RE.search(text):
                # '카즈하 돌파 재료 뭐야?' (심화 1-1), '나히다 특성 책 뭐야?' (비경을 묻지 않으면 육성 재료 문서)
                return RouteResult("info", character=character, info_kind="growth", info_name=character,
                                   question=text)
            rest = self._after_name(text, character, self.name_patterns)
            if DESC_AFTER_NAME_RE.match(rest) and self.find_doc_kind(rest):
                # '「타르탈리아」를 사안의 힘에서 해방시키며 얻은 무기 파편 소재는?' -> 캐릭터가 아니라 소재를 묻는다
                return RouteResult("doc", doc_kinds=(self.find_doc_kind(rest),), question=text)
            if CONSTELLATION_RE.search(text):           # '라이덴 쇼군 명의 자리 알려줘' (심화 2단계)
                return RouteResult("doc", character=character, doc_kinds=("constellation",), question=text)
            if TALENT_RE.search(text):                  # '나히다 원소 폭발 알려줘', '푸리나 고유 특성 2는?'
                return RouteResult("doc", character=character, doc_kinds=("talent",), slot=self.find_slot(text),
                                   question=text)
            if any(w in text for w in BUILD_WORDS) or BUILD_HINT_RE.search(text):
                return RouteResult("build", character=character)
            field = self.find_field(text, character)
            if field is None and OUT_OF_DATA_RE.search(text):
                return RouteResult("unknown", character=character)
            return RouteResult("lookup", character=character, asked_field=field)
        item, item_kind = self.find_item(text)
        if item and item_kind == "artifact" and FARM_RE.search(text):
            # '청록색 그림자 어디서 파밍해?' -> 효과가 아니라 그 성유물이 나오는 비경 (심화 1-1)
            return RouteResult("info", item=item, item_kind=item_kind, info_kind="domain_reward", info_name=item,
                               farm=True, question=text)
        if item:
            return RouteResult("item", item=item, item_kind=item_kind, question=text)
        info_name, info_kind = self.find_info(text)
        if info_name:
            rest = self._after_name(text, info_name, self.info_patterns)
            rest_kind = self.find_doc_kind(rest)
            if rest_kind and (DESC_AFTER_NAME_RE.match(rest)
                              or (rest_kind != info_kind and not FARM_RE.search(text))):
                # 이름이 설명 속 낱말인 질문 -> 뒤에 나온 종류의 문서를 찾는다
                # '화염 슬라임을 던지는 츄츄족 뭐야?' -> 츄츄족(enemy), '슬라임 농축 원액이라는 3성 소재' -> 소재
                return RouteResult("doc", doc_kinds=(rest_kind,), question=text)
            if info_kind == "material" and CHARACTER_CUE_RE.search(text):
                # '애도의 꽃이 돌파 재료로 필요한 캐릭터 누구야?' -> 그 재료를 쓰는 캐릭터의 육성 재료 문서
                info_kind = "material_users"
            return RouteResult("info", info_kind=info_kind, info_name=info_name, farm=bool(FARM_RE.search(text)),
                               question=text)
        if any(w in text for w in RECOMMEND_WORDS) or ("성유물" in text and "추천" in text):
            # '치명타 올려주는 활 추천해줘'처럼 무기 종류나 옵션을 말하면 아이템 질문 (rag_v5)
            # '성유물 추천해줘', '활 캐릭터 추천해줘'는 누구에게 맞는지 몰라 그대로 unknown
            if not (ITEM_DETAIL_RE.search(text) and not CHARACTER_CUE_RE.search(text)):
                return RouteResult("unknown")
        conditions = self.find_conditions(text)
        asked = self.asked_kind(text)
        doc_kind = asked or self.find_doc_kind(text)
        if not asked and doc_kind in ("talent", "enemy") and ITEM_WORDS_RE.search(text):
            # '스킬을 쓸 때마다 ... 쌓이는 법구는?', '적을 쓰러뜨릴 때 ... 4성 한손검은?' -> 스킬·적이 아니라 무기를 묻는다
            doc_kind = "artifact"
        # 비경·재료·적은 '캐릭·누구'가 있을 때만 캐릭터 질문으로 본다 ('해머를 쓰는 우인단 병사는?'의 '쓰는'은 캐릭터 단서가 아님)
        asks_character = re.search(r"캐릭|누구", text) if doc_kind in ("domain", "material", "enemy") \
            else CHARACTER_CUE_RE.search(text)
        if doc_kind in ("constellation", "talent") or (doc_kind and not asks_character):
            # 이름 없는 설명 질문. '4성 소재', '몬드 무기 비경'처럼 조건 낱말이 있어도 캐릭터를 묻지 않으면 문서 검색
            # 스킬·명의 자리는 '누구'가 있어도 문서 검색 ('강공격 치명타 확률이 15% 오르는 명의 자리 누구야?')
            if doc_kind == "artifact":                  # 무기·성유물 설명은 기존 아이템 벡터 검색 (item_dev_v2 Hit@5 95%)
                return RouteResult("item", question=text)
            return RouteResult("doc", doc_kinds=(doc_kind,), question=text)
        item_words = bool(ITEM_WORDS_RE.search(text)) and not CHARACTER_WEAPON_RE.search(text)
        if conditions and (CHARACTER_CUE_RE.search(text) or not item_words):
            return RouteResult("filter", conditions=conditions)
        if item_words:
            return RouteResult("item", question=text)
        return RouteResult("unknown")
