"""항목마다 genshin-db에 처음 수록된 버전·날짜를 찾아 data/first_seen.json 으로 저장한다 (문서 메타데이터 '작성일'의 출처).

실행 (collector 폴더에서): python3 collect_first_seen.py
그다음 저장소 루트에서:    python3 -m core.documents      (문서에 added_version · added_date 가 붙는다)
"""
import argparse
import json
from collections import Counter
from pathlib import Path

from patchnotes.collector import ensure_repo
from patchnotes.first_seen import added_text, first_seen

ROOT = Path(__file__).parent
DATA_COMMIT = "8e5badd"      # core/documents.py DATA_COMMIT 와 같게 (7.2)
FOLDERS = ["characters", "talents", "constellations", "weapons", "artifacts", "domains", "enemies", "materials"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ref", default=DATA_COMMIT, help="이 커밋까지의 버전만 본다 (문서 데이터와 같은 커밋)")
    ap.add_argument("--repo-dir", default=str(ROOT / "cache" / "genshin-db"))
    ap.add_argument("--out", default=str(ROOT.parent / "data" / "first_seen.json"))
    args = ap.parse_args()

    repo = ensure_repo(args.repo_dir)
    snapshots, items = first_seen(repo, FOLDERS, args.ref)
    payload = {
        "data_commit": args.ref,
        "note": "genshin-db 버전 커밋마다 파일 목록을 비교해 처음 수록된 버전을 기록 (collector/patchnotes/first_seen.py)",
        "snapshots": [{k: s[k] for k in ("version", "commit", "date")} for s in snapshots],
        "items": {k: {**v, "text": added_text(v)} for k, v in sorted(items.items())},
    }
    Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    exact = Counter(v["exact"] for v in items.values())
    print(f"버전 커밋 {len(snapshots)}개 ({snapshots[0]['version']} ~ {snapshots[-1]['version']}), "
          f"항목 {len(items)}개 (정확한 버전 {exact[True]}, 범위 {exact[False]}) -> {args.out}")


if __name__ == "__main__":
    main()
