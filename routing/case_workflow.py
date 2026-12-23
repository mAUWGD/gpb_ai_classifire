"""Build a read-only L2 step and separate, gated decisions for a mixed case."""

import re


_TRANSFER_STATUS = re.compile(
    r"\bстатус\w*\s+(?:перевод\w*|плат[её]ж\w*)\b|\bв\s+обработке\b"
    r"|\bне\s+(?:приш[её]л\w*|дош[её]л\w*|дошли|пришли|зачислил\w*|получил\w*|поступил\w*)\b"
    r"|\b(?:перевод\w*|плат[её]ж\w*)\s+(?:завис\w*|ожида\w*)\b"
    r"|\b(?:дош[её]л\w*|зачисл\w*|поступил\w*)\s+ли\s+(?:перевод\w*|плат[её]ж\w*)\b",
    re.IGNORECASE,
)
_FEE_DEBIT = re.compile(r"\b(?:списал\w*|удержал\w*|начислил\w*)\b[^.!?]{0,45}\b(?:комисси\w*|плат\w*|деньг\w* за обслуживани\w*)\b", re.IGNORECASE)
_TARIFF_CONTEXT = re.compile(r"\bтариф\w*\b|\bстоимост\w*\s+обслуживани\w*\b", re.IGNORECASE)
_CASHBACK_QUESTION = re.compile(
    r"\b(?:объясните|подскажите|почему|как\s+проверить|когда)\b[^.!?]{0,85}\bк[эе]шб[эе]к\w*\b",
    re.IGNORECASE,
)
_REFUND = re.compile(r"\b(?:верни\w*|вернуть|возврат\w*|возмести\w*|refund)\b", re.IGNORECASE)
_TARIFF_CHANGE = re.compile(
    r"\b(?:поменя\w*|смен\w*|измени\w*)\b\s+(?:\w+\s+){0,3}тариф\w*\b", re.IGNORECASE
)
CARD_ACCESS_REVIEW = "check_card_access_status"
_BLOCKED_CARD = re.compile(
    r"\b(?:карт\w*|card)\b[^.!?;]{0,65}\b(?:заблокирован\w*|blocked|locked)\b"
    r"|\b(?:заблокировал[аи]?|blocked|locked)\s+(?:мою\s+|my\s+)?(?:карту|card)\b",
    re.IGNORECASE,
)
_BLOCK_DENIAL = re.compile(
    r"\b(?:не|not|never|isn['’]t|wasn['’]t)\s+(?:(?:был[аи]?|been)\s+)?(?:заблокирован\w*|blocked|locked)\b",
    re.IGNORECASE,
)
_UNBLOCK = re.compile(r"\b(?:разблокиру\w*|разблокировать|unblock|unlock|сн(?:ять|им\w*) блокировк\w*)\b", re.IGNORECASE)
_PAYMENT_IMPACT = re.compile(
    r"\bне\s+(?:могу|мог[луаи]|получается)\s+(?:(?:ей|ею|картой|этой картой)\s+)?"
    r"(?:оплат\w*|плат\w*|расплат\w*|воспользова\w*)\b"
    r"|\bнельзя\s+(?:оплат\w*|плат\w*|расплат\w*)\b"
    r"|\bневозможно\s+(?:оплат\w*|плат\w*|расплат\w*)\b"
    r"|\b(?:не\s+проходит|отклон\w*)\s+(?:оплат\w*|плат[её]ж\w*)\b"
    r"|\b(?:cannot|can['’]?t|couldn['’]t|unable to)\s+(?:pay|use\s+(?:my\s+|the\s+)?card)\b",
    re.IGNORECASE,
)


def _plan(l2_action: str, *approval_actions: str) -> list[dict]:
    return [
        {
            "step_id": "l2_review",
            "queue": "L2",
            "action": l2_action,
            "state": "ready",
            "access": "read_only",
        },
        *[
            {
                "step_id": f"hitl_{action}",
                "queue": "HITL",
                "action": action,
                "state": "blocked_pending_l2",
                "depends_on": "l2_review",
                "access": "human_decision_only",
            }
            for action in approval_actions
        ],
    ]


def build_l2_workflow(text: str, category: str | None, topic: str | None,
                      operation_intent: str) -> list[dict] | None:
    """Find an independently useful step that can precede a human decision.

    The caller enforces safety, fraud and urgent cases first. A generic action
    without evidence for a separate service task starts directly at HITL.
    """
    if category == "support_cases" and topic == "service_complaint" and operation_intent in {"other", "procedure"}:
        return _plan("investigate_service_complaint", "approve_complaint_resolution")

    if operation_intent != "execute":
        return None

    if (category == "card_lifecycle" and topic == "card_unblocking"
            and _BLOCKED_CARD.search(text) and not _BLOCK_DENIAL.search(text)
            and _UNBLOCK.search(text) and _PAYMENT_IMPACT.search(text)):
        return _plan(CARD_ACCESS_REVIEW, "approve_card_unblock_after_review")

    if category == "cashback_rewards" and _CASHBACK_QUESTION.search(text):
        actions = []
        if _REFUND.search(text):
            actions.append("decide_refund")
        if _TARIFF_CHANGE.search(text):
            actions.append("approve_tariff_change")
        # For a mixed case always have a reviewer check all operation requests,
        # including any that could not be assigned a specific operation type.
        return _plan("check_cashback", "review_all_requested_operations", *actions)

    if category == "transfer_tracking_returns" and _TRANSFER_STATUS.search(text) and _REFUND.search(text):
        return _plan("check_transfer_status", "decide_refund_after_status_check")

    if topic in {"debit_card_fees", "transfer_fees", "mobile_alerts"} and _FEE_DEBIT.search(text) and _TARIFF_CONTEXT.search(text) and _REFUND.search(text):
        return _plan("check_fee_against_tariff", "decide_fee_refund")

    return None
