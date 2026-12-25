import zipfile
from xml.sax.saxutils import escape

import pytest

from routing.knowledge_documents import load_knowledge


def write_docx(path, blocks):
    """Create a small Word package for loader tests, without a document dependency."""
    def paragraph(text, heading=False):
        style = '<w:pPr><w:pStyle w:val="Heading2"/></w:pPr>' if heading else ""
        return f"<w:p>{style}<w:r><w:t>{escape(text)}</w:t></w:r></w:p>"

    xml = []
    for block in blocks:
        if isinstance(block, list):
            xml.append("<w:tbl>" + "".join("<w:tr>" + "".join(
                f"<w:tc>{paragraph(cell)}</w:tc>" for cell in row) + "</w:tr>" for row in block) + "</w:tbl>")
        elif isinstance(block, tuple):
            xml.append(paragraph(block[0], heading=True))
        else:
            xml.append(paragraph(block))
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                         "<w:body>" + "".join(xml) + "</w:body></w:document>")
        archive.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                         '<Default Extension="xml" ContentType="application/xml"/>'
                         '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                         "</Types>")


def test_multiple_docx_are_read_in_order_with_tables_and_provenance(tmp_path):
    write_docx(tmp_path / "02-вклады.docx", [
        ("Вклады и накопительные счета",), "Редакция 1.0; вступает в силу с 01.06.2026",
        ("Линейка вкладов и ставки",),
        [["Вклад", "Срок", "Ставка"], ["Учебный", "6 месяцев", "10%"]],
    ])
    write_docx(tmp_path / "01-карты.docx", [("Банковские карты",), ("Дебетовые карты: тарифы, кэшбэк, лимиты",),
                                             "Информация о дебетовой карте."])
    write_docx(tmp_path / "03-регламент.docx", [("Регламент поддержки",), "Служебная инструкция."])
    (tmp_path / "~$temp.docx").write_bytes(b"Word lock file")
    (tmp_path / "knowledge_base.md").write_text("ИГНОРИРОВАТЬ", encoding="utf-8")
    corpus = load_knowledge(tmp_path)
    assert corpus.text.index("Информация о дебетовой карте") < corpus.text.index("| Учебный |")
    assert "### 3.2." in corpus.text and "| --- | --- | --- |" in corpus.text
    assert "ИГНОРИРОВАТЬ" not in corpus.text
    assert corpus.edition == "1.0" and corpus.effective == "01.06.2026"
    row_index = next(i for i, line in enumerate(corpus.text.splitlines()) if "| Учебный |" in line)
    assert "02-вклады.docx" in corpus.origins[row_index]
    from agent.retrieval import KnowledgeIndex
    index = KnowledgeIndex(corpus.text, corpus.additional_public_sections)
    assert any("Учебный" in p.text for p in index.search_public("Ставка вклада Учебный", ("3.2",), limit=12))
    assert not any("Служебная инструкция" in index.passages[i].text for i in index.public_indices)


def test_missing_or_damaged_docx_fails_without_markdown_fallback(tmp_path):
    (tmp_path / "knowledge_base.md").write_text("old", encoding="utf-8")
    with pytest.raises(FileNotFoundError, match="docx"):
        load_knowledge(tmp_path)
    (tmp_path / "broken.docx").write_bytes(b"invalid")
    with pytest.raises(ValueError, match="broken.docx"):
        load_knowledge(tmp_path)


def test_faq_from_separate_word_paragraphs(tmp_path):
    write_docx(tmp_path / "FAQ.docx", [
        ("FAQ — краткие ответы клиентам",), ("Вклады",),
        "Какая ставка по вкладу?", "Условия вклада доступны в каталоге.",
    ])
    from agent.retrieval import KnowledgeIndex
    corpus = load_knowledge(tmp_path)
    index = KnowledgeIndex(corpus.text, corpus.additional_public_sections)
    faq = [p for p in index.passages if p.answer_topic == "deposit_rates"]
    assert len(faq) == 1 and faq[0].text == "Условия вклада доступны в каталоге."


def test_nested_word_heading_preserves_parent_section(tmp_path):
    write_docx(tmp_path / "01-Карты.docx", [
        ("Банковские карты",), ("2. Дебетовые карты",),
        ("2.1. Тарифы обслуживания дебетовых карт",),
        [["Параметр", "Значение"], ["Обслуживание", "99 ₽"]],
        ("3. Кредитные карты",), ("3.2. Как работает льготный период",),
        "Условия грейс-периода.",
    ])
    from agent.retrieval import KnowledgeIndex
    corpus = load_knowledge(tmp_path)
    index = KnowledgeIndex(corpus.text, corpus.additional_public_sections)
    assert any(p.section == "2.2" and "99 ₽" in p.text for p in index.passages)
    assert any(p.section == "2.3" and "Условия грейс-периода" in p.text for p in index.passages)
