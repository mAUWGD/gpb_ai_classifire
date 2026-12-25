"""Read-only first-line tasks keyed by knowledge base subcategory."""

import re


_SERVICES = {
    "guide_card_issuance_and_delivery": {
        "card_products", "card_delivery", "card_reissue", "virtual_card", "supplementary_card",
    },
    "explain_card_terms": {
        "debit_card_fees", "card_cash_withdrawal", "debit_card_limits", "cashback_accrual",
        "cashback_categories", "credit_card_conditions", "credit_card_grace_period",
        "credit_card_minimum_payment", "card_abroad", "card_fx_conversion",
    },
    "triage_card_decline": {"card_blocking", "card_unblocking"},
    "explain_deposit_terms": {
        "deposit_opening", "deposit_insurance", "deposit_rates", "deposit_interest_payout",
        "deposit_income_calculator", "deposit_topup_withdrawal", "savings_account_terms", "interest_income_tax",
        "deposit_renewal",
    },
    "guide_loan_products": {
        "cash_loan", "auto_loan", "mortgage", "loan_total_cost", "loan_rates",
        "borrower_requirements", "loan_documents", "debt_burden", "borrower_rights", "refinancing_terms",
        "loan_insurance_terms",
    },
    "guide_loan_payment_information": {
        "loan_payment_schedule", "loan_early_repayment", "loan_balance_certificate", "loan_arrears",
    },
    "explain_transfer_and_payment_terms": {
        "internal_transfers", "recipient_details", "bills_and_services", "qr_payment",
        "sbp_terms", "transfer_security_limits", "transfer_fees", "autopay", "payment_templates",
    },
    "guide_digital_access": {
        "digital_channels", "first_registration", "password_recovery", "biometric_login",
        "app_installation", "device_requirements",
    },
    "troubleshoot_digital_banking": {"app_launch_failure", "sms_login_code", "login_error_outage", "missing_card_in_app"},
    "guide_statement_access": {"account_statement", "bank_certificate"},
    "explain_safe_banking": {"card_verification", "credentials_safety", "transfer_safety"},
    "guide_support_channels": {"support_channels", "case_registration_tracking"},
}
L1_ACTIONS = {topic: action for action, topics in _SERVICES.items() for topic in topics}
_CARD_DECLINE = re.compile(
    r"не\s+прошл\w*\s+карт\w*|перестал\w*\s+(?:работать|проходить)|отказ\s+банка"
    r"|(?:оплат\w*|плат[её]ж\w*)\s+не\s+прош[её]л\w*", re.I
)
_CASE_PROBLEM = re.compile(
    r"не\s+(?:зачислил\w*|дош[её]л\w*|дошли|приш[её]л\w*|пришли|получил\w*)"
    r"|двойн\w*\s+списани\w*|списал\w*\s+два\s+раза|в\s+обработке|средства\s+пропали", re.I
)
_CASHBACK_MISSING = re.compile(r"\bне\s+(?:начисл\w*|поступил\w*|появил\w*|приш[её]л\w*|вижу|увидел\w*)\b", re.I)
_SPECIALIST_CASES = {
    "deposit_topup_withdrawal": r"(?:открыт вклад|по моему вкладу|мой вклад).{0,180}(?:потеряю|начислен|досрочн)",
    "card_delivery": r"\b(?:опоздал\w*|задержал\w*|не (?:доставил\w*|прив[её]з\w*|позвонил\w*|приехал\w*|появил\w*|было))\b"
                     r"|\bотслед\w*\b[^.!?]{0,32}\bмо[юя]\s+карт\w*\b[^.!?]{0,28}\bпосле передач\w*",
    "card_reissue": r"\b(?:поврежд\w*|повредил\w*|сломан\w*|сломал\w*)\b.*\b(?:как|взамен)\b",
    "card_fx_conversion": r"\b(?:списал\w* (?:больше|меньше|не ту сумму)|странн\w+ сумм\w*|не совпада\w*|неожиданн\w+ курс\w*)\b"
                          r"|\bсумм\w+ (?:списани\w+ |операци\w+ )?(?:отлича\w*|разн\w*)\b"
                          r"|\b(?:примен\w*|выбра\w*) (?:друг\w+|неверн\w+) курс\w*\b",
    "deposit_renewal": r"\b(?:отказ\w*|отмен\w*|отключ\w*)\b",
    "refinancing_terms": r"\b(?:мо[йяиюхе]\w* (?:действующ\w+ )?(?:кредит\w*|долг\w*|займ\w*|за[её]м\w*)|"
                         r"соза[её]мщик\w*|автокредит\w*|ипотек\w*|ипотечн\w+ кредит\w*)\b",
    "loan_insurance_terms": r"\b(?:отказ\w*|возврат\w*|верну\w*|расторг\w*|расторж\w*|охлаждени\w*)\b",
    "loan_arrears": r"\b(?:неусто[йи]к\w*|я\s+(?:задерж\w*|просроч\w*)|взнос\w*\s+уже|по моему кредиту уже)\b",
}
_SPECIALIST_PATTERNS = {topic: re.compile(pattern, re.I) for topic, pattern in _SPECIALIST_CASES.items()}


def first_line_task(text: str, topic: str) -> dict | None:
    """Allow read-only guidance after the caller checks risk and intent."""
    action = L1_ACTIONS.get(topic)
    if action is None:
        return None
    if topic in {"card_blocking", "card_unblocking"} and not _CARD_DECLINE.search(text):
        return None
    if topic == "cashback_accrual" and _CASHBACK_MISSING.search(text):
        return None
    specialist = _SPECIALIST_PATTERNS.get(topic)
    if specialist and specialist.search(text):
        return None
    if action in {"guide_loan_payment_information", "explain_transfer_and_payment_terms"} and _CASE_PROBLEM.search(text):
        return None
    return {"step_id": "l1_service", "queue": "L1", "action": action, "state": "ready", "access": "read_only"}
