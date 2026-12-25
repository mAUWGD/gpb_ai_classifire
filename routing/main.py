"""Entry point for the message normalization, safety and routing pipeline."""

from __future__ import annotations

from collections.abc import Mapping
import re
from typing import Any

try:  # Support both ``python main.py`` and package imports.
    from .clean import clean_text
    from .operation_classifier import predict_operation
    from .case_workflow import build_l2_workflow
    from .first_line import first_line_task
    from .knowledge_taxonomy import TOPICS, classify_knowledge, normalize_topic_text, safety_topic_evidence
    from .information_intent import information_intent
    from .routing_policy import (
        KNOWLEDGE_RISKS, depends_on_attachment, is_banking_information_question, is_complaint_guidance,
        is_direct_financial_command, is_fraud_prevention_question, is_topic_operation, is_unspecified_failure, text_risk,
    )
    from .safegate import check_safe, redact_pii
except ImportError:  # pragma: no cover - used by direct script execution
    from clean import clean_text
    from operation_classifier import predict_operation
    from case_workflow import build_l2_workflow
    from first_line import first_line_task
    from knowledge_taxonomy import TOPICS, classify_knowledge, normalize_topic_text, safety_topic_evidence
    from information_intent import information_intent
    from routing_policy import (
        KNOWLEDGE_RISKS, depends_on_attachment, is_banking_information_question, is_complaint_guidance,
        is_direct_financial_command, is_fraud_prevention_question, is_topic_operation, is_unspecified_failure, text_risk,
    )
    from safegate import check_safe, redact_pii


SUPPORTED_CHANNELS = {
    "app_chat",
    "web_chat",
    "email",
    "web_form",
    "messenger",
}

