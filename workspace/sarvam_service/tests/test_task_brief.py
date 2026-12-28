from task_brief import implementation_brief


def test_brief_preserves_agreed_decisions_and_constraints_without_teaching_metadata():
    brief = implementation_brief("Build a classifier. Do not install packages.", {
        "lesson_id": "internal-lesson",
        "revision": 4,
        "question_id": "internal-question",
        "feedback": "Teaching feedback",
        "decisions": [
            {"component": "Preprocessing", "resolution": "Normalize pixels to [0, 1].", "source": "learner"},
            {"component": "Verification", "resolution": "Test prediction shape.", "source": "ai"},
        ],
        "constraints": ["Do not install packages."],
        "assumptions": ["NumPy is installed."],
    })
    assert brief == (
        "Implementation brief\n\nBuild a classifier. Do not install packages.\n\n"
        "Agreed implementation:\n"
        "- Preprocessing (Learner decision): Normalize pixels to [0, 1].\n"
        "- Verification (AI default): Test prediction shape.\n\n"
        "Constraints:\n- Do not install packages.\n\n"
        "Assumptions:\n- NumPy is installed."
    )


def test_legacy_discussion_keeps_the_question_and_answer_as_readable_decisions():
    assert implementation_brief("Build an importer.", answers=[
        {"question": "When should validation happen?", "answer": "Before writing each row."},
    ]) == (
        "Implementation brief\n\nBuild an importer.\n\nAgreed implementation:\n"
        "- When should validation happen?\n  Decision: Before writing each row."
    )


def test_brief_without_decisions_does_not_invent_an_implementation():
    assert implementation_brief("Build an importer.") == "Implementation brief\n\nBuild an importer."
