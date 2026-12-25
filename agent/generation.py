"""Public reply generation and source verification."""

from dataclasses import dataclass
import re

from agent.deepseek import DeepSeekGateway
from agent.public_guides import guide_for, has_only_guide_context
from agent.retrieval import Hit, Passage, needs_nonpublic_information, outside_public_faq
from app.pipeline.contract import AgentRequest, Reply, Usage
from routing.routing_policy import is_information_question


MIN_ANSWER_SIMILARITY = 0.40
_FOLLOWUP_QUESTION = re.compile(
    r"\b(?:и|а также|заодно)\s+(?:как|где|куда|когда|сколько|можно ли|"
    r"вернит\w*|закрой\w*|оформ\w*|разблокир\w*|измен\w*|проверь\w*)\b|"
    r"(?:^|[.!?;]\s*|,\s*)\b(?:ещ[её]|плюс|кроме того|заодно|отдельно)\s+"
    r"(?!раз\b)(?:нуж\w*|хочу|прошу|можно|как|где|когда|сколько|\w+те)\b",
    re.I,
)
_AFTER_QUESTION = re.compile(
    r"\?[!.\s]*(?!(?:(?:мне |это )?(?:нужно |нужна |надо )?для (?:работы|уч[её]бы|отч[её]та|бухгалтерии)"
    r"[.! ,]*)?(?:(?:заранее )?(?:спасибо|благодарю)[.! ]*)?$)\S", re.I,
)
_STRUCTURED_GUIDES = {"loan_catalog", "balance_navigation"}
_PRIVATE_LOOKUP = re.compile(
    r"\b(?:чуж\w+|другого человека|(?:моей|мою|моих|своей|свою)\s+заявк\w*)\b"
    r"|\b(?:точн\w*|текущ\w*|фактическ\w*)\s+(?:ставк\w*|сумм\w*|остат\w*|дат[ауые]|лимит\w*)\b"
    r"|\b(?:проверьте|посмотрите|найдите|разыщите)\b[^.!?;]{0,65}"
    r"\b(?:мой|мою|мо[её]м|моего|моей|вчерашн\w*|внутри банк\w*|по журнал\w*)\b"
    r"|\b(?:мне одобр\w*|мне уже начисл\w*|сколько (?:бонус\w*\s+)?я уже|"
    r"какой у меня (?:остат\w*|баланс|лимит\w*)|сколько (?:у меня|денег у меня))\b"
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
    if (outside_public_faq(question, subcategory) or after_question
            or (_FOLLOWUP_QUESTION.search(question) and guide != "history_export")):
        return []
    return [hit for hit in hits if hit.passage.answer_topic == subcategory
            and hit.passage.guide == guide
            and (hit.matches_answer_intent or hit.similarity >= MIN_ANSWER_SIMILARITY)]


def answer_faq(
    question: str, evidence: list[Hit], gateway: DeepSeekGateway | None = None, *, context: AgentRequest | None = None,
) -> tuple[Reply | None, Usage]:
    guide = evidence[0].passage.guide if evidence else None
    if gateway is not None and not (guide in _STRUCTURED_GUIDES and len(evidence) == 1):
        return answer_from_public_knowledge(question, [hit.passage for hit in evidence], gateway, context=context)
    draft = generate_answer(question, evidence)
    if draft is None:
        return None, Usage()
    verified = next((hit.passage for hit in evidence
                     if draft.source == hit.passage.source and draft.text == hit.passage.text), None)
    if verified is None:
        return None, Usage()
    return Reply(text=draft.text, sources=[verified.source, *verified.related_sources], grounding=1.0), Usage()


def check_grounded_reply(
    question: str, hits: list[Hit], subcategory: str, gateway: DeepSeekGateway | None = None,
) -> tuple[Reply | None, Usage]:
    return answer_faq(question, faq_evidence(question, hits, subcategory), gateway)


def eligible_public_question(question: str, topic: str | None, *, first_line: bool = False) -> bool:
    text = question.casefold().replace("ё", "е")
    return (first_line or is_information_question(text)) and not (
        _PRIVATE_LOOKUP.search(text) or needs_nonpublic_information(text, topic)
    )


def answer_from_public_knowledge(
    question: str, passages: list[Passage], gateway: DeepSeekGateway, *, context: AgentRequest | None = None,
) -> tuple[Reply | None, Usage]:
    draft, usage = gateway.compose(question, [passage.text for passage in passages], context=context)
    if draft is None:
        return None, usage
    selected = [passages[index] for index in draft.passage_ids]
    verified, verification_usage = gateway.verify(
        question, draft.text, [passage.text for passage in selected], context=context,
    )
    usage = Usage(
        tokens_in=usage.tokens_in + verification_usage.tokens_in,
        tokens_out=usage.tokens_out + verification_usage.tokens_out,
        cost_usd=usage.cost_usd + verification_usage.cost_usd,
    )
    if not verified:
        return None, usage
    sources = list(dict.fromkeys(source for passage in selected for source in (passage.source, *passage.related_sources)))
    return Reply(text=draft.text, sources=sources, grounding=1.0), usage


def verified_reply(question: str, hits: list[Hit], subcategory: str) -> Reply | None:
    return check_grounded_reply(question, hits, subcategory)[0]


def draft_for_operator(grounded: Reply | None, topic="", reason="") -> Reply:
    if grounded:
        return grounded
    if reason == "suspected_fraud":
        text = "Вы сейчас сохраняете доступ к карте и приложению? Уточните, какую операцию вы не узнаёте. Не присылайте коды и реквизиты."
    elif "transfer" in topic or "refund" in topic:
        text = "Уточните, пожалуйста, вид операции и какой статус вы видите в истории. Это поможет определить следующий шаг."
    elif "loan" in topic or "deposit" in topic:
        text = "Подскажите название продукта и какой пункт условий вы хотите проверить. Номер договора присылать не нужно."
    elif "card" in topic:
        text = "Уточните, пожалуйста, речь о дебетовой или кредитной карте и что отображается в разделе карты?"
    elif reason == "troubleshooting_exhausted" or "login" in topic or "app_" in topic:
        text = "Уточните модель устройства, версию ОС и на каком шаге возникает ошибка. Какой текст вы видите на экране?"
    else:
        text = "Подскажите, какой результат вы ожидали и что видите сейчас? Опишите ситуацию без паролей, кодов и полных реквизитов."
    return Reply(text=text, grounding=0.0)
