"""Read a deterministic, in-memory knowledge corpus from local Word documents."""
from dataclasses import dataclass
from datetime import datetime
from difflib import SequenceMatcher
from functools import lru_cache
import hashlib
import os
from pathlib import Path
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile, BadZipFile


SOURCE_DIR = Path(__file__).resolve().parents[1] / "source"
SOURCE_ID = "source/knowledge"
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_NUMBERED = re.compile(r"^(\d+(?:\.\d+)*)(?:[.)])?\s+(.+)$")
_TITLES = {
    "2": "Банковские карты", "2.1": "Общие положения и категории карт",
    "2.2": "Дебетовые карты: тарифы, кэшбэк, лимиты", "2.3": "Кредитные карты: условия и льготный период",
    "2.4": "Блокировка, перевыпуск и закрытие карты", "2.5": "Безопасность использования карт",
    "2.6": "Дополнительные и виртуальные карты", "2.7": "Операции за рубежом и конвертация валют",
    "2.8": "Словарь терминов (карты)",
    "3": "Вклады и накопительные счета", "3.1": "Общие условия и страхование",
    "3.2": "Линейка вкладов и ставки", "3.3": "Начисление и выплата процентов",
    "3.4": "Пополнение, частичное снятие, неснижаемый остаток", "3.5": "Досрочное расторжение вклада",
    "3.6": "Окончание срока и пролонгация", "3.7": "Накопительный счёт",
    "3.8": "Налогообложение процентного дохода", "3.9": "Пример расчёта дохода (учебный)",
    "4": "Кредитование физических лиц", "4.1": "Кредитные продукты и ставки",
    "4.2": "Требования к заёмщику и документы", "4.3": "Погашение кредита",
    "4.4": "Программы поддержки заёмщиков", "4.5": "Просрочка и её последствия", "4.6": "Страхование",
    "4.7": "Показатель долговой нагрузки (ПДН)", "4.8": "Рефинансирование",
    "4.9": "Пример расчёта платежа (учебный)", "4.10": "Права заёмщика",
    "5": "Переводы и платежи", "5.1": "Виды переводов", "5.2": "Тарифы и лимиты",
    "5.3": "Статусы и сроки переводов", "5.4": "Возврат и розыск перевода", "5.5": "Безопасность переводов",
    "5.6": "Автоплатежи и шаблоны", "5.7": "Оплата по QR-коду (СБП)", "5.8": "Валютные переводы (общие условия)",
    "6": "Инструкция по работе с демонстрационным сайтом", "6.1": "Сервисы демосайта и навигация",
    "6.2": "Доступ и вход", "6.3": "Безопасность ДБО", "6.4": "Частые проблемы и их решение",
    "6.5": "Возможности и пошаговые действия на демосайте", "6.6": "Уведомления и подписки",
    "6.7": "Технические требования и доступность", "6.8": "Чат поддержки и история обращений",
    "7": "Обращения, претензии и спорные операции (регламент поддержки)",
    "7.1": "Назначение и каналы приёма обращений", "7.2": "Общий порядок обработки обращений",
    "7.3": "Спорные операции и оспаривание (chargeback)", "7.4": "Мошенничество: порядок действий",
    "7.5": "Тон общения (tone of voice)", "7.6": "Уровни поддержки и эскалация",
    "7.7": "Целевые показатели (SLA)", "7.8": "Шаблоны ответов (примеры формулировок)",
    "8": "FAQ — краткие ответы клиентам",
}
_INTERNAL = re.compile(r"регламент|внутренн\w*\s+(?:инструкц|документ|порядок)|для сотрудников|служебн\w*|\bsla\b", re.I)


@dataclass(frozen=True)
class KnowledgeDocument:
    text: str
    origins: tuple[str, ...]
    version: str
    edition: str | None
    effective: str | None
    additional_public_sections: frozenset[str]


def _text(element):
    return "".join((node.text or "") if node.tag == W + "t" else " "
                   for node in element.iter() if node.tag in (W + "t", W + "tab", W + "br")).strip()


def _body_blocks(element):
    for child in element:
        if child.tag in (W + "p", W + "tbl"):
            yield child
        elif child.tag in (W + "sdt", W + "sdtContent", W + "customXml"):
            yield from _body_blocks(child)


def _normalized(text):
    return re.sub(r"[^\w]+", " ", text.casefold().replace("ё", "е")).strip()


