from app.pipeline.masking import mask_obj, mask_pii


def test_card_number_masked_keeps_last_four():
    assert mask_pii("карта 4276 1234 5678 9012") == "карта **** 9012"


def test_email_and_phone_masked():
    out = mask_pii("пишите ivan@example.com или +7 (999) 123-45-67")
    assert "ivan@example.com" not in out and "123-45-67" not in out


def test_existing_masks_untouched():
    assert mask_pii("карта **** 3047, счёт 40817***1234") == "карта **** 3047, счёт 40817***1234"


def test_mask_obj_recurses():
    out = mask_obj({"card": "4276 1234 5678 9012", "list": ["ivan@example.com"], "n": 5})
    assert out["card"] == "**** 9012" and out["list"] == ["[email]"] and out["n"] == 5
