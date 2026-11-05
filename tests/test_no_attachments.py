import datetime
import render


def test_hr_person_line_states():
    # Not logged (Red)
    line = render._hr_person_line({
        "name": "Dev A.",
        "state": "not_logged",
        "doc_url": "https://example.com/doc",
        "note": "First miss",
    })
    assert "Dev A." in line
    assert "Nothing logged today" in line
    assert "Open doc" in line
    assert render.RED in line

    # Unreadable (Muted)
    line = render._hr_person_line({
        "name": "Divya P.",
        "state": "unreadable",
        "problem_kind": "private",
        "doc_url": "https://example.com/doc",
    })
    assert "Divya P." in line
    assert "Doc is not shared" in line
    assert "Open doc" in line

    # Logged with flags (Amber)
    line = render._hr_person_line({
        "name": "Arun P.",
        "state": "logged",
        "hours": 5.0,
        "flags": ["Short hours"],
        "one_liner": "Finished tickets",
        "doc_url": "https://example.com/doc",
    })
    assert "Arun P." in line
    assert "Logged &middot; 5.0h" in line
    assert "Short hours" in line
    assert "Finished tickets" in line
    assert render.AMBER in line

    # Logged clean (Green)
    line = render._hr_person_line({
        "name": "Priya D.",
        "state": "logged",
        "hours": 8.0,
        "flags": [],
        "one_liner": "Merged PR 123",
        "doc_url": "https://example.com/doc",
    })
    assert "Priya D." in line
    assert "Logged &middot; 8.0h" in line
    assert "Merged PR 123" in line
    assert render.GREEN in line

    # On leave (Muted)
    line = render._hr_person_line({
        "name": "Kavya S.",
        "state": "on_leave",
        "leave": "Sick leave",
        "doc_url": "https://example.com/doc",
    })
    assert "Kavya S." in line
    assert "On leave &middot; Sick leave" in line


def test_hr_people_block_includes_all_members():
    row = {
        "critical": True,
        "members": [
            {"name": "Clean Person", "state": "logged", "hours": 8, "flags": [], "doc_url": "https://example.com/1"},
            {"name": "Missing Person", "state": "not_logged", "doc_url": "https://example.com/2"},
            {"name": "Off Person", "state": "on_leave", "leave": "Casual", "doc_url": "https://example.com/3"},
        ]
    }
    block = render._hr_people_block(row, "#e3e9ee")
    assert "Missing Person" in block
    assert "Clean Person" in block
    assert "Off Person" in block
    # Missing person appears before clean person
    assert block.find("Missing Person") < block.find("Clean Person")
    assert "open the attached board" not in block


def test_hr_board_email_no_attachment_text():
    team_rows = [{
        "team": "Programming",
        "manager": "Praneeth",
        "logged": 4,
        "total": 4,
        "critical": False,
        "needs": "",
        "members": [
            {"name": "Alice", "state": "logged", "hours": 8, "flags": [], "doc_url": "https://example.com/alice"},
        ]
    }]
    totals = {"logged": 4, "total": 4, "off": 0, "teams": 1}
    series = []
    recovered = []
    day = datetime.date(2026, 8, 24)

    subject, html = render.hr_board_email(team_rows, day, totals, "Test Corp", series, recovered)
    assert "Open the attached board" not in html
    assert "Every team and member is viewable above" in html
    assert "Alice" in html
    assert "Open doc" in html
