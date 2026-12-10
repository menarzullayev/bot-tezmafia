"""Texts that moved from code literals to the Fluent source (L3 PR 8c).

Each expected value is the old f-string or literal, evaluated with the same values, so a difference means the move
changed output. The arguments are the ones the call sites pass.
"""

from tezmafia.shared.i18n import t


def test_handler_error_alert() -> None:
    exc = ValueError("boom 'x'")
    assert t("uz", "alert.handler_error", exc=repr(exc)) == f"⚠️ Handler xatosi: {exc!r}"


def test_timer_error_alert() -> None:
    exc = KeyError("k")
    assert t("uz", "alert.timer_error", game="g1", exc=repr(exc)) == f"⚠️ Taymer xatosi, o'yin g1: {exc!r}"


def test_stuck_game_alert() -> None:
    game_id, phase = "g2", "night"
    assert (
        t("uz", "alert.stuck_game", game=game_id, phase=phase)
        == f"⚠️ Qotib qolgan o'yin qayta ishga tushirildi: {game_id} ({phase})"
    )


def test_startup_alert() -> None:
    label = "abc1234"
    assert t("uz", "alert.startup", label=label) == f"✅ TezMafia ishga tushdi ({label})"


def test_tournament_and_recruiter_alerts() -> None:
    week, month = "2026-W50", "2026-12"
    names = "Ali, Vali"
    assert t("uz", "alert.tournament", week=week, names=names) == f"🏆 Turnir {week}: " + names
    assert t("uz", "alert.recruiters", month=month, names=names) == f"🏅 Recruiters {month}: " + names


def test_paysupport_alert_keeps_line_breaks_and_limit() -> None:
    who, uid, chat = "Ali <b>&</b>", 42, -100
    request = ("salom\n\n  {x} " * 500)[:4000]
    old = f"💬 /paysupport\nKimdan: {who} (id {uid}, chat {chat})\n\n{request[:3000]}"
    assert t("uz", "alert.paysupport", who=who, uid=uid, chat=chat, request=request[:3000]) == old


def test_refund_answers() -> None:
    assert t("uz", "pay.not_found") == "Topilmadi yoki allaqachon qaytarilgan."
    exc = RuntimeError("Bad Request: x")
    assert t("uz", "pay.marked_not_refunded", exc=exc) == f"Bazada belgilandi, lekin Telegram rad etdi: {exc}"
    stars, uid, product = 50, 7, "vip_week"
    assert t("uz", "pay.refunded", stars=stars, uid=uid, product=product) == (
        f"Qaytarildi: {stars}⭐ → {uid} ({product})"
    )


def test_http_error_texts() -> None:
    for key, old in (
        ("api.bad_init_data", "bad init data"),
        ("api.unknown_theme", "unknown theme"),
        ("api.unknown_language", "unknown language"),
        ("api.unknown_product", "unknown product"),
        ("api.unknown_badge", "unknown badge"),
        ("api.unknown_skin", "unknown skin"),
        ("api.bad_json", "bad json"),
    ):
        assert t("uz", key) == old


def test_moved_keys_fall_back_to_uz_in_other_languages() -> None:
    assert t("kg", "api.bad_json") == "bad json"
    assert t("tj", "alert.startup", label="x") == t("uz", "alert.startup", label="x")
