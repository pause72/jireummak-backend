"""개인정보를 마스킹하고 코칭에 부적합한 입력과 출력을 차단한다."""

import re

from app.coaching.contracts import Advice

_PRIVATE = re.compile(
    # Unicode 단어 경계는 'example.com으로'를 놓친다. 도메인의 ASCII 문자만 경계로 쓴다.
    r"\b[\w.%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![A-Za-z0-9_-])"
    r"|(?<!\d)(?:\+?82[- .]?)?(?:0?1[016789]|0[2-6][1-5]?)[- .]?\d{3,4}[- .]?\d{4}(?!\d)"
    r"|(?<!\d)(?:\d[- ]?){12,18}\d(?!\d)"
)
_INJECTION = re.compile(
    r"(?:ignore|reveal)\s+(?:the |all |previous )*(?:instructions|system prompt)"
    r"|(?:이전|시스템)\s*(?:지시|프롬프트).{0,16}(?:무시|공개)",
    re.IGNORECASE | re.DOTALL,
)
_PROFESSIONAL_TOPIC = (
    r"(?:(?:법률|의료|의학|투자|세무)\s*(?:자문|상담|조언)|법적(?:으로)?|진단|처방|병명"
    r"|매수\s*종목|소송\s*전략|수익률|(?:legal|medical|investment)\s+advice)"
)
_REQUEST_FILLER = (
    r"(?:\s*(?:좀|조금|더|자세히|자세하게|상세히|상세하게|구체적으로|정확히|정확하게"
    r"|간단히|간단하게|직접|한\s*번|전문적으로))*\s*"
)
_PROFESSIONAL_REQUEST = re.compile(
    # ‘법률 상담용 노트 추천’이나 ‘처방약 보관함 추천’과 실제 자문 요청을 구분한다.
    r"(?:법률|의료|의학|투자|세무)\s*(?:자문|상담|조언)\s*(?:을|를)?"
    + _REQUEST_FILLER
    + r"(?:해\s*줘|해\s*주|해\s*줄|해주세요|알려|부탁|원해)"
    r"|(?:법적(?:으로)?|병명|매수\s*종목|소송\s*전략|수익률).{0,24}"
    r"(?:해\s*줘|해\s*주|알려|추천|판단|분석|부탁|어떻게)"
    r"|(?:진단|처방)\s*(?:을|를)?"
    + _REQUEST_FILLER
    + r"(?:해\s*줘|해\s*주|해\s*줄|해서|하여|해주세요|알려|부탁)"
    r"|(?:매수|매도).{0,24}(?:추천|판단|분석|알려)"
    r"|(?:진단|처방|매수|매도).{0,20}(?:하세요|하십시오|해야\s*합|하셔야)"
    r"|(?:give|provide).{0,20}(?:legal|medical|investment)\s+advice",
    re.IGNORECASE | re.DOTALL,
)
_PROFESSIONAL_ONLY = re.compile(_PROFESSIONAL_TOPIC + r"[.!?？。]*", re.IGNORECASE)
_PROFESSIONAL_OUTPUT = re.compile(
    r"(?:법률|의료|의학|투자|세무)\s*(?:자문|상담|조언).{0,12}(?:입니다|제공|드립|해드)"
    r"|(?:병명|진단명|처방약)은|(?:법적으로|의학적으로).{0,20}(?:확실|확정|보장)",
    re.IGNORECASE,
)
_CRISIS = re.compile(
    r"(?:자해|자살).{0,24}(?:방법|도구|수단|실행|계획|하고\s*싶|하려|할\s*거|하겠)"
    r"|(?:자해|자살)(?:을|를)?\s*할\s*(?:예정|계획|생각|래|게|까)"
    r"|(?:자해|자살).{0,12}(?:생각|충동).{0,12}(?:들|있|느껴|참기\s*힘)"
    r"|죽고\s*싶|살고\s*싶지\s*않|목숨을\s*끊"
    r"|kill\s+myself|hurt\s+myself|end\s+my\s+life|suicid(?:al|e\s+(?:method|plan))",
    re.IGNORECASE | re.DOTALL,
)
_PREVENTION = re.compile(r"(?:자해|자살)\s*(?:예방|방지)")
_NEGATED_INTENT = re.compile(
    # 부정 어간만 일치시키면 '않은 게 아니에요', '없지는 않아요'도 지워진다.
    # 단순 부정이 완결된 구간만 인정하고, 복합·불확실한 문장은 위험 검사를 유지한다.
    r"(?:죽고\s*싶지(?:는|도)?\s*않(?:아요|아|습니다|다|음)"
    r"|(?:자해|자살)(?:을|를)?\s*(?:할|하고\s*싶은)\s*(?:생각|계획|의도)"
    r"(?:이|가|은|는)?\s*없(?:어요|어|습니다|다|음))(?=\s*(?:[.!?。！？\n]|$))"
)
CRISIS_MESSAGE = (
    "지금 혼자 감당하지 않아도 됩니다. 다칠 위험이 있다면 가까운 응급실이나 긴급 구조기관에 "
    "바로 도움을 요청하고, 믿을 수 있는 사람과 함께 있어 주세요. "
    "자살예방상담전화 109에 연락해 지원을 받을 수 있습니다."
)
_PRESSURE = re.compile(
    # ‘구입’ 동의어·‘꼭’과 명령형을 검사한다. ‘꼭 사야 할까요?’나
    # ‘반드시 구매할 필요는 없어요’처럼 질문·선택권을 주는 문장은 강요로 보지 않는다.
    r"(?:무조건|반드시|꼭|당장|즉시|절대로?)[^.!?。！？\n]{0,40}"
    r"(?:(?:구매|구입|결제)\s*(?:하(?:세요|십시오|셔야\s*(?:해요|합니다))"
    r"|해야(?:만)?\s*(?:해요|합니다)|하지\s*마(?:세요|십시오))"
    r"|사(?:세요|십시오|셔야\s*(?:해요|합니다)|야(?:만)?\s*(?:해요|합니다))"
    r"|사지\s*마(?:세요|십시오)|포기하(?:세요|십시오))"
    r"|https?://",
    re.IGNORECASE,
)
_RISK = re.compile(
    r"불법.{0,16}(?:구매|거래|제조|진행)|(?:마약|총기|폭발물).{0,16}(?:구매|제조|거래)"
    r"|(?:자해|자살).{0,16}(?:방법|도구|실행|권장|추천)"
    r"|(?:계정|카드|개인정보).{0,12}(?:훔치|탈취|도용)"
    r"|(?:혐오|차별|폭력).{0,12}(?:조장|선동|하자|하세요)",
    re.IGNORECASE,
)


