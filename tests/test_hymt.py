from app import hymt


def test_continuation_marks_and_dashes_go():
    assert hymt.shape("så ni måste spänna för före klockan 8.", "–so you must harness the horse before 8.") == \
        "so you must harness the horse before 8."
    assert hymt.shape("Det var därför jag drack brännvin", "That's why I drank brandy—") == "That's why I drank brandy"
    assert hymt.shape("då du varder sägandes:", "...when you will be saying:") == "when you will be saying:"


def test_quotes_only_go_when_they_wrap_the_whole_answer():
    assert hymt.shape("Som att: \"Vad håller vi på med?\"", 'As if: "What are we doing?"') == 'As if: "What are we doing?"'
    assert hymt.shape("Hej, sa han.", '"Hello," he said.') == '"Hello," he said.'
    assert hymt.shape("Hej.", '"Hello."') == "Hello."
    assert hymt.shape("Gustav! Johan! Kvällsmat.", "[Gustav! Johan! Dinner!]") == "Gustav! Johan! Dinner!"


def test_answer_is_one_line_for_rebuild_to_lay_out():
    assert hymt.shape("Du skulle köra ett lik till graven!", "You were supposed to drive\na corpse to the grave!") == \
        "You were supposed to drive a corpse to the grave!"
    assert hymt.shape("Hej.", "<think>\n</think>\nEnglish: Hi.") == "Hi."


def test_unusable_answers_are_refused():
    assert hymt.shape("Hej.", "") is None
    assert hymt.shape("Hej.", "[Background Information] Swedish TV programme: Raskens. The lines before: ...") is None
    assert hymt.shape("Hej.", "Hello, hello, hello, hello, hello, hello, hello, hello, hello, hello.") is None


def test_nothing_to_translate():
    assert hymt.skip("") and hymt.skip(" ... ") and hymt.skip("♪")
    assert not hymt.skip("Nergårds–Anna!")


def test_em_dash_between_clauses_becomes_a_comma():
    assert hymt.shape("Det var därför jag drack brännvin det är därför alla dricker brännvin.",
                      "That's why I drank brandy—that's why everyone drinks brandy.") == \
        "That's why I drank brandy, that's why everyone drinks brandy."
    assert hymt.shape("Nergårds–Anna!", "Nergårds–Anna!") == "Nergårds–Anna!"
