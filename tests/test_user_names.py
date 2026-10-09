from backend.user_names import apply_user_names, compose_display_name, format_short_name


def test_compose_display_name() -> None:
    assert compose_display_name("Динмухаммед", "Сарбалин") == "Сарбалин Динмухаммед"


def test_apply_user_names_updates_display_name() -> None:
    class User:
        first_name = None
        last_name = None
        display_name = ""

    user = User()
    apply_user_names(user, first_name="Динмухаммед", last_name="Сарбалин")
    assert user.display_name == "Сарбалин Динмухаммед"
    assert format_short_name(first_name=user.first_name, last_name=user.last_name) == "Сарбалин Д."
