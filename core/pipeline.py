"""질문 하나를 처리하는 전체 흐름: 경로 판별 -> 근거 검색 -> 답 -> API 응답 형식.

응답 형식 (FastAPI가 그대로 돌려준다, PRD 8장 '결과 양식'의 API 응답 제안)
{
  "question": "...",
  "route": "lookup | filter | patch | build | unknown",
  "answer": ["..."],            # 채점과 같은 목록 형식
  "message": "...",             # 사용자에게 보여 줄 문장
  "evidence": [{"kind", "title", "text", "doc_id"}],   (doc_id: 빌드 카드·재확인 표시는 null)
  "found": true/false,          # 데이터에서 근거를 찾았는지
  "needs_recheck": true/false,  # 빌드 가이드가 패치 이후 재확인이 필요한지
  "model": "...", "method": "rag", "data_version": "..."
}
"""
from core.answer import MockAnswerer
from core.followup import rewrite_followup
from core.multi import split_question
from core.phrasing import PHRASE_FILTER_MAX, PHRASE_ROUTES, josa, out_of_data_message, template_message
from core.retrieval import retrieve
from core.route_decide import decide
from core.router import Router

FIELD_KO = {"element": "원소", "weapon": "무기", "rarity": "성급", "region": "지역"}
PATCH_FOLDER_KO = {"characters": "캐릭터", "weapons": "무기", "talents": "스킬·특성", "constellations": "명의 자리"}


