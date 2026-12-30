"""AI 전송·저장 문자열과 출력 검사에서 공유하는 개인정보 패턴.

한국 주소·계좌는 문맥이 분명한 형식만 탐지한다. 실제 신분·계좌의 진위나 모든 자연어
표기를 판별하지 않으며, 기존의 모호한 긴 숫자열 보호는 유지한다.
"""

import re

MASK = "[개인정보]"
_CONTACT = re.compile(
    # 허용 문자 구간의 시작에서만 이메일을 검사한다. 단어 경계마다 재탐색하면
    # 'a-' 같은 긴 비이메일 문자열에서 처리 비용이 제곱으로 증가한다.
    # possessive 반복은 @가 없을 때 로컬 부분 안에서 되돌아가는 것도 막는다.
    r"(?<![\w.%+-])[\w.%+-]++@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![A-Za-z0-9_-])"
    r"|(?<!\d)(?:\+?82[- .]?)?(?:0?1[016789]|0[2-6][1-5]?)"
    r"[- .]?\d{3,4}[- .]?\d{4}(?!\d)"
)
_RESIDENT = re.compile(
    r"(?<!\d)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])"
    r"[ \t]*(?:[-.‐‑–—][ \t]*)?[1-8]\d{6}(?!\d)"
)
_BANK = (
    r"(?:국민은행|신한은행|우리은행|하나은행|농협은행|기업은행|IBK기업은행|SC제일은행"
    r"|한국씨티은행|수협은행|대구은행|부산은행|경남은행|광주은행|전북은행|제주은행"
    r"|카카오뱅크|케이뱅크|토스뱅크|우체국|새마을금고|신협)"
)
_ACCOUNT = re.compile(
    r"(?P<label>(?:(?:입금\s*계좌|송금\s*계좌|계좌(?:번호)?|통장\s*번호)(?:은|는)?"
    r"[ \t:：=]*(?:" + _BANK + r"[ \t:：=]*)?|" + _BANK + r"[ \t]*(?:계좌(?:번호)?)?[ \t:：=]*))"
    r"(?P<number>\d(?:[ \t-]?\d){7,15})(?!\d)"
)
_REGION = (
    r"(?:서울(?:특별시|시)?|부산(?:광역시|시)?|대구(?:광역시|시)?|인천(?:광역시|시)?|광주(?:광역시|시)?"
    r"|대전(?:광역시|시)?|울산(?:광역시|시)?|세종(?:특별자치시|시)?|경기(?:도)?"
    r"|강원(?:특별자치도|도)?|충청북도|충청남도|전북특별자치도|전라북도|전라남도"
    r"|경상북도|경상남도|제주(?:특별자치도|도)?|충북|충남|전북|전남|경북|경남)"
)
_ADMIN = r"(?:[가-힣]{1,15}(?:시|군|구|읍|면)[ \t]+){0,4}"
_NUMBER = r"\d{1,5}(?:-\d{1,5})?"
_PLACE = (
    # '종로1가 123-4'를 도로명 '종로' + 번호 '1'로 먼저 소비하지 않는다.
    # 지번을 우선해 번지와 뒤따르는 동·호수까지 같은 주소로 마스킹한다.
    r"(?:[가-힣0-9·]{1,20}(?:동|리|가)[ \t]+(?:산[ \t]*)?"
    + _NUMBER
    + r"|[가-힣A-Za-z0-9·.]{1,35}(?:대로|로|길)[ \t]*"
    + _NUMBER
    + r")"
)
_DETAIL = (
    r"(?:[ \t,]*(?:[A-Za-z가-힣0-9]{1,15}(?:아파트|빌라|빌딩|타워|오피스텔)"
    r"|[A-Za-z가-힣0-9]{1,8}(?:동|호|층))){0,5}"
)
_ADDRESS = re.compile(r"(?<![가-힣A-Za-z0-9])" + _REGION + r"[ \t]+" + _ADMIN + _PLACE + _DETAIL)
_ADMIN_ADDRESS = re.compile(
    r"(?<![가-힣A-Za-z0-9])(?:[가-힣]{1,15}(?:시|군|구|읍|면)[ \t]+){1,4}" + _PLACE + _DETAIL
)
_LABELED_ADDRESS = re.compile(
    r"(?P<label>(?:도로명\s*주소|지번\s*주소|집\s*주소|배송지|거주지|주소)"
    r"(?:은|는)?[ \t:：=]+)" + _ADMIN + _PLACE + _DETAIL
)
_LONG_NUMBER = re.compile(r"(?<!\d)(?:\d[- ]?){12,18}\d(?!\d)")
_PRICE_LABEL = re.compile(r"(?:가격|예산|금액)(?:은|는)?[ \t:：=]*$")


def _mask_long_number(match: re.Match) -> str:
    value = match.group()
    before = match.string[max(0, match.start() - 30) : match.start()]
    after = match.string[match.end() :]
    # SKU로 표시되고 영문 suffix가 있는 상품 코드만 제한적으로 보존한다.
    # VISA/card 같은 접두어 뒤의 실제 카드 숫자열은 기존처럼 마스킹한다.
    if (
        value.isascii()
        and value.isdigit()
        and re.search(r"(?:^|[^A-Za-z0-9])SKU[-_]?$", before, re.IGNORECASE)
        and re.match(r"[A-Za-z]", after)
    ):
        return value
    # 명시적인 가격만 예외로 둔다. 주민번호·계좌는 이 검사보다 먼저 제거한다.
    if (
        value.isascii()
        and value.isdigit()
        and int(value) <= 10**12
        and re.match(r"[ \t]*원", after)
        and _PRICE_LABEL.search(match.string[max(0, match.start() - 20) : match.start()])
    ):
        return value
    return MASK


def mask_private(value: str) -> str:
    # 주소 상세에 들어 있는 숫자가 먼저 가려져 주소 인식이 끊기지 않도록 순서를 유지한다.
    value = _LABELED_ADDRESS.sub(lambda m: m["label"] + MASK, value)
    value = _ADDRESS.sub(MASK, value)
    value = _ADMIN_ADDRESS.sub(MASK, value)
    value = _ACCOUNT.sub(lambda m: m["label"] + MASK, value)
    value = _RESIDENT.sub(MASK, value)
    value = _CONTACT.sub(MASK, value)
    return _LONG_NUMBER.sub(_mask_long_number, value)


def contains_private(value: str) -> bool:
    """출력은 변환하지 않고 입력 마스킹과 동일한 탐지 결과로 폐기한다."""
    return mask_private(value) != value
