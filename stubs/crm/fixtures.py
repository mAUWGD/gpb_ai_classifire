"""Синтетические клиенты для заглушки CRM. Заменить строками из датасета кейса при интеграции.
Имена уже замаскированы в формате датасета, в бэкенд попадают только сегмент, срок и продукты."""

CLIENTS: dict[str, dict] = {
    "CLI-237683": {
        "client_id": "CLI-237683",
        "client_name": "Роман М.",
        "client_segment": "premium",
        "tenure_months": 164,
        "active_products": ["auto_loan", "debit_card"],
    },
    "CLI-000001": {
        "client_id": "CLI-000001",
        "client_name": "Анна К.",
        "client_segment": "mass",
        "tenure_months": 12,
        "active_products": ["debit_card"],
    },
    "CLI-000002": {
        "client_id": "CLI-000002",
        "client_name": "Игорь С.",
        "client_segment": "private",
        "tenure_months": 80,
        "active_products": ["deposit_savings", "credit_card", "mortgage"],
    },
}
