"""Generation adapter and verification for an extractive reply."""

from dataclasses import dataclass
import re

from agent.deepseek import DeepSeekGateway
from agent.public_guides import guide_for, has_only_guide_context
from agent.retrieval import Hit, outside_public_faq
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


def check_grounded_reply(
    question: str, hits: list[Hit], subcategory: str, gateway: DeepSeekGateway | None = None,
) -> tuple[Reply | None, Usage]:
    usage = Usage()
    guide = guide_for(question, subcategory)
    after_question = _AFTER_QUESTION.search(question) and not has_only_guide_context(question, guide)
    if outside_public_faq(question, subcategory) or after_question or _FOLLOWUP_QUESTION.search(question):
        return None, usage
    evidence = [hit for hit in hits if hit.passage.answer_topic == subcategory
                and hit.passage.guide == guide
                and (hit.matches_answer_intent or hit.similarity >= MIN_ANSWER_SIMILARITY)]
    if gateway is None:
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


def verified_reply(question: str, hits: list[Hit], subcategory: str) -> Reply | None:
    return check_grounded_reply(question, hits, subcategory)[0]


def draft_for_operator(grounded: Reply | None) -> Reply:
    """Provide an editable handoff draft without inventing account or operation status."""
    return grounded or Reply(text=_HANDOFF_DRAFT, grounding=0.0)
