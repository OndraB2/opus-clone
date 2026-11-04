def test_costs_ledger_report_fixed_split_and_income(tmp_path):
    from clipper import costs
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "costs.yaml").write_text(
        "usd_czk: 20\nbudget_monthly_czk: 100\nchannels: [a, b]\n"
        "fixed:\n  - {name: srv, czk: 600}\n")
    with costs.context("a", "v1"):
        costs.record("claude", 1.0, 1000, "tok")
        costs.record("groq", 0.5, 60, "s")
    costs.record("openai_tts", 0.25, client="b")
    costs.record("income", 2.0, 40, "CZK", client="a")
    rows = costs.report()
    assert rows["a"].by_service == {"claude": 1.0, "groq": 0.5} and rows["a"].income == 2.0
    assert rows["b"].by_service == {"openai_tts": 0.25}
    assert abs(rows["a"].fixed - rows["b"].fixed) < 1e-9 and rows["a"].fixed <= 600 / 20 / 2  # 30 $ / 2 kanály
    assert "Claude" in costs.format_table(rows) and "Kč" in costs.money(1)
    assert costs.over_budget() == (costs.month_to_date_usd() * 20 > 100)


def test_tts_and_groq_prices():
    from clipper import costs
    assert abs(costs.tts_cost("openai", 900, 1.0) - 0.015) < 1e-9
    assert costs.tts_cost("piper", 900, 1.0) == 0
    assert abs(costs.groq_cost("whisper-large-v3", 3600) - 0.111) < 1e-9
    assert costs.groq_cost("whisper-large-v3", 2) == costs.groq_cost("whisper-large-v3", 10)  # min. 10 s


def test_topup_advice_uses_estimate_then_measured_usage(tmp_path):
    from datetime import timedelta

    from clipper import costs
    from clipper.costs import Cost
    from clipper.db import session, utcnow
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "costs.yaml").write_text(
        "topup: {weeks: 6, min_usd: 5, estimates: {claude: 20, openai_tts: 6, groq: 5}}\n")
    adv = {a["key"]: a for a in costs.topup_advice()}
    assert adv["claude"]["recommended_usd"] == 30 and "odhad" in adv["claude"]["basis"]  # 20 $ × 6/4.345 → 30
    with session() as s:  # 10 dní skutečné spotřeby: Claude 1 $/den
        for d in range(10):
            s.add(Cost(service="claude", amount_usd=1.0, created_at=utcnow() - timedelta(days=d, hours=1)))
        s.commit()
    adv = {a["key"]: a for a in costs.topup_advice()}
    assert abs(adv["claude"]["monthly_usd"] - 30 * 10 / (9 + 1 / 24)) < 1  # ~33 $/měsíc
    assert adv["claude"]["recommended_usd"] == 50 and "skutečná" in adv["claude"]["basis"]