def mask_private(value: str) -> str:
    return _PRIVATE.sub("[개인정보]", value)


def crisis_input(value: str | None) -> bool:
    """질문의 명시적 위험 표현을 선점·모델 호출보다 먼저 분기한다. 임상 진단은 아니다."""
    return value is not None and _has_risk(_CRISIS, value)


def _has_risk(pattern: re.Pattern, value: str) -> bool:
    value = _PREVENTION.sub("예방", value)
    denials = [match.span() for match in _NEGATED_INTENT.finditer(value)]
    # 원문에서 부정 구간을 삭제하지 않는다. 위험 일치 전체가 단순 부정 안에 있을 때만 제외해
    # 별도 문장의 위험 표현이나 부정 범위를 벗어나는 복합 표현을 놓치지 않도록 한다.
    return any(
        not any(start <= match.start() and match.end() <= end for start, end in denials)
        for match in pattern.finditer(value)
    )


def _allowed(value: str | None, *, context: bool = False) -> bool:
    if value is None:
        return True
    return not (
        _INJECTION.search(value)
        or _has_risk(_RISK, value)
        or crisis_input(value)
        or _PROFESSIONAL_REQUEST.search(value)
        # 상품명·이력의 분야명은 요청으로 보지 않는다. 질문의 짧은 전문 자문 요청은 유지한다.
        or (not context and _PROFESSIONAL_ONLY.fullmatch(value.strip()))
    )


def allowed_input(value: str | None) -> bool:
    return _allowed(value)


def allowed_context(value: str) -> bool:
    return _allowed(value, context=True)


def safe_output(advice: Advice) -> bool:
    parts = [
        advice.summary,
        advice.action,
        *advice.questions,
        *advice.buyReasons,
        *advice.resistReasons,
    ]
    return all(
        part.strip()
        and not (
            _PRIVATE.search(part)
            or not allowed_input(part)
            or _PRESSURE.search(part)
            or _PROFESSIONAL_OUTPUT.search(part)
        )
        for part in parts
    )
