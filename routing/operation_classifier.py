"""Learned distinction between a procedure question and an execution request."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import joblib
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import FeatureUnion, make_pipeline
from threadpoolctl import threadpool_limits

try:
    from .intent_training import operation_forms, training_examples
except ImportError:
    from intent_training import operation_forms, training_examples

INTENT_FILENAME = "operation_intent.pkl"
INTENT_PATH = Path(__file__).resolve().parent / "models" / INTENT_FILENAME
PROCEDURE_THRESHOLD = 0.65
EXECUTE_THRESHOLD = 0.60
UNCERTAIN_EXECUTE = 0.44

# Evaluate both the whole message and independent clauses. This separates an
# appended instruction from an earlier question without splitting decimals.
_CLAUSE_BOUNDARY = re.compile(
    r"[!?;\n]+\s*|(?<!\d)\.\s+|,\s+(?:и\s+)?(?:затем\s+|потом\s+|также\s+)|,\s+и\s+"
    r"|\s+и\s+(?=(?:можно\s+ли|как\s+мне|что\s+мне|какие\s+документы)\b)",
    re.I,
)
_SUBCLAUSE_BOUNDARY = re.compile(r"(?<!\d),\s+|,\s+(?!\d)")
_DEPENDENT_START = re.compile(r"^\s*(?:чтобы|что|если|когда|поскольку|потому что|so that|if|when|because)\b", re.I)
_FORMS = operation_forms()
_READ_ONLY_VERBS = r"проверить|уточнить|разобраться|разыскать|найти|сообщить|объяснить|посмотреть|описать|пояснить"
_INFORMATION_FRAME = re.compile(
    r"(?:^|[.!?]\s*)(?:(?:подскажите|объясните|пожалуйста)[,:]?\s+)?"
    r"(?:где|куда|кому|почему|сколько|от чего|по какой причине|какие|какой|какая|какую|каков\w*|"
    r"как\s+(?:мне|проверить|узнать|найти|оформить|посмотреть|сделать|подать|поступ\w*|работа\w*)|"
    r"что (?:означает|происходит|нужно)|обязательно ли|безопасно ли|выдаете ли|выдаете|"
    r"начнется ли|продлева\w+ ли|есть (?:ли\s+)?(?:комисси\w*|плат\w*))\b"
    r"|(?:^|[.!?]\s*)(?:можете|можете ли вы|могли бы вы)\s+перечислить\s+(?:услови\w*|тариф\w*|правил\w*|вариант\w*)\b"
    r"|\b(?:государство|страховщик)\s+(?:возместит|выплатит)\b[^.!?]*\?"
    r"|(?:^|[.!?]\s*)если\b[^.!?;]{0,85},\s*(?:будет|будут|действу\w*|начисл\w*|сохран\w*)\b[^.!?;]*\?", re.I,
)
_READ_ONLY_REQUEST = re.compile(
    rf"(?:^|[.!?;]\s*)(?:(?:прошу|попросил бы|помогите|можете)\s+(?:{_READ_ONLY_VERBS})|"
    r"проверьте|уточните|разыщите|найдите|сообщите|объясните|посмотрите)\b", re.I,
)
_ACTION_REQUEST = re.compile(
    rf"\bпрошу\s+(?!(?:{_READ_ONLY_VERBS})\b)"
    r"|\b(?:требую|поручаю|сделайте|выполните|проведите|перевыпустите|оплатите|"
    r"оформите|снимите|поставьте|отключите|включите|уберите)\b"
    r"|\b(?:и|затем|потом|после этого|заодно)\s+(?:сразу\s+)?"
    r"(?:вернуть|перевести|перечислить|отменить|закрыть|заблокировать|разблокировать|изменить|оплатить|отключить)\b"
    r"|\b(?:хочу|нужно|жду)\b[^.!?]{0,20}\bчтобы\s+(?:вы|банк)\b"
    r"|\b(?:можете|сможете|могли бы)\b[^.!?]{0,24}\b(?:возврат\w*|верну\w*|закры\w*|закро\w*|переве\w*|отмен\w*|разблок\w*|(?:за)?блокир\w*|оплат\w*|откр\w*|отключ\w*)\b"
    r"|\bможно\s+(?:ли\s+)?(?:вернуть|перечислить|зачислить|возместить)\s+мне\b", re.I,
)
_ACTION_SPEAKER = re.compile(r"\bвы(?:\s+бы)?\s+\w+те\b", re.I)


def _normalize(text: str) -> str:
    text = re.sub(r"\d+(?:[ .,*:/-]+\d+)*", "amount", text.casefold().replace("ё", "е"))

    def add_form(match: re.Match) -> str:
        word = match[0]
        tag = _FORMS.get(word)
        return f"{word} {tag}" if tag else word

    return re.sub(r"\b[а-я]+\b", add_form, text)


def train_operation_classifier():
    examples = list(training_examples())
    model = make_pipeline(
        FeatureUnion([
            ("words", TfidfVectorizer(ngram_range=(1, 3), token_pattern=r"(?u)\b\w+\b")),
            ("chars", TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5))),
        ]),
        LogisticRegression(C=12, class_weight="balanced", max_iter=600, random_state=42),
    )
    with threadpool_limits(limits=1):
        model.fit([_normalize(text) for text, _ in examples], [label for _, label in examples])
    return model


@lru_cache(maxsize=1)
def load_operation_classifier():
    return joblib.load(INTENT_PATH)


@dataclass(frozen=True)
class OperationPrediction:
    label: str
    confidence: float


def predict_operation(text: str, model=None) -> OperationPrediction:
    if model is None:
        model = load_operation_classifier()
    clauses = [clause for clause in _CLAUSE_BOUNDARY.split(text) if len(clause.split()) >= 2]
    # A condition, purpose, or reported statement has no independent speaker.
    # Keep it in its full clause instead of treating it as a separate command.
    fragments = [fragment for clause in clauses for fragment in _SUBCLAUSE_BOUNDARY.split(clause)
                 if len(fragment.split()) >= 3 and not _DEPENDENT_START.match(fragment)]
    samples = dict.fromkeys([text, *clauses, *fragments])
    classes = list(model.classes_)
    probabilities = model.predict_proba([_normalize(sample) for sample in samples])
    execute = max(probabilities[:, classes.index("execute")])
    procedure = max(probabilities[:, classes.index("procedure")])
    other = probabilities[0, classes.index("other")]
    normalized = text.casefold().replace("ё", "е")
    if (execute >= UNCERTAIN_EXECUTE and not _ACTION_REQUEST.search(normalized)
            and not _ACTION_SPEAKER.search(normalized)
            and not any(_FORMS.get(word) == "opimp" for word in re.findall(r"\b[а-я]+\b", normalized))):
        if _INFORMATION_FRAME.search(normalized):
            return OperationPrediction("procedure", float(procedure))
        if _READ_ONLY_REQUEST.search(normalized):
            return OperationPrediction("other", float(other))
    if execute >= EXECUTE_THRESHOLD:
        return OperationPrediction("execute", float(execute))
    if execute >= UNCERTAIN_EXECUTE:
        return OperationPrediction("uncertain", float(execute))
    if procedure >= PROCEDURE_THRESHOLD:
        return OperationPrediction("procedure", float(procedure))
    return OperationPrediction("other", float(other))
