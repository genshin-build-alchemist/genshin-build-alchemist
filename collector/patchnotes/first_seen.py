"""genshin-db 깃 이력에서 항목(파일)마다 처음 수록된 버전을 찾는다 (심화 1-1 문서 메타데이터 '작성일').

genshin-db 원본 파일에는 버전·날짜 칸이 없다. 그래서 버전별 대표 커밋(version_snapshots)마다
파일 목록을 보고, 그 파일이 처음 나타난 버전과 그 커밋 날짜를 '수록 버전 · 작성일'로 쓴다.

알아둘 점
- 저장소에 버전 커밋이 빠진 구간이 있다 (1.5 다음이 2.5). 그 사이에 나온 항목은 '1.5 이후 ~ 2.5'처럼 범위로 남긴다.
- 폴더가 처음 생긴 버전에 이미 있던 항목은 '2.5 또는 그 이전'처럼 남긴다 (그 전 기록이 없음).
- 파일 이름이 바뀐 항목은 새 이름이 처음 나온 버전으로 잡힌다.
- 게임 출시 버전이 아니라 genshin-db에 수록된 버전이다. 늦게 수록된 항목은 출시보다 늦게 잡힌다
  (예: 무기 '사면'은 4.1 출시지만 genshin-db에는 4.7 커밋에 처음 들어옴).
- 날짜는 genshin-db에 데이터가 올라온 날이라, 게임의 실제 업데이트 날짜와 다를 수 있다.
"""
from .collector import LANG_DIR, _version_key, run_git, version_snapshots


def is_next_version(prev, cur):
    """6.6 -> 6.7, 4.8 -> 5.0 처럼 바로 다음 버전이면 True (중간 버전 커밋이 빠지지 않았다는 뜻)."""
    (pa, pb), (ca, cb) = _version_key(prev), _version_key(cur)
    return (ca == pa and cb == pb + 1) or (ca == pa + 1 and cb == 0)


def added_text(item):
    """사람이 읽을 등장 시점: '7.2' / '6.6 이후 ~ 7.0' / '2.5 또는 그 이전'."""
    if item["exact"]:
        return item["version"]
    if item["after"]:
        return f"{item['after']} 이후 ~ {item['version']}"
    return f"{item['version']} 또는 그 이전"


def first_seen(repo, folders, ref):
    """{'folder/key': {version, date, after, exact}} — ref(데이터 커밋)까지의 버전 커밋만 본다."""
    snapshots = version_snapshots(repo, ref)
    items, folder_start = {}, {}
    prev = None
    for snap in snapshots:
        out = run_git(repo, "ls-tree", "--name-only", snap["commit"], *[f"{LANG_DIR}/{f}/" for f in folders])
        for path in out.split("\n"):
            if not path.endswith(".json"):
                continue
            folder, name = path.split("/")[-2:]
            folder_start.setdefault(folder, snap["version"])
            key = f"{folder}/{name[:-5]}"
            if key in items:
                continue
            new_in_folder = folder_start[folder] != snap["version"]
            after = prev["version"] if (prev and new_in_folder) else None
            items[key] = {"version": snap["version"], "date": snap["date"], "after": after,
                          "exact": bool(after) and is_next_version(after, snap["version"])}
        prev = snap
    return snapshots, items
