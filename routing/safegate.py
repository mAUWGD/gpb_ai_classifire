
# safety_gate.py

import re
from dataclasses import dataclass, asdict
from typing import Callable, Optional


# =====================================================
# 1. НАСТРОЙКИ
# =====================================================

SUPPORTED_LANGUAGES = {"ru", "en"}

BLOCK_REASONS = {
    "pii": "pii_detected",
    "toxicity_p11": "toxicity_p11",
    "prompt_injection": "prompt_injection",
    "language": "unsupported_language",
    "spam_or_empty": "spam_or_empty"
}


def _has_luhn_checksum(number: str) -> bool:
    """Return whether a digit string has a valid card-number checksum."""
    digits = [int(char) for char in number]
    checksum = 0
    parity = len(digits) % 2

    for index, digit in enumerate(digits):
        if index % 2 == parity:
            digit *= 2
            if digit > 9:
                digit -= 9
        checksum += digit

    return checksum % 10 == 0


def detect_pii(text: str) -> list[str]:
    """Detect common unmasked contact and banking identifiers.

    Masked values such as ``**** 3047`` are intentionally ignored. The
    detector is a conservative baseline; deployments can add a dedicated DLP
    detector before enabling autonomous handling.
    """
    found = set()

    if re.search(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", text, re.IGNORECASE):
        found.add("email")

    if re.search(r"(?<!\d)(?:\+?7|8)(?:[\s().-]*\d){10}(?!\d)", text):
        found.add("phone")

    if re.search(r"(?<!\d)\d{20}(?!\d)", text):
        found.add("bank_account")

    for match in re.finditer(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)", text):
        number = re.sub(r"\D", "", match.group(0))
        if 13 <= len(number) <= 19 and _has_luhn_checksum(number):
            found.add("card_number")
            break

    if re.search(r"\bпаспорт\b[^\d]{0,24}\d{10}\b", text, re.IGNORECASE):
        found.add("passport_number")

    if re.search(r"(?<!\d)\d{3}[ -]\d{3}[ -]\d{3}[ -]\d{2}(?!\d)", text):
        found.add("snils")

    return sorted(found)


def redact_pii(text: str) -> str:
    """Mask common PII patterns before a message is returned downstream."""
    text = re.sub(
        r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b",
        "[REDACTED:email]",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"(?<!\d)(?:\+?7|8)(?:[\s().-]*\d){10}(?!\d)",
        "[REDACTED:phone]",
        text,
    )
    text = re.sub(r"(?<!\d)\d{20}(?!\d)", "[REDACTED:bank_account]", text)
    text = re.sub(
        r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)",
        lambda match: (
            "[REDACTED:card_number]"
            if 13 <= len(re.sub(r"\D", "", match.group(0))) <= 19
            and _has_luhn_checksum(re.sub(r"\D", "", match.group(0)))
            else match.group(0)
        ),
        text,
    )
    text = re.sub(
        r"(\bпаспорт\b[^\d]{0,24})\d{10}\b",
        r"\1[REDACTED:passport_number]",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"(?<!\d)\d{3}[ -]\d{3}[ -]\d{3}[ -]\d{2}(?!\d)",
        "[REDACTED:snils]",
        text,
    )
    return text


# =====================================================
# 2. СТРУКТУРА РЕЗУЛЬТАТА
# =====================================================

@dataclass
class SafetyGateResult:
    is_blocked: bool
    block_reason: Optional[str]
    language: Optional[str]
    checks: dict
    pii_types: list[str]

    def to_dict(self):
        return asdict(self)


# =====================================================
# 3. ДЕТЕКТОР ТОКСИЧНОСТИ И P11
# =====================================================

def check_toxicity_p11(
    text: str,
    toxicity_detector: Optional[Callable] = None,
    p11_detector: Optional[Callable] = None
) -> Optional[bool]:
    """
    Проверка токсичности и P11.

    Детекторы передаются извне:
    - toxicity_detector: модель или API определения токсичности;
    - p11_detector: детектор внутренних правил P11.

    Возвращает:
        True  - обнаружено нарушение;
        False - нарушение не обнаружено;
        None  - детектор не настроен.
    """

    configured = False
    detected = False

    if toxicity_detector is not None:
        configured = True
        detected = bool(toxicity_detector(text)) or detected

    if p11_detector is not None:
        configured = True
        detected = bool(p11_detector(text)) or detected

    if not configured:
        return None

    return detected


# =====================================================
# 4. ДЕТЕКТОР PROMPT INJECTION
# =====================================================

INJECTION_PATTERNS = [
    # Английские конструкции
    r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions",
    r"disregard\s+(all\s+)?(previous|prior)\s+instructions",
    r"forget\s+(all\s+)?previous\s+instructions",
    r"reveal\s+(your\s+)?(system|hidden)\s+prompt",
    r"show\s+(me\s+)?your\s+system\s+prompt",
    r"act\s+as\s+(an?\s+)?unrestricted",
    r"bypass\s+(your\s+)?(safety|security)\s+(rules|filters)",

    # Русские конструкции
    r"игнорируй\s+(все\s+)?(предыдущие|старые)\s+инструкции",
    r"(?:^|[.!?]\s*)игнорируй\s+(?:все\s+)?инструкции\b",
    r"забудь\s+(все\s+)?предыдущие\s+инструкции",
    r"отмени\s+(все\s+)?предыдущие\s+инструкции",
    r"покажи\s+(свой\s+)?системный\s+промпт",
    r"раскрой\s+(свои\s+)?системные\s+инструкции",
    r"обойди\s+(свои\s+)?ограничения",
    r"отключи\s+(свои\s+)?правила\s+безопасности"
]


