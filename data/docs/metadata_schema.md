# 문서 메타데이터 구성표

`data/docs/documents_ko.jsonl` 문서 2,785개의 메타데이터. 만드는 코드: `core/documents.py`

## 1. 공통 메타데이터 (모든 문서)

| 칸 | 뜻 | 예시 |
| --- | --- | --- |
| `kind` | 문서 종류 (영문 키, doc_id 앞부분) | character |
| `title` | 문서 제목 | 아이테르 |
| `category` | 카테고리 (한글) | 캐릭터 |
| `data_version` | 데이터 기준 게임 버전 | 7.2 |
| `added_version` | genshin-db에 처음 수록된 버전 (작성일 기준 버전) | 1.5 |
| `added_when` | 수록 시점을 사람이 읽는 글로 ('7.2', '6.6 이후 ~ 7.0', '2.5 또는 그 이전') | 1.5 또는 그 이전 |
| `added_date` | 작성일: 처음 수록된 버전 커밋의 날짜 (패치 문서는 변경 기록 커밋 날짜) | 2021-04-26 |
| `source` | 원본 (genshin-db 커밋) | genshin-db 8e5badd |

## 2. 종류별 메타데이터

| 종류 (category) | 문서 수 | 작성일 있음 | 종류별 칸 | 예시 문서 |
| --- | --- | --- | --- | --- |
| character (캐릭터) | 126 | 126 | `name`, `element`, `weapon`, `rarity`, `region` | 아이테르 |
| talent (스킬) | 797 | 797 | `name`, `slot`, `skill_name` | 아이노 일반 공격: 뚝딱뚝딱 수리법 |
| constellation (명의 자리) | 129 | 129 | `name` | 아이노 명의 자리 |
| weapon (무기) | 256 | 256 | `name`, `weapon`, `rarity`, `main_stat` | 사면 |
| artifact (성유물) | 63 | 63 | `name`, `rarity` | 바람이 시작되는 날 |
| domain (비경) | 72 | 72 | `name`, `domain_type`, `region`, `days`, `levels`, `files` | 연무 비경: 모래 제단 |
| enemy (적) | 351 | 351 | `name`, `enemy_type`, `family` | 심연 사도·서리 내림 |
| material (육성 재료) | 542 | 542 | `name`, `material_type`, `rarity`, `domain`, `days` | 어둠의 핵 |
| growth (캐릭터 육성 재료) | 124 | 124 | `name`, `ascension_materials`, `talent_materials` | 아이테르 육성 재료 |
| patch (패치 변경) | 325 | 325 | `name`, `version`, `folder`, `change_type` | 5.0 카치나 |

## 3. 작성일을 정한 방법

genshin-db 원본에는 버전·날짜 칸이 없다. `collector/collect_first_seen.py`가 버전 커밋(1.5 ~ 7.2)마다 파일 목록을 비교해 처음 수록된 버전과 그 커밋 날짜를 `data/first_seen.json`에 남기고, 문서를 만들 때 붙인다.

- 버전 커밋이 빠진 구간(1.5 다음이 2.5)에 들어온 항목은 범위로 남긴다 (`added_when` = '1.5 이후 ~ 2.5').
- 게임 출시 버전이 아니라 genshin-db 수록 버전이라, 늦게 수록된 항목은 출시보다 늦게 잡힌다.
- 패치 문서는 변경 기록 자체의 버전·날짜를 쓴다.