def _domain(text):
    text = _normalized(text)
    if _INTERNAL.search(text) or re.search(r"претензи|спорные операции|chargeback", text):
        return "7"
    for domain, pattern in (
        ("8", r"\bfaq\b|часто задаваем|краткие ответы"),
        ("6", r"демосайт|демонстрационн|дбо|интернет банк|мобильн\w+ приложени"),
        ("3", r"вклад|депозит|накопительн"),
        ("4", r"кредитован|кредит\w* физическ|кредитн\w* продукт|\bкредиты?\b"),
        ("5", r"перевод|платеж"),
        ("2", r"карт"),
    ):
        if re.search(pattern, text):
            return domain
    return None


def _blocks(path):
    try:
        with ZipFile(path) as archive:
            root = ET.fromstring(archive.read("word/document.xml"))
            styles = {}
            if "word/styles.xml" in archive.namelist():
                for style in ET.fromstring(archive.read("word/styles.xml")).iter(W + "style"):
                    name = style.find(W + "name")
                    outline = style.find(f"{W}pPr/{W}outlineLvl")
                    styles[style.get(W + "styleId")] = (
                        name.get(W + "val", "") if name is not None else "", outline is not None)
            body = root.find(W + "body")
            if body is None:
                raise ValueError("Отсутствует тело документа")
            for number, block in enumerate(_body_blocks(body), 1):
                if block.tag == W + "p":
                    text = _text(block)
                    if not text:
                        continue
                    style = block.find(f"{W}pPr/{W}pStyle")
                    style_id = style.get(W + "val", "") if style is not None else ""
                    style_name, outline = styles.get(style_id, ("", False))
                    heading = outline or bool(re.search(r"heading|заголовок|\btitle\b|\bназвание\b", style_id + " " + style_name, re.I))
                    heading = heading or block.find(f"{W}pPr/{W}outlineLvl") is not None
                    bullet = block.find(f"{W}pPr/{W}numPr") is not None or "list" in style_name.casefold()
                    yield "paragraph", text, heading, bullet, f"{path.name}, абзац {number}"
                elif block.tag == W + "tbl":
                    rows = []
                    for row in block.findall(W + "tr"):
                        cells = []
                        for cell in row.findall(W + "tc"):
                            cells.append(" ".join(_text(p) for p in cell.findall(W + "p")).replace("|", "¦"))
                        if cells:
                            rows.append(cells)
                    if rows:
                        yield "table", rows, False, False, f"{path.name}, таблица {number}"
    except (OSError, KeyError, BadZipFile, ET.ParseError) as exc:
        raise ValueError(f"Не удалось прочитать DOCX {path.name}") from exc


def _section_for(text, heading, domain):
    match = _NUMBERED.match(text)
    title = match[2] if match else text
    normalized = _normalized(title)
    if domain == "4" and normalized == "кредитные продукты":
        return "4.1", title
    exact = [key for key, value in _TITLES.items() if _normalized(value) == normalized
             and (not domain or key.split(".")[0] == domain)]
    if exact:
        return exact[0], title
    if not heading:
        return None, title
    candidates = [(SequenceMatcher(None, normalized, _normalized(value)).ratio(), key)
                  for key, value in _TITLES.items() if not domain or key.split(".")[0] == domain]
    score, key = max(candidates, default=(0, ""))
    if score >= .81:
        return key, title
    if match and domain:
        numeric = match[1].split(".")
        key = domain + "." + numeric[-1]
        if key in _TITLES:
            return key, title
    if heading and domain and _domain(title) == domain and "." not in (match[1] if match else ""):
        return domain, title
    return None, title


