from email_labeler.domain import MatchCondition, Rule
from email_labeler.engine.rule_engine import evaluate
from tests.fakes import archive, label, make_email, rule


def test_single_matching_rule_returns_its_actions() -> None:
    results = list(evaluate(make_email(), [rule("@newsletter.com", label("Newsletters"))]))
    assert len(results) == 1
    assert results[0][1].label == "Newsletters"


def test_two_matching_rules_return_all_actions_in_order() -> None:
    rules = [
        rule("@newsletter.com", label("Newsletters")),
        rule("alerts@", label("Alerts"), archive()),
    ]
    results = list(evaluate(make_email("alerts@newsletter.com"), rules))
    assert [a.label for _, a in results] == ["Newsletters", "Alerts", None]


def test_no_rules_match_returns_empty() -> None:
    assert list(evaluate(make_email("user@other.com"), [rule("@newsletter.com", label("N"))])) == []


def test_case_insensitive_match() -> None:
    assert (
        len(
            list(
                evaluate(make_email("BOSS@COMPANY.COM"), [rule("boss@company.com", label("Boss"))])
            )
        )
        == 1
    )


def test_substring_matches_full_from_header() -> None:
    email = make_email('"News Team" <news@newsletter.com>')
    assert len(list(evaluate(email, [rule("News Team", label("N"))]))) == 1


def test_null_from_condition_does_not_match() -> None:
    r = Rule(match=MatchCondition(), actions=(label("Test"),))
    assert list(evaluate(make_email(), [r])) == []


def test_empty_rules_collection_returns_empty() -> None:
    assert list(evaluate(make_email(), [])) == []


def test_equivalent_actions_are_not_deduplicated() -> None:
    rules = [rule("@newsletter.com", archive()), rule("sender@", archive())]
    assert len(list(evaluate(make_email(), rules))) == 2
