from backend.user_names import format_short_name
from backend.services import pr_service as prs


def test_format_short_name() -> None:
    assert format_short_name(last_name="Сарбалин", first_name="Динмухаммед") == "Сарбалин Д."
    assert format_short_name(display_name="Сарбалин Динмухаммед") == "Сарбалин Д."
    assert format_short_name(last_name="Алиев") == "Алиев"
    assert format_short_name() == ""


def test_new_pr_lines_allow_price_to_be_filled_by_buyer() -> None:
    lines = prs._normalize_lines(
        [{"item_name": "Кабель", "quantity": "2", "unit": "м.", "price_to": ""}],
        require_price=False,
    )
    assert lines[0]["price_to"] == ""
