
import re
import html
import unicodedata


def normalize_unicode(text: str) -> str:
    """
    Приведение Unicode-символов к единому представлению.
    Например, совместимые Unicode-символы приводятся к стандартному виду.
    """
    return unicodedata.normalize("NFKC", text)


def decode_html_entities(text: str) -> str:
    """
    Преобразование HTML-сущностей в обычные символы.
    Например: &amp; -> &
    """
    return html.unescape(text)


def remove_html_tags(text: str) -> str:
    """
    Удаление HTML-тегов с сохранением текста внутри них.
    """
    text = re.sub(r"<[^>]*>", " ", text)
    return text


def remove_control_characters(text: str) -> str:
    """
    Удаление управляющих и невидимых символов.
    Сохраняем обычные пробелы, табуляцию и переносы строк.
    """
    result = []

    for char in text:
        category = unicodedata.category(char)

        if category in ("Cc", "Cf", "Cs"):
            if char in ("\n", "\t", "\r"):
                result.append(" ")
            continue

        result.append(char)

    return "".join(result)


def normalize_whitespace(text: str) -> str:
    """
    Удаление лишних пробелов, табуляций и переносов строк.
    """
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def normalize_repeated_characters(text: str) -> str:
    """
    Уменьшение чрезмерных повторений символов.

    Например:
    Привееееет!!!!! -> Привет!!

    Ограничение повторений до двух символов.
    """
    text = re.sub(r"(.)\1{2,}", r"\1\1", text)
    return text


def clean_text(text: str, *, collapse_repeats: bool = True) -> str:
    """
    Основная функция предобработки текста.

    Принимает:
        text: исходное сообщение пользователя.

    Возвращает:
        str: очищенный текст.
    """

    if not isinstance(text, str):
        raise TypeError("Ожидается строка")

    # 1. Unicode-нормализация
    text = normalize_unicode(text)

    # 2. Декодирование HTML-сущностей
    text = decode_html_entities(text)

    # 3. Удаление HTML-тегов
    text = remove_html_tags(text)

    # 4. Удаление невидимых символов
    text = remove_control_characters(text)

    # 5. Нормализация повторяющихся символов
    if collapse_repeats:
        text = normalize_repeated_characters(text)

    # 6. Удаление лишних пробелов
    text = normalize_whitespace(text)

    return text
