"""Generation adapter and verification for an extractive reply."""

from dataclasses import dataclass
import re

from agent.deepseek import DeepSeekGateway
from agent.public_guides import guide_for, has_only_guide_context
from agent.retrieval import Hit, Passage, needs_nonpublic_information, outside_public_faq
from app.pipeline.contract import Reply, Usage


MIN_ANSWER_SIMILARITY = 0.40
_FOLLOWUP_QUESTION = re.compile(
    r"\b(?:и|а также|заодно)\s+(?:как|где|куда|когда|сколько|можно ли|"
    r"вернит\w*|закрой\w*|оформ\w*|разблокир\w*|измен\w*|проверь\w*)\b|"
    r"(?:^|[.!?;]\s*|,\s*)\b(?:ещ[её]|плюс|кроме того|заодно|отдельно)\b",
    re.I,
)
_AFTER_QUESTION = re.compile(r"\?\s*(?!(?:спасибо|благодарю)[.! ]*$)\w", re.I)
_HANDOFF_DRAFT = "Здравствуйте! Специалист проверит детали обращения и сообщит результат в этом чате."
_STRUCTURED_GUIDES = {"loan_catalog", "balance_navigation"}
_PUBLIC_QUESTION = re.compile(
    r"\b(?:как|где|когда|како\w*|какие|сколько|что|можно ли|нужно ли|есть ли|расскажите|объясните|подскажите)\b"
)
_PERSONAL_CONTEXT = re.compile(
    r"\b(?:у меня|для меня|сколько я|мой|моя|мою|моего|моей|моем|моему|своему|"
    r"мне (?:одобр\w*|дадут|даст|выдадут|выдаст|доступ\w*)|по моей заявке|чуж\w*)\b"
)


@dataclass(frozen=True)
class Draft:
    text: str
    source: str


def generate_answer(question: str, evidence: list[Hit]) -> Draft | None:
    """Local stub for a future LLM adapter that receives the question and evidence."""
    if not evidence:
        return None
    passage = evidence[0].passage
    return Draft(text=passage.text, source=passage.source)


def faq_evidence(question: str, hits: list[Hit], subcategory: str) -> list[Hit]:
    guide = guide_for(question, subcategory)
    after_question = _AFTER_QUESTION.search(question) and not has_only_guide_context(question, guide)
    if outside_public_faq(question, subcategory) or after_question or _FOLLOWUP_QUESTION.search(question):
        return []
    return [hit for hit in hits if hit.passage.answer_topic == subcategory
            and hit.passage.guide == guide
            and (hit.matches_answer_intent or hit.similarity >= MIN_ANSWER_SIMILARITY)]


def answer_faq(question: str, evidence: list[Hit], gateway: DeepSeekGateway | None = None) -> tuple[Reply | None, Usage]:
    usage = Usage()
    guide = evidence[0].passage.guide if evidence else None
    if gateway is None or (guide in _STRUCTURED_GUIDES and len(evidence) == 1):
        draft = generate_answer(question, evidence)
    else:
        index, usage = gateway.select(question, [hit.passage.text for hit in evidence])
        if index is None:
            return None, usage
        passage = evidence[index].passage
        draft = Draft(passage.text, passage.source)
    if draft is None:
        return None, usage
    verified = next((hit.passage for hit in evidence
                     if draft.source == hit.passage.source and draft.text == hit.passage.text), None)
    if verified is None:
        return None, usage
    return Reply(text=draft.text, sources=[verified.source, *verified.related_sources], grounding=1.0), usage


def check_grounded_reply(
    question: str, hits: list[Hit], subcategory: str, gateway: DeepSeekGateway | None = None,
) -> tuple[Reply | None, Usage]:
    return answer_faq(question, faq_evidence(question, hits, subcategory), gateway)


def eligible_public_question(question: str, topic: str | None) -> bool:
    text = question.casefold().replace("ё", "е")
    return bool(_PUBLIC_QUESTION.search(text) and not (
        _PERSONAL_CONTEXT.search(text) or _AFTER_QUESTION.search(text)
        or _FOLLOWUP_QUESTION.search(text) or outside_public_faq(text)
        or needs_nonpublic_information(text, topic)
    ))


def answer_from_public_knowledge(
    question: str, passages: list[Passage], gateway: DeepSeekGateway,
) -> tuple[Reply | None, Usage]:
    if not passages:
        return None, Usage()
    indices, usage = gateway.select_public(question, [passage.text for passage in passages])
    if not indices:
        return None, usage
    selected = [passages[index] for index in indices]
    text = "\n\n".join(passage.text for passage in selected)
    if len(text) > 4000:
        return None, usage
    verified, verification_usage = gateway.verify_public(question, [passage.text for passage in selected])
    usage = Usage(
        tokens_in=usage.tokens_in + verification_usage.tokens_in,
        tokens_out=usage.tokens_out + verification_usage.tokens_out,
        cost_usd=usage.cost_usd + verification_usage.cost_usd,
    )
    if not verified:
        return None, usage
    sources = list(dict.fromkeys(source for passage in selected for source in (passage.source, *passage.related_sources)))
    return Reply(text=text, sources=sources, grounding=1.0), usage


def verified_reply(question: str, hits: list[Hit], subcategory: str) -> Reply | None:
    return check_grounded_reply(question, hits, subcategory)[0]


def draft_for_operator(grounded: Reply | None) -> Reply:
    """Provide an editable handoff draft without inventing account or operation status."""
    return grounded or Reply(text=_HANDOFF_DRAFT, grounding=0.0)