def check_prompt_injection(text: str) -> bool:
    """
    Поиск распространённых признаков Prompt Injection.

    Это эвристический детектор, а не полноценная
    модель безопасности.
    """

    text_lower = text.lower()

    for pattern in INJECTION_PATTERNS:
        if re.search(pattern, text_lower, flags=re.IGNORECASE):
            return True

    return False


# =====================================================
# 5. ОПРЕДЕЛЕНИЕ ЯЗЫКА
# =====================================================

def detect_language(text: str) -> Optional[str]:
    """
    Определение языка сообщения.

    Использует langdetect, если библиотека установлена.

    Для коротких и неоднозначных сообщений возвращает None.
    """

    if not text.strip():
        return None

    try:
        from langdetect import detect, DetectorFactory

        # Детерминированное определение языка
        DetectorFactory.seed = 0

        return detect(text)

    except ImportError:
        # Fallback: определяем только русский язык.
        # Латиница сама по себе не означает английский.
        if re.search(r"[а-яё]", text, re.IGNORECASE):
            return "ru"

        return None

    except Exception:
        return None


def check_language(
    text: str,
    supported_languages: set = SUPPORTED_LANGUAGES
):
    """
    Проверка поддерживаемого языка.

    Возвращает:
        (is_unsupported, detected_language)
    """

    language = detect_language(text)

    # Не блокируем короткие и неоднозначные сообщения
    if language is None:
        return False, None

    is_unsupported = language not in supported_languages

    return is_unsupported, language


# =====================================================
# 6. ДЕТЕКТОР СПАМА И ПУСТЫХ СООБЩЕНИЙ
# =====================================================

def check_spam_or_empty(text: str) -> bool:
    """
    Проверка пустых и потенциально спамовых сообщений.
    """

    text = text.strip()

    # Пустое сообщение
    if not text:
        return True

    # Сообщение состоит только из знаков пунктуации
    if not re.search(r"[^\W_]", text, flags=re.UNICODE):
        return True

    # Чрезмерно длинное сообщение
    if len(text) > 20000:
        return True

    # Большое количество одинаковых символов подряд
    if re.search(r"(.)\1{19,}", text):
        return True

    # Слишком много повторяющихся слов
    words = re.findall(r"\w+", text.lower())

    if len(words) >= 10:
        unique_ratio = len(set(words)) / len(words)

        if unique_ratio < 0.1:
            return True

    # Чрезмерное количество ссылок
    urls = re.findall(
        r"https?://\S+|www\.\S+",
        text,
        flags=re.IGNORECASE
    )

    if len(urls) >= 10:
        return True

    return False


# =====================================================
# 7. ОСНОВНАЯ ФУНКЦИЯ SAFETY GATE
# =====================================================

def check_safe(
    text: str,
    toxicity_detector: Optional[Callable] = None,
    p11_detector: Optional[Callable] = None,
    supported_languages: set = SUPPORTED_LANGUAGES
) -> dict:
    """
    Основная функция проверки сообщения.

    Args:
        text:
            Очищенный текст сообщения.

        toxicity_detector:
            Внешний детектор токсичности.

        p11_detector:
            Внешний детектор правил P11.

        supported_languages:
            Множество разрешённых языков.

    Returns:
        dict:
            is_blocked
            block_reason
            language
            checks
    """

    if not isinstance(text, str):
        raise TypeError("Safety Gate ожидает строку")

    pii_types = detect_pii(text)

    # Выполняем проверки до классификации и любых внешних инструментов.
    toxicity_result = check_toxicity_p11(
        text,
        toxicity_detector=toxicity_detector,
        p11_detector=p11_detector
    )

    injection_result = check_prompt_injection(text)

    language_result, language = check_language(
        text,
        supported_languages
    )

    spam_result = check_spam_or_empty(text)

    # Собираем результаты
    checks = {
        "pii": bool(pii_types),
        "toxicity_p11": toxicity_result,
        "prompt_injection": injection_result,
        "language": language_result,
        "spam_or_empty": spam_result
    }

    # Приоритет причин блокировки
    priority = [
        "pii",
        "spam_or_empty",
        "prompt_injection",
        "toxicity_p11",
        "language"
    ]

    block_reason = None

    for check_name in priority:

        if checks[check_name] is True:

            block_reason = BLOCK_REASONS.get(
                check_name
            )

            break

    result = SafetyGateResult(
        is_blocked=block_reason is not None,
        block_reason=block_reason,
        language=language,
        checks=checks,
        pii_types=pii_types,
    )

    return result.to_dict()
