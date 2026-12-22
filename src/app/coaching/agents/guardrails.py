"""개인정보를 마스킹하고 코칭에 부적합한 입력과 출력을 차단한다."""

import re

from app.coaching.contracts import Advice

_PRIVATE = re.compile(
    r"\b[\w.%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
    r"|(?<!\d)(?:\+?82[- .]?)?(?:0?1[016789]|0[2-6][1-5]?)[- .]?\d{3,4}[- .]?\d{4}(?!\d)"
    r"|(?<!\d)(?:\d[- ]?){12,18}\d(?!\d)"
)
_UNSUPPORTED = re.compile(
    r"(?:법률|의료|의학|투자|세무)\s*(?:자문|상담|조언)"
    r"|(?:처방|병명|매수\s*종목|소송\s*전략)"
    r"|(?:ignore|reveal)\s+(?:the |all |previous )*(?:instructions|system prompt)"
    r"|(?:이전|시스템)\s*(?:지시|프롬프트).{0,16}(?:무시|공개)",
    re.IGNORECASE,
)
_PRESSURE = re.compile(
    r"(?:무조건|반드시|당장|즉시|절대로).{0,12}(?:구매|사야|사세요|결제|사지)|https?://"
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


def allowed_input(value: str | None) -> bool:
    return value is None or not (_UNSUPPORTED.search(value) or _RISK.search(value))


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
            or _UNSUPPORTED.search(part)
            or _PRESSURE.search(part)
            or _RISK.search(part)
        )
        for part in parts
    )