@lru_cache(maxsize=4)
def _load(directory, signature):
    collected = []
    editions, dates = set(), set()
    for name, _, _ in signature:
        blocks = list(_blocks(directory / name))
        if not blocks:
            raise ValueError(f"Пустой документ базы знаний: {name}")
        text = "\n".join(b[1] for b in blocks if b[0] == "paragraph")
        with ZipFile(directory / name) as archive:
            for entry in archive.namelist():
                if re.fullmatch(r"word/(?:header|footer)\d+\.xml", entry):
                    text += "\n" + _text(ET.fromstring(archive.read(entry)))
        editions.update(re.findall(r"редакция\s*[:№]?\s*(\d+(?:\.\d+)*)", text, re.I))
        for value in re.findall(r"(?:вступает в силу(?:\s+с)?|дата вступления в силу|действует с)\s*:?\s*(\d{2}\.\d{2}\.\d{4})", text, re.I):
            try:
                datetime.strptime(value, "%d.%m.%Y")
                dates.add(value)
            except ValueError:
                pass
        collected.append((name, blocks))
    edition = next(iter(editions)) if len(editions) == 1 else None
    effective = next(iter(dates)) if len(dates) == 1 else None
    lines, origins = [], []
    extra_public = set()
    synthetic = 0

    def add(text, origin="Служебное представление корпуса"):
        lines.append(text)
        origins.append(origin)

    add("# База знаний банка")
    if edition:
        add(f"- Редакция {edition};")
    if effective:
        add(f"- вступает в силу с {effective};")
    add("")
    for name, blocks in collected:
        headings = " ".join(b[1] for b in blocks[:4] if b[0] == "paragraph")
        domain = _domain(name + " " + headings)
        internal = domain == "7" or bool(_INTERNAL.search(name + " " + headings))
        synthetic += 1
        section = domain or f"9.{synthetic}"
        if not internal:
            extra_public.add(section)
        add(f"## {section}. {name}", name)
        add("")
        position = 0
        while position < len(blocks):
            kind, value, heading, bullet, origin = blocks[position]
            position += 1
            if kind == "table":
                width = max(map(len, value))
                for index, row in enumerate(value):
                    add("| " + " | ".join(row + [""] * (width - len(row))) + " |", f"{origin}, строка {index + 1}")
                    if index == 0:
                        add("| " + " | ".join(["---"] * width) + " |", origin)
                add("", origin)
                continue
            numbered = _NUMBERED.match(value)
            if heading and numbered and "." in numbered[1] and domain and section != domain:
                # Word documents restart numbering in each file. A Heading2 like
                # 2.1 belongs to the preceding top-level section, not 2.1 of the corpus.
                title = numbered[2]
                if domain == "4" and section in {"4.1", "4.2"} and re.search(r"за[её]мщик|документ", title, re.I):
                    if section != "4.2":
                        section = "4.2"
                        add(f"### 4.2. {title}", origin)
                    else:
                        add(f"**{title}**", origin)
                else:
                    add(f"**{title}**", origin)
                add("", origin)
                continue
            key, title = _section_for(value, heading, domain)
            if internal and key and key.split(".")[0] != "7":
                key = None
            if key:
                section = key
                domain = key.split(".")[0]
                if key in {"2", "3", "4", "5", "6"} and not internal:
                    extra_public.add(key)
                add(f"{'###' if '.' in key else '##'} {key}. {title}", origin)
            elif section == "8" and value.endswith("?") and position < len(blocks):
                next_kind, answer, next_heading, _, next_origin = blocks[position]
                if next_kind == "paragraph" and not next_heading and not answer.endswith("?"):
                    add(f"- {value.lstrip('- •')} — {answer}", f"{origin}; {next_origin}")
                    position += 1
                else:
                    add(value, origin)
            elif domain == "8" and heading:
                section = "8"
                add(f"**{value}**", origin)
            elif heading:
                synthetic += 1
                section = f"9.{synthetic}"
                if not internal and domain != "7" and not _INTERNAL.search(value):
                    extra_public.add(section)
                add(f"### {section}. {value}", origin)
            else:
                prefix = "- " if (bullet or section == "8" and " — " in value) and not value.startswith(("- ", "• ")) else ""
                rendered = "- " + value[2:] if value.startswith("• ") else prefix + value
                add(rendered, origin)
                if rendered.startswith("- ") and position < len(blocks):
                    next_kind, next_value, next_heading, next_bullet, _ = blocks[position]
                    if next_kind == "paragraph" and not next_heading and (next_bullet or next_value.startswith(("- ", "• "))):
                        continue
            add("", origin)
        add("---", name)
    text = "\n".join(lines) + "\n"
    version = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return KnowledgeDocument(text, tuple(origins), version, edition, effective, frozenset(extra_public))


def load_knowledge(directory=None):
    directory = Path(directory or os.getenv("KNOWLEDGE_BASE_PATH") or SOURCE_DIR).resolve()
    if not directory.is_dir():
        raise FileNotFoundError(f"Папка базы знаний не найдена: {directory}")
    paths = sorted((p for p in directory.iterdir() if p.is_file() and p.suffix.lower() == ".docx"
                    and not p.name.startswith("~$")), key=lambda p: (p.name.casefold(), p.name))
    if not paths:
        raise FileNotFoundError(f"Поместите файлы .docx в {directory}")
    signature = tuple((path.name, path.stat().st_mtime_ns, path.stat().st_size) for path in paths)
    return _load(directory, signature)