def _normalize_message(message: str | Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(message, str):
        payload: dict[str, Any] = {"text": message}
    elif isinstance(message, Mapping):
        payload = dict(message)
    else:
        raise TypeError("message must be a string or a mapping")

    raw_text = payload.get("text")
    if not isinstance(raw_text, str):
        raise TypeError("message.text must be a string")

    channel = payload.get("channel")
    if channel is not None and channel not in SUPPORTED_CHANNELS:
        raise ValueError(f"Unsupported message channel: {channel}")

    attachments_meta = payload.get("attachments_meta")
    if attachments_meta is not None and not isinstance(
        attachments_meta, (list, tuple, Mapping)
    ):
        raise TypeError("attachments_meta must be a list, mapping or None")

    return {
        "request_id": payload.get("request_id"),
        "channel": channel,
        "client_id": payload.get("client_id"),
        "client_segment": payload.get("client_segment"),
        "attachments_meta": attachments_meta,
        "timestamp": payload.get("timestamp", payload.get("created_at")),
        "text": clean_text(raw_text),
        "safety_text": clean_text(raw_text, collapse_repeats=False),
    }


def _redact_metadata(value: Any) -> Any:
    if isinstance(value, str):
        return redact_pii(value)
    if isinstance(value, Mapping):
        return {key: _redact_metadata(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact_metadata(item) for item in value]
    return value


def _result(
    message: dict[str, Any],
    safety: dict[str, Any],
    *,
    resolution_type: str,
    branch: str,
    reason: str | None,
    classification: dict[str, Any] | None = None,
    work_items: list[dict] | None = None,
) -> dict[str, Any]:
    segment = message["client_segment"]
    priority_review = isinstance(segment, str) and segment.strip().casefold() in {"vip", "private"}
    if priority_review and resolution_type == "auto":
        resolution_type = "l2"
        branch = "l2"
        reason = "priority_client_requires_human_confirmation"

    status = {
        "auto": "AUTO_RESOLVED",
        "l2": "L2",
        "escalated": "HITL",
    }[resolution_type]
    text = message["safety_text"]
    if safety.get("pii_types"):
        text = redact_pii(text)

    if resolution_type == "escalated" and work_items is None:
        work_items = [{
            "step_id": "hitl_review", "queue": "HITL", "action": "review_request",
            "state": "ready", "access": "human_decision_only", "reason": reason,
        }]
    requires_hitl = any(item["queue"] == "HITL" for item in (work_items or []))
    first_queue = work_items[0]["queue"] if work_items else ("L1" if resolution_type == "auto" else status)

    return {
        "request_id": message["request_id"],
        "channel": message["channel"],
        "client_id": message["client_id"],
        "client_segment": message["client_segment"],
        "requires_human_confirmation": priority_review or requires_hitl,
        "requires_hitl_review": requires_hitl,
        "first_queue": first_queue,
        "work_items": work_items or [],
        "attachments_meta": _redact_metadata(message["attachments_meta"]),
        "timestamp": message["timestamp"],
        "normalized_text": text,
        "classification": classification,
        "safety": safety,
        "resolution_type": resolution_type,
        "decision": resolution_type,
        "status": status if resolution_type == "auto" else first_queue,
        "branch": branch,
        "response": None,
        "reason": reason,
        "needs_clarification": branch == "clarification",
        "clarification_question": None,
    }


def assess_safety(safety_text: str, *, toxicity_detector=None, p11_detector=None) -> dict:
    """Run Safety Gate alone and fail closed if a detector is unavailable."""
    try:
        return check_safe(safety_text, toxicity_detector=toxicity_detector, p11_detector=p11_detector)
    except Exception as error:
        return {
            "is_blocked": True,
            "block_reason": "safety_check_failed",
            "language": None,
            "checks": {"safety_error_type": type(error).__name__},
            "pii_types": ["unknown"],
        }


def process_message(
    message: str | Mapping[str, Any],
    *,
    classifier: Any = None,
    operation_classifier: Any = None,
    toxicity_detector=None,
    p11_detector=None,
) -> dict[str, Any]:
    """Normalize, safety-check, classify and route one customer message.

    Only the knowledge taxonomy, intent and safety checks select a queue.
    An optional legacy ``classifier`` adds diagnostics. The first queue is
    reported separately from the resolution type; no answer is sent here.
    """
    normalized = _normalize_message(message)
    safety_text = normalized["safety_text"]
    safety = assess_safety(safety_text, toxicity_detector=toxicity_detector, p11_detector=p11_detector)

    # Only an incidental contact in an otherwise safe L1 request may pass.
    # Run every gate again on the redacted input, before any model sees it.
    if (safety.get("block_reason") == "pii_detected"
            and set(safety["pii_types"]) <= {"phone", "email"}
            and not any(flag for key, flag in safety["checks"].items() if key != "pii")
            and not normalized["attachments_meta"]):
        redacted = redact_pii(safety_text)
        if redacted != safety_text:
            result = process_message({**message, "text": redacted} if isinstance(message, Mapping) else redacted,
                                     operation_classifier=operation_classifier,
                                     toxicity_detector=toxicity_detector, p11_detector=p11_detector)
            if result["first_queue"] == "L1" and not result["requires_human_confirmation"]:
                result["safety"]["pii_types"] = safety["pii_types"]
                return result

    if safety["is_blocked"]:
        return _result(
            normalized,
            safety,
            resolution_type="escalated",
            branch="hitl",
            reason=safety["block_reason"],
        )

    try:
        knowledge = classify_knowledge(safety_text)
    except (OSError, ValueError, RuntimeError):
        return _result(
            normalized, safety, resolution_type="escalated", branch="hitl",
            reason="knowledge_classification_failed",
        )

    topic = knowledge["subcategory"] if knowledge else None
    classification = {
        "category": knowledge["category"] if knowledge else None,
        "subcategory": topic,
        "category_source": "knowledge_base" if knowledge else "unresolved",
        "knowledge_topic": knowledge,
    }
    if classifier is not None:
        # Optional legacy output is diagnostic only and cannot change a queue.
        try:
            prediction = classifier.predict(normalized["text"])
            classification["routing_category"] = prediction.get("routing_category", prediction.get("category"))
            classification["routing_subcategory"] = prediction.get("routing_subcategory", prediction.get("subcategory"))
        except Exception:
            classification["legacy_diagnostics_unavailable"] = True

    try:
        intent = predict_operation(safety_text, operation_classifier)
    except Exception:
        return _result(
            normalized, safety, resolution_type="escalated", branch="hitl",
            reason="operation_classification_failed", classification=classification,
        )
    workflow_categories = {"card_lifecycle", "cashback_rewards", "transfer_tracking_returns", "support_cases"}
    workflow_topics = {"debit_card_fees", "transfer_fees", "mobile_alerts"}
    safety_topics = safety_topic_evidence(safety_text, {
        candidate.id for candidate in TOPICS
        if candidate.id in KNOWLEDGE_RISKS or candidate.category in workflow_categories
        or candidate.id in workflow_topics or is_topic_operation(safety_text, candidate.id)
    })
    direct_command = (is_direct_financial_command(safety_text) or is_topic_operation(safety_text, topic)
                      or any(is_topic_operation(safety_text, candidate.id) for candidate in safety_topics))
    operation_intent = "execute" if direct_command else intent.label
    information_scope = information_intent(normalize_topic_text(safety_text))
    if operation_intent == "uncertain" and information_scope:
        # A matched scope describes the whole question. Explicit commands and risk signals still take priority.
        operation_intent = "procedure" if information_scope == "balance_navigation" else "other"
    classification["operation_intent"] = operation_intent
    classification["operation_model_intent"] = intent.label
    classification["operation_intent_score"] = intent.confidence
    topic_risk = next((KNOWLEDGE_RISKS[candidate.id] for candidate in safety_topics
                       if candidate.id in KNOWLEDGE_RISKS), None)
    if topic_risk is None and operation_intent == "other":
        topic_risk = KNOWLEDGE_RISKS.get(topic)
    if topic_risk == "suspected_fraud" and is_fraud_prevention_question(safety_text):
        topic_risk = None
    risk = text_risk(safety_text) or topic_risk
    if depends_on_attachment(safety_text):
        risk = risk or "attachment_requires_review"
    if operation_intent == "uncertain":
        risk = risk or "operation_intent_uncertain"

    service_complaint = topic == "service_complaint" or any(candidate.id == "service_complaint" for candidate in safety_topics)
    complaint_guidance = service_complaint and is_complaint_guidance(safety_text)
    if not risk and not normalized["attachments_meta"] and not complaint_guidance:
        work_items = build_l2_workflow(safety_text, classification["category"], topic, operation_intent)
        if work_items is None:
            for candidate in safety_topics:
                work_items = build_l2_workflow(safety_text, candidate.category, candidate.id, operation_intent)
                if work_items:
                    break
        if work_items:
            return _result(
                normalized, safety, resolution_type="l2", branch="l2_then_hitl",
                reason=work_items[0]["action"], classification=classification,
                work_items=work_items,
            )

    if operation_intent == "execute":
        risk = risk or "financial_or_irreversible_action"
    if service_complaint and not complaint_guidance:
        risk = risk or "complaint_requires_review"
    if risk:
        return _result(
            normalized, safety, resolution_type="escalated", branch="hitl",
            reason=risk, classification=classification,
        )

    if not normalized["attachments_meta"] and re.fullmatch(
        r"(?:подскажите[ ,]+)?(?:какая |какова )?(?:сейчас )?(?:процентная )?ставка[?!. ]*", safety_text, re.I,
    ):
        return _result(normalized, safety, resolution_type="l2", branch="clarification",
                       reason="rate_product_missing")

    if (re.search(r"приложени\w*|мобильн\w* банк", safety_text, re.I)
            and re.search(r"переустанов\w*", safety_text, re.I)
            and re.search(r"не (?:помог|открыва|запуска|работа)|по-прежнему|все еще|всё ещё", safety_text, re.I)):
        return _result(normalized, safety, resolution_type="l2", branch="l2",
                       reason="troubleshooting_exhausted", classification=classification)

    if information_scope == "balance_amount" and not normalized["attachments_meta"]:
        return _result(
            normalized, safety, resolution_type="l2", branch="clarification",
            reason="account_balance_unavailable", classification=classification,
        )

    if information_scope in {"loan_catalog", "balance_navigation"} and not normalized["attachments_meta"]:
        scope_topic = "loan_rates" if information_scope == "loan_catalog" else "digital_channels"
        return _result(
            normalized, safety, resolution_type="l2", branch="l1",
            reason="standard_first_line_service", classification=classification,
            work_items=[first_line_task(safety_text, scope_topic)],
        )

    if topic is None:
        if not normalized["attachments_meta"]:
            if is_unspecified_failure(safety_text) or is_banking_information_question(safety_text):
                return _result(
                    normalized, safety, resolution_type="l2", branch="clarification",
                    reason="missing_topic_requires_clarification", classification=classification,
                )
        return _result(
            normalized, safety, resolution_type="escalated", branch="hitl",
            reason="knowledge_topic_unresolved", classification=classification,
        )

    if not normalized["attachments_meta"]:
        l1_task = first_line_task(safety_text, topic)
        if l1_task is not None:
            return _result(
                normalized, safety, resolution_type="l2", branch="l1",
                reason="standard_first_line_service", classification=classification,
                work_items=[l1_task],
            )
    return _result(
        normalized, safety, resolution_type="l2", branch="l2",
        reason=("operation_procedure_question" if intent.label == "procedure"
                else "knowledge_topic_requires_specialist"),
        classification=classification,
    )


def main(message: str | Mapping[str, Any], **kwargs) -> dict[str, Any]:
    """Backward-compatible public entry point for the message pipeline."""
    return process_message(message, **kwargs)


__all__ = ["main", "process_message"]