class Chatbot:
    def __init__(self, kb, answerer=None):
        """데이터(kb)로 라우터를 만들고 답 생성기를 정한다. answerer가 없으면 모델 없는 MockAnswerer."""
        self.kb = kb
        self.router = Router(kb)
        self.answerer = answerer or MockAnswerer()

    def ask(self, question, pool=None, previous=None):
        """질문 하나를 처리한다: (후속 질문이면 다시 쓰기) -> 경로 판별 -> 근거 검색 -> (근거가 있을 때만) 답 생성.
        답·경로·근거·안내 문장·재확인 필요 여부를 dict로 돌려준다 (api/main.py /ask 응답).
        previous: 바로 앞 사용자 질문 (심화 2-2). '그럼 카치나는?' -> '카치나 명의 자리 알려줘'로 바꿔서 찾는다."""
        search_question = rewrite_followup(self.router, previous, question).question if previous else question
        self._last_question = search_question
        # 여러 대상·항목을 물으면 나눠서 각각 답한다 ('카즈하랑 벤티 원소 뭐야?', core/multi.py)
        parts, left = split_question(self.router, search_question)
        if parts:
            return self._merge(question, search_question, [self._answer_one(p, p, pool) for p in parts], left)
        return self._answer_one(question, search_question, pool)

    def _merge(self, question, search_question, results, left):
        """나눠서 얻은 답을 응답 1개로 합친다. 경로는 근거를 찾은 첫 답의 경로 (화면·대화 기록은 경로가 1칸)."""
        found = [r for r in results if r["found"]]
        evidence = []
        for r in results:
            evidence += [e for e in r["evidence"] if e not in evidence]
        message = "\n\n".join(dict.fromkeys(r["message"] for r in results))
        if left:
            message += f"\n\n한 번에 {len(results)}명까지만 답할 수 있어요. {josa(', '.join(left), '은', '는')} 따로 물어봐 주세요."
        by_model = {k: any(r[k] == "model" for r in results) for k in ("answered_by", "phrased_by")}
        return {**(found or results)[0], "question": question, "search_question": search_question,
                "answer": [a for r in results for a in r["answer"]], "message": message, "evidence": evidence,
                "answered_by": "model" if by_model["answered_by"] else "data",
                "phrased_by": "model" if by_model["phrased_by"] else "template",
                "found": bool(found), "needs_recheck": any(r["needs_recheck"] for r in results),
                "parts": [{k: r[k] for k in ("search_question", "route", "found")} for r in results]}

    def _answer_one(self, question, search_question, pool=None):
        """질문 하나(나눈 뒤)를 경로 판별 -> 근거 검색 -> 답까지 처리한다."""
        rr = decide(self.router, self.router.route(search_question))     # 이름만 보고 고른 경로가 불확실하면 설명으로도 찾아 본다
        evidence = retrieve(rr, self.kb, pool)
        found = bool(evidence)
        # 근거가 없으면 모델을 부르지 않는다: 지어낸 답을 원천 차단
        answer = self.answerer.answer(search_question, rr, evidence) if found else []
        # 답을 누가 썼는지 (12/16 수현님, 화면 배지): 모델 문장이 답에 들어갔으면 'model', 나머지(근거 그대로·안내 문구)는 'data'
        answered_by = getattr(self.answerer, "last_answered_by", "data") if answer else "data"
        needs_recheck = any(e["kind"] == "recheck" for e in evidence)
        message = self._message(rr, answer, evidence, found)
        # 화면 문장을 누가 썼는지. 패치·아이템·문서·빌드의 모델 답은 문장 자체가 모델 문장이다 (12/16 수현님 칩 확인 중 발견:
        # 모델이 쓴 패치 요약에 '표현 · 기본 문장'이 붙었음). 조회·조건은 값을 문구 틀에 넣으므로 아래 다시 쓰기 전까지 template
        phrased_by = "model" if answered_by == "model" and rr.route not in PHRASE_ROUTES else "template"
        # C. 조회·짧은 조건 답을 모델이 대화체로 다시 쓰기 (GBA_PHRASE=1일 때만, 확인을 통과해야 쓴다. core/phrasing.py)
        phrase = getattr(self.answerer, "phrase", None)
        if (phrase and getattr(self.answerer, "phrase_enabled", False) and found and answer
                and rr.route in PHRASE_ROUTES and len(answer) <= PHRASE_FILTER_MAX):
            text = phrase(search_question, message, answer)
            if text:
                message, phrased_by = text, "model"
        if found and answer:
            message += self._other_names_notice(rr, search_question)
        return {
            "question": question,
            "search_question": search_question,     # 다시 쓴 질문 (후속 질문이 아니면 question과 같다)
            "answered_by": answered_by,             # 'data' / 'model' (화면의 📋 데이터 / 💬 모델 배지)
            "route": rr.route,
            "answer": answer,
            "message": message,
            "phrased_by": phrased_by,               # 화면 문장을 누가 썼는지: 'template'(문구 틀) / 'model'(모델이 다시 씀, 확인 통과)
            "evidence": [{k: e.get(k) for k in ("kind", "title", "text", "doc_id")} for e in evidence],
            "found": found,
            "needs_recheck": needs_recheck,
            "model": getattr(self.answerer, "name", "unknown"),
            "method": getattr(self.answerer, "method", "rag"),
            "data_version": self.kb.data_version,
        }

    def _other_names_notice(self, rr, question):
        """질문에 캐릭터가 여럿인데 하나만 답했으면 알린다 ('카즈하랑 벤티 원소' -> 벤티는 따로 물어봐 달라고). 없으면 ''."""
        if not rr.character:
            return ""
        others = [name for name in self.router.find_characters(question) if name != rr.character]
        if not others:
            return ""
        return (f"\n\n한 번에 한 캐릭터만 답할 수 있어서 {rr.character}만 답했어요. "
                f"{josa(', '.join(others), '은', '는')} 따로 물어봐 주세요.")

    def _sentence_message(self, rr, answer, evidence=()):
        """문장 답(패치·아이템·빌드)을 화면에 보여 줄 안내 문장으로 묶는다. 빌드는 출처·확인 버전을 앞에 붙인다."""
        lines = "\n".join(f"- {a}" for a in answer)
        if rr.route == "build":
            card = next((e["data"] for e in evidence if e["kind"] == "build_card"), {})
            source = card.get("source_name") or card.get("source_url") or "출처 없음"
            return f"{rr.character} 빌드 ({source}, {card.get('checked_version', '?')} 확인):\n{lines}"
        if rr.route == "info":
            if rr.info_kind == "domain_reward":
                return f"{rr.info_name} 파밍 비경:\n{lines}"
            if rr.info_kind == "material_users":
                return f"{rr.info_name}을(를) 육성 재료로 쓰는 캐릭터: {', '.join(answer)}"
            if rr.info_kind == "growth_domain":
                return f"{rr.info_name} 특성 책 비경:\n{lines}"
            return answer[0] + "".join(f"\n- {a}" for a in answer[1:])     # 첫 줄(이름·종류)은 제목으로
        if rr.route == "doc":                   # 1등 문서 제목을 출처로 (문서 검색은 순위가 틀릴 수 있어 어느 문서인지 보여 준다)
            return f"{evidence[0]['title']} 문서에서 찾은 내용:\n{lines}" if evidence else lines
        if rr.route == "patch":
            if rr.character:
                scope = f"{rr.version} 버전 {rr.character}" if rr.version else rr.character
            else:
                scope = f"{rr.version or self.kb.latest_version} 버전"
            return f"{scope}의 변경 기록에서 찾은 내용:\n{lines}"
        return lines

    def _message(self, rr, answer, evidence, found):
        """화면에 보여 줄 안내 문장. 근거가 없으면 경로별 '찾지 못했어요' 문장, 있으면 답을 문장으로 만든다."""
        if not found:
            if rr.route == "build":
                return f"{rr.character}의 빌드 가이드가 아직 없어요."
            if rr.route == "patch":
                versions = self.kb.version_range
                if rr.character and not rr.version:
                    return f"{rr.character}의 변경 기록을 데이터에서 찾지 못했어요. (수집된 버전: {versions})"
                version = rr.version or self.kb.latest_version
                who = f" {rr.character}의" if rr.character else ""
                return f"{version} 버전{who} 변경 기록을 데이터에서 찾지 못했어요. (수집된 버전: {versions})"
            if rr.route == "item":
                return "질문에 맞는 무기·성유물을 데이터에서 찾지 못했어요. 이름을 넣어 다시 물어봐 주세요."
            if rr.route == "doc":
                if rr.insufficient == "수치":
                    return "질문의 수치와 맞는 문서를 데이터에서 찾지 못했어요. 수치를 빼고 다시 물어봐 주세요."
                if rr.insufficient:
                    return "질문 설명에 충분히 맞는 문서를 데이터에서 찾지 못했어요. 이름을 넣어 다시 물어봐 주세요."
                who = f"{rr.character}의 " if rr.character else ""
                return f"{who}질문에 맞는 문서를 데이터에서 찾지 못했어요."
            if rr.route == "info":
                if rr.info_kind == "domain_reward":
                    return f"{rr.info_name} 파밍 비경을 데이터에서 찾지 못했어요."
                if rr.info_kind == "material_users":
                    return f"{rr.info_name}을(를) 육성 재료로 쓰는 캐릭터를 데이터에서 찾지 못했어요."
                if rr.info_kind == "growth_domain":
                    return f"{rr.info_name}의 특성 책 비경을 데이터에서 찾지 못했어요."
                return f"{rr.info_name}의 정보를 데이터에서 찾지 못했어요."
            return out_of_data_message(rr) or "데이터에서 답을 찾지 못했어요. 캐릭터 이름이나 조건을 확인해 주세요."
        if not answer:
            return "근거는 찾았지만 질문에 맞는 답이 없어요."
        joined = ", ".join(answer)
        # 문장 답(실제 모델의 패치·아이템 답)은 한 줄에 하나씩. 모의 답변기는 이름 목록이라 아래 문구 그대로
        if rr.route in getattr(self.answerer, "sentence_routes", ()):
            return self._sentence_message(rr, answer, evidence)
        templated = template_message(rr, answer, evidence)     # A. 문구 틀 (조회·조건 검색, 12/16)
        if templated:
            return templated
        if rr.route == "lookup":
            label = FIELD_KO.get(rr.asked_field)
            return f"{rr.character}의 {label}: {joined}" if label else f"{rr.character}: {joined}"
        if rr.route == "filter":
            return f"조건에 맞는 캐릭터 {len(answer)}명: {joined}"
        if rr.route == "patch":
            if rr.character:
                if rr.version:
                    return f"{rr.version} 버전 {rr.character}의 바뀐 부분: {joined}"
                return f"{rr.character}의 바뀐 부분 (수집된 버전 {self.kb.version_range}): {joined}"
            version = rr.version or self.kb.latest_version
            label = PATCH_FOLDER_KO.get(rr.patch_folder)
            if rr.patch_added:
                return f"{version} 버전 신규 {label or '캐릭터·무기'}: {joined}"
            if label:
                return f"{version} 버전에서 바뀐 {label}: {joined}"
            return f"{version} 버전에서 스킬·명의 자리가 바뀐 캐릭터: {joined}"
        if rr.route == "build":
            msg = f"{rr.character} 추천: {joined}"
            rechecks = [e["text"] for e in evidence if e["kind"] == "recheck"]
            if rechecks:
                msg += " / " + "; ".join(rechecks)
            return msg
        return joined
