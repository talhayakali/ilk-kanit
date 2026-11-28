from __future__ import annotations

import pytest

from ilk_evaluator.story.guard import FieldLimit, check_story, language_problem

LIMITS = {
    "business_name": FieldLimit(max_chars=60),
    "intro": FieldLimit(max_chars=900, max_words=120, single_line=False),
}
FORBIDDEN_TR = ["iptal", "limit", "sınır", "kapalı", "saat", "gün", "dakika", "ücret"]
FORBIDDEN_EN = ["cancel", "limit", "closed", "hour", "day", "minute", "fee"]

CLEAN_TR = (
    "Mahallenin sevilen halı sahası, akşamları dolup taşıyor ve maç ayarlamak için "
    "telefonla aramak artık işe yaramıyor. İşletme sahibi, oyuncuların sahayı kolayca "
    "ayırabileceği ve çakışmaların önüne geçecek bir rezervasyon servisi istiyor."
)
CLEAN_EN = (
    "The neighbourhood football pitch is packed in the evenings and booking a match by "
    "phone no longer works. The owner wants a reservation service where players can "
    "reserve the pitch easily and double bookings never happen."
)


def check(intro: str, lang: str = "tr", name: str = "Yıldız Halı Saha") -> list[tuple[str, str]]:
    forbidden = FORBIDDEN_TR if lang == "tr" else FORBIDDEN_EN
    found = check_story(
        {"business_name": name, "intro": intro},
        lang=lang,
        limits=LIMITS,
        forbidden_terms=forbidden,
        language_fields=["intro"],
    )
    return [(v.rule, v.detail) for v in found]


def rules(intro: str, lang: str = "tr") -> set[str]:
    return {rule for rule, _ in check(intro, lang)}


def test_clean_examples_pass() -> None:
    assert check(CLEAN_TR) == []
    assert check(CLEAN_EN, "en", name="Star Pitch") == []


@pytest.mark.parametrize(
    "text",
    [
        CLEAN_TR + " Sahada 3 kale var.",
        CLEAN_TR + " Sahada ٣ kale var.",  # Arabic-Indic digit
        CLEAN_TR + " Yarısı ½ oranında dolu.",
        CLEAN_TR + " Saha ² metre.",
    ],
)
def test_digits_rejected(text: str) -> None:
    assert "digit" in rules(text)


@pytest.mark.parametrize(
    "word",
    [
        "iki",
        "üç",
        "dört",
        "beş",
        "yirmi",
        "yüz",
        "bin",
        "yarım",
        "çeyrek",
        "düzine",
        "ikinci",
        "ikişer",
        "beşinci",
    ],
)
def test_turkish_number_words_rejected(word: str) -> None:
    assert "number_word" in rules(f"{CLEAN_TR} Sahada {word} kale var.")


@pytest.mark.parametrize(
    "word", ["two", "three", "twelve", "twenty", "hundred", "thousand", "half", "dozen"]
)
def test_english_number_words_rejected(word: str) -> None:
    assert "number_word" in rules(f"{CLEAN_EN} There are {word} goals.", "en")


def test_turkish_bir_as_article_is_allowed() -> None:
    assert check(CLEAN_TR + " Bu bir mahalle sahası.") == []


@pytest.mark.parametrize("phrase", ["bir saat", "bir günlük", "bir hafta", "bir dakikada"])
def test_bir_with_time_unit_rejected(phrase: str) -> None:
    found = rules(f"{CLEAN_TR} Maçlar {phrase} sürer.")
    assert "time_phrase" in found


@pytest.mark.parametrize("phrase", ["one hour", "a day", "an hour", "one week"])
def test_english_time_phrases_rejected(phrase: str) -> None:
    assert "time_phrase" in rules(f"{CLEAN_EN} Matches last {phrase}.", "en")


@pytest.mark.parametrize(
    "addition",
    [
        "İptal etmek zor.",
        "Saatlerce bekliyorlar.",
        "Günü belli değil.",
        "Ücreti yüksek.",
        "Kapalı alanı var.",
    ],
)
def test_turkish_forbidden_terms_with_suffixes(addition: str) -> None:
    assert "forbidden_term" in rules(f"{CLEAN_TR} {addition}")


@pytest.mark.parametrize(
    "addition", ["Cancellations are hard.", "It is closed often.", "The fee is high."]
)
def test_english_forbidden_terms(addition: str) -> None:
    assert "forbidden_term" in rules(f"{CLEAN_EN} {addition}", "en")


def test_short_term_does_not_match_unrelated_words() -> None:
    # "gün" must not match "güncel" (current) or "günaydın"-like words wrongly... but its
    # suffixed forms must match.
    assert "forbidden_term" not in rules(f"{CLEAN_TR} Uygulama güncel tutulacak.")


def test_too_long_rejected() -> None:
    long_intro = " ".join(["Saha"] + ["çok güzel ve kalabalık"] * 40)
    assert "length" in rules(long_intro)


def test_markdown_and_links_rejected() -> None:
    assert "markdown" in rules("# Başlık\n" + CLEAN_TR)
    assert "markdown" in rules(CLEAN_TR + " [site](https://example.com)")
    assert "markdown" in rules(CLEAN_TR + " www.ornek.com")


def test_english_text_rejected_for_turkish() -> None:
    assert "language" in rules(CLEAN_EN, "tr")


def test_turkish_text_rejected_for_english() -> None:
    assert "language" in rules(CLEAN_TR, "en")


def test_empty_rejected() -> None:
    found = check_story(
        {"business_name": "  "}, lang="tr", limits=LIMITS, forbidden_terms=[], language_fields=[]
    )
    assert [v.rule for v in found] == ["empty"]


def test_language_problem_short_text_not_judged() -> None:
    assert language_problem("Star Pitch", "tr") is None


def test_short_term_suffixes_are_language_specific() -> None:
    # "güneş" (sun) must not hit the forbidden "gün" via the English plural suffix "-es".
    assert "forbidden_term" not in rules(f"{CLEAN_TR} Sahaya güneş vuruyor.")
    assert "forbidden_term" in rules(f"{CLEAN_EN} It is busy most days.", "en")


def test_cross_language_number_words_except_homographs() -> None:
    # Turkish "seven" means "who loves"; English "on"/"bin" are ordinary words.
    assert "number_word" not in rules(f"{CLEAN_TR} Maç yapmayı seven gençler gelir.")
    assert "number_word" not in rules(f"{CLEAN_EN} Players turn on the lights near the bin.", "en")
    # Other cross-language number words are still caught.
    assert "number_word" in rules(f"{CLEAN_TR} Sahada three kale var.")
    assert "number_word" in rules(f"{CLEAN_EN} There are iki goals.", "en")


def test_english_one_is_not_a_turkish_number_with_suffix() -> None:
    # Like Turkish "bir", English "one" is not banned on its own ("one of the oldest").
    assert "number_word" not in rules(f"{CLEAN_EN} It is one of the oldest pitches.", "en")
