"""The manager's digest as a page you can actually work — search, filters,
sort — attached to the email.

Why this exists as a file and not as the email: searching, filtering and
sorting are things a page DOES, and an inbox strips the code that does them.
Gmail, Outlook and Apple Mail all remove <script> before they render. So the
email carries the reading — counts, spotlight, cards, grouped by what needs
the manager — and this file carries the working.

Two rules it is built under:

  * Nothing is fetched. No CDN, no font server, no framework: one file that
    opens with no connection and leaves no trace of who read it.
  * Worklog text never becomes HTML. Every value goes in as JSON and is put
    on the page with textContent, so a task called "<script>" is a task
    called "<script>" and not a script.
"""

import json
from datetime import date

import insights

# The palette from the design, kept in one place.
# The page paints itself in CSS variables rather than fixed hex, which is
# what lets one attribute on <html> repaint the whole thing for dark mode.
LIGHT = {"page": "#f7f5f1", "card": "#ffffff", "edge": "#e2ded6",
         "ink": "#22303a", "muted": "#5b6b76", "faint": "#8b9aa4",
         "link": "#245544", "good": "#2c6a51", "ok": "#a8791f",
         "bad": "#9c2f22", "track": "#efece7", "gap": "#d5d0c7",
         "tint-good": "#eaf4ef", "tint-ok": "#fdfbf4", "tint-bad": "#fdeae7",
         "edge-good": "#cfe4d9", "edge-ok": "#eadfc4", "edge-bad": "#f1cec8",
         "pill": "#182229", "pill-ink": "#ffffff", "pill-accent": "#63c49f"}
DARK = {"page": "#14181a", "card": "#1d2427", "edge": "#2f3a3e",
        "ink": "#e7ecea", "muted": "#a2b0b3", "faint": "#7f8e92",
        "link": "#79c3a5", "good": "#4f9d80", "ok": "#cf9f47",
        "bad": "#d4685c", "track": "#252f33", "gap": "#374449",
        "tint-good": "#1b2b26", "tint-ok": "#2b2721", "tint-bad": "#2e2020",
        "edge-good": "#2e463f", "edge-ok": "#48402c", "edge-bad": "#4d3029",
        "pill": "#38464b", "pill-ink": "#ffffff", "pill-accent": "#63c49f"}

PAPER = "#f7f5f1"
CARD = "#ffffff"
EDGE = "#e2ded6"
TITLE = "#245544"
TEXT = "#22303a"
MUTED = "#5b6b76"
FAINT = "#8b9aa4"

RED, RED_SOFT, RED_TINT, RED_EDGE = "#9c2f22", "#d9584a", "#fdeae7", "#f1cec8"
GOLD, GOLD_SOFT, GOLD_TINT, GOLD_EDGE = "#8a6414", "#d9a83c", "#fdfbf4", "#eadfc4"
GREEN, GREEN_SOFT, GREEN_TINT = "#2c6a51", "#3f7d67", "#eaf4ef"

# From here on the names mean "the variable", not "the colour".
PAPER, CARD, EDGE = "var(--page)", "var(--card)", "var(--edge)"
TITLE, TEXT = "var(--link)", "var(--ink)"
MUTED, FAINT = "var(--muted)", "var(--faint)"
RED, RED_SOFT, RED_TINT, RED_EDGE = ("var(--bad)", "var(--bad)",
                                     "var(--tint-bad)", "var(--edge-bad)")
GOLD, GOLD_SOFT, GOLD_TINT, GOLD_EDGE = ("var(--ok)", "var(--ok)",
                                         "var(--tint-ok)", "var(--edge-ok)")
GREEN, GREEN_SOFT, GREEN_TINT = ("var(--good)", "var(--good)",
                                 "var(--tint-good)")
TRACK, PILL, PILL_INK = "var(--track)", "var(--pill)", "var(--pill-ink)"
STONE, STONE_SOFT = "var(--muted)", "var(--faint)"

FONT = ("-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,"
        "'Helvetica Neue',Arial,sans-serif")

FULL_DAY_HOURS = 7.5


def _hours(entry):
    try:
        return float(entry.hours)
    except (TypeError, ValueError):
        return None


def _tasks(entry) -> list:
    return [t.strip() for t in (entry.work or "").split(" / ") if t.strip()]


def _person(entry, full_day) -> dict:
    """One person, flattened to plain data. No HTML is built here on purpose:
    the page assembles the cards from this with textContent."""
    value = _hours(entry)
    if getattr(entry, "is_off", False):
        state, status = "off", entry.leave_label
    elif entry.state == "unreadable":
        # Nobody with no link in the registry has a doc that "could not be
        # read" — there is nothing to read, and the fix is a registry row
        # rather than a sharing setting. Same wording as HR's board.
        state = "broken"
        status = ("Doc could not be read" if (entry.person.doc_url or "").strip()
                  else "No doc link in the registry")
    elif not entry.is_logged:
        state, status = "missing", "Nothing logged today"
    elif entry.flags:
        state = "flagged"
        status = ("Logged · hours not recorded" if not entry.hours
                  else ("Logged · short day" if value is not None
                        and value < full_day else "Logged"))
    else:
        state = "clean"
        status = ("Logged · short day" if value is not None and value < full_day
                  else "Logged")

    tasks = _tasks(entry)
    return {
        "name": entry.person.name or "—",
        "initial": (entry.person.name or "?").strip()[:1].upper() or "?",
        "state": state,
        "status": status,
        "hours": entry.hours or "",
        "hoursValue": value,
        "short": bool(value is not None and value < full_day),
        "estimate": bool(getattr(entry, "hours_are_estimates", False)),
        "chips": [f.label for f in entry.flags],
        "note": (" ".join(f.detail for f in entry.flags if f.detail)
                 or entry.problem or entry.note),
        "line": entry.one_liner or "",
        "tasks": tasks,
        "entries": len(tasks),
        "doc": (entry.person.doc_url or "").strip(),
        # Everything the search box looks through, lower-cased once here
        # rather than on every keystroke.
        "haystack": " ".join([entry.person.name or "", entry.one_liner or "",
                              entry.work or "", entry.status or ""]).lower(),
    }


_SCRIPT = r"""
(function () {
  var DATA = JSON.parse(document.getElementById('data').textContent);
  var people = DATA.people;
  var list = document.getElementById('list');
  var empty = document.getElementById('empty');
  var search = document.getElementById('q');
  var order = document.getElementById('order');
  var tabs = document.querySelectorAll('.tab');
  var shown = document.getElementById('shown');
  var filter = 'attention';

  var RANK = { missing: 0, broken: 1, flagged: 2, clean: 3, off: 4 };

  function make(tag, cls, text) {
    var el = document.createElement(tag);
    if (cls) el.className = cls;
    // textContent, never innerHTML: worklog text is written by people and
    // must never be able to become markup.
    if (text !== undefined && text !== null) el.textContent = text;
    return el;
  }

  function card(p) {
    // The whole card is the link when there is a doc behind it. An <a>
    // rather than a click handler: it gets the keyboard, the middle-click
    // and "open in new tab" for free, and there is nothing to go wrong.
    var linked = /^https?:\/\//i.test(p.doc);
    var box = make(linked ? 'a' : 'article', 'card ' + p.state
                   + (linked ? ' linked' : ''));
    if (linked) {
      box.href = p.doc;                     // a property, never parsed as HTML
      box.target = '_blank';
      box.rel = 'noopener';
      box.title = 'Open ' + p.name + '\u2019s One Stop Doc';
    }

    var head = make('div', 'head');
    head.appendChild(make('span', 'mono', p.initial));

    var who = make('div', 'who');
    var line = make('div', 'nameline');
    line.appendChild(make('span', 'name', p.name));
    p.chips.forEach(function (c) { line.appendChild(make('span', 'chip', c)); });
    who.appendChild(line);
    who.appendChild(make('div', 'status', p.status));
    head.appendChild(who);

    var fig = make('div', 'fig');
    var big = make('div', 'big' + (p.short ? ' short' : ''),
                   p.hours ? p.hours : '—');
    fig.appendChild(big);
    fig.appendChild(make('div', 'unit',
      p.hours ? (p.estimate ? 'est. hours' : 'hours')
              : (p.state === 'missing' ? 'none'
                 : (p.state === 'off' ? 'not working' : 'no data'))));
    head.appendChild(fig);
    box.appendChild(head);

    var body = p.line || p.tasks.slice(0, 6).join('  ');
    if (body) box.appendChild(make('p', 'work', body));
    if (p.note) box.appendChild(make('div', 'note', p.note));

    var foot = make('div', 'foot');
    // Said, not linked: the card around it is already the link, and a link
    // inside a link is invalid HTML.
    foot.appendChild(linked
      ? make('span', 'doc', 'Open One Stop Doc →')
      : make('span', 'nodoc', 'No doc link in the registry'));
    if (p.entries) {
      foot.appendChild(make('span', 'count',
        p.entries + (p.entries === 1 ? ' entry' : ' entries')));
    }
    box.appendChild(foot);
    return box;
  }

  function matching() {
    var q = search.value.trim().toLowerCase();
    return people.filter(function (p) {
      if (filter === 'attention' &&
          (p.state === 'clean' || p.state === 'off')) return false;
      if (filter === 'clear' && p.state !== 'clean') return false;
      return !q || p.haystack.indexOf(q) !== -1;
    });
  }

  function sorted(rows) {
    var how = order.value;
    return rows.slice().sort(function (a, b) {
      if (how === 'hours') {
        // Nobody with no hours at all should be buried under people who
        // logged two: an empty day is the emptiest day there is.
        var x = a.hoursValue === null ? -1 : a.hoursValue;
        var y = b.hoursValue === null ? -1 : b.hoursValue;
        if (x !== y) return x - y;
      } else if (how === 'name') {
        return a.name.localeCompare(b.name);
      } else if (RANK[a.state] !== RANK[b.state]) {
        return RANK[a.state] - RANK[b.state];
      }
      return a.name.localeCompare(b.name);
    });
  }

  function draw() {
    var rows = sorted(matching());
    list.textContent = '';
    rows.forEach(function (p) { list.appendChild(card(p)); });
    empty.hidden = rows.length > 0;
    shown.textContent = rows.length === people.length
      ? people.length + (people.length === 1 ? ' person' : ' people')
      : rows.length + ' of ' + people.length;
  }

  tabs.forEach(function (t) {
    t.addEventListener('click', function () {
      tabs.forEach(function (o) { o.classList.remove('on'); });
      t.classList.add('on');
      filter = t.getAttribute('data-filter');
      draw();
    });
  });
  search.addEventListener('input', draw);
  order.addEventListener('change', draw);
  search.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') { search.value = ''; draw(); }
  });

  draw();
})();
"""


def digest_page(manager_name, entries, day: date, company: str,
                full_day=FULL_DAY_HOURS, insight=None) -> str:
    """One manager's team for one day, as a page they can search and filter."""
    try:
        full_day = float(full_day)
    except (TypeError, ValueError):
        full_day = FULL_DAY_HOURS

    # Their own team's fortnight and their own team's people — a manager's
    # page answering a question about somebody else's team would be worse
    # than it answering none. Both graphs are drawn in the browser, on
    # demand, from this payload.
    insight_json = json.dumps(insight or {"days": [], "people": []},
                              ensure_ascii=False)
    insight_json = (insight_json.replace("<", "\\u003c")
                    .replace(">", "\\u003e"))
    frame = insights.FRAME if insight else ""
    tools = insights.html("this team", graphs=bool(insight))
    palette = insights.root_block(LIGHT, DARK)

    people = [_person(e, full_day) for e in entries]
    counts = {"missing": 0, "flagged": 0, "broken": 0, "clean": 0, "off": 0}
    for person in people:
        counts[person["state"]] += 1
    attention = counts["missing"] + counts["flagged"] + counts["broken"]
    # Nobody who was not working counts towards the day's expectation.
    expected = len(people) - counts["off"]

    total_hours = sum(p["hoursValue"] or 0 for p in people)
    logged = len([p for p in people if p["state"] in ("clean", "flagged")])

    teams = {e.person.team for e in entries if e.person.team}
    if len(teams) == 1:
        title = teams.pop()
    elif manager_name:
        title = f"{manager_name}’s team"
    else:
        title = "Your team"

    facts = [day.strftime("%A %d %B %Y")]
    if manager_name:
        facts.append(f"managed by {manager_name}")
    facts.append(f"{len(people)} {'person' if len(people) == 1 else 'people'}"
                 f" on the roster")
    if counts["off"]:
        facts.append(f"{counts['off']} not working")

    # The spotlight: the longest-running absence, else the worst flag.
    spot = None
    for state in ("missing", "broken", "flagged"):
        for entry, person in zip(entries, people):
            if person["state"] == state:
                spot = (entry, person)
                break
        if spot:
            break

    spotlight = ""
    if spot:
        _, person = spot
        # The spotlight explains this person; the card below must not repeat
        # the same sentence a few centimetres away.
        person["note"] = ""
        why = person["note"] or ("Nothing logged today."
                                 if person["state"] == "missing"
                                 else "Worth a look before the day closes.")
        tone = RED if person["state"] == "missing" else (
            GOLD if person["state"] == "flagged" else STONE)
        tint = RED_TINT if person["state"] == "missing" else (
            GOLD_TINT if person["state"] == "flagged" else TRACK)
        edge = RED_EDGE if person["state"] == "missing" else (
            GOLD_EDGE if person["state"] == "flagged" else EDGE)
        button = ""
        if person["doc"].lower().startswith(("http://", "https://")):
            button = (f'<a class="spot-btn" href="{_attr(person["doc"])}" '
                      f'target="_blank" rel="noopener">'
                      f'Open their One Stop Doc</a>')
        spotlight = f"""<aside class="spot"
   style="background:{tint};border-color:{edge}">
  <div class="spot-label" style="color:{tone}">Needs you today</div>
  <h2 class="spot-name">{_text(person['name'])}</h2>
  <p class="spot-why">{_text(why)}</p>
  {button}
</aside>"""

    legend = []
    if counts["clean"]:
        legend.append((GREEN, f"{counts['clean']} all clear"))
    if counts["flagged"]:
        legend.append((GOLD_SOFT, f"{counts['flagged']} worth a look"))
    if counts["missing"] or counts["broken"]:
        legend.append((RED_SOFT,
                       f"{counts['missing'] + counts['broken']} nothing logged"))
    if counts["off"]:
        legend.append((FAINT, f"{counts['off']} not working"))
    legend_html = "".join(
        f'<span class="key"><i style="background:{c}"></i>{_text(t)}</span>'
        for c, t in legend) if len(legend) > 1 else ""

    bar = ""
    total = expected
    if total:
        segs, used = "", 0
        parts = [(counts["clean"], GREEN), (counts["flagged"], GOLD_SOFT),
                 (counts["missing"] + counts["broken"], RED_SOFT)]
        parts = [(n, c) for n, c in parts if n]
        for i, (n, colour) in enumerate(parts):
            width = (100 - used) if i == len(parts) - 1 else round(100 * n / total)
            used += width
            segs += f'<span style="width:{width}%;background:{colour}"></span>'
        bar = f'<div class="bar">{segs}</div>'

    # The data goes in as JSON, with the two characters that could end the
    # script tag early escaped. Nothing here is ever treated as HTML.
    payload = json.dumps({"people": people}, ensure_ascii=False)
    payload = payload.replace("<", "\\u003c").replace(">", "\\u003e")

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_text(title)} — worklog {day.isoformat()}</title>
<style>
{palette}
  *{{box-sizing:border-box}}
  body{{margin:0;background:{PAPER};color:{TEXT};font-family:{FONT};
       -webkit-font-smoothing:antialiased}}
  .wrap{{max-width:1080px;margin:0 auto;padding:26px 18px 44px}}
  .mast{{background:{CARD};border:1px solid {EDGE};border-radius:20px;
         padding:24px 28px 26px}}
  .eyebrow{{font-size:10px;font-weight:700;letter-spacing:.16em;
            text-transform:uppercase;color:{FAINT}}}
  .eyebrow i{{display:inline-block;width:16px;height:2px;background:{TITLE};
              vertical-align:middle;margin-right:9px}}
  .mast-row{{display:flex;justify-content:space-between;align-items:flex-start;
             gap:24px;margin-top:12px;flex-wrap:wrap}}
  h1{{margin:0;font-size:32px;line-height:36px;letter-spacing:-.6px;
      color:{TITLE}}}
  .facts{{margin:9px 0 0;font-size:13px;color:{MUTED}}}
  .figs{{display:flex;gap:26px}}
  .fig-big{{font-size:30px;font-weight:800;line-height:30px;color:{TITLE}}}
  .fig-big small{{font-size:17px;color:{FAINT};font-weight:700}}
  .fig-lbl{{font-size:9px;font-weight:700;letter-spacing:.12em;
            text-transform:uppercase;color:{FAINT};padding-top:5px}}
  .bar{{display:flex;gap:4px;margin:20px 0 0}}
  .bar span{{height:9px;border-radius:5px}}
  .keys{{margin-top:12px;font-size:12px;color:{MUTED}}}
  .key{{margin-right:18px}}
  .key i{{display:inline-block;width:8px;height:8px;border-radius:50%;
          margin-right:7px}}
  .cols{{display:grid;grid-template-columns:300px 1fr;gap:20px;margin-top:22px;
         align-items:start}}
  .spot{{border:1px solid;border-radius:18px;padding:20px 22px 22px}}
  .spot-label{{font-size:10px;font-weight:700;letter-spacing:.13em;
               text-transform:uppercase}}
  .spot-name{{margin:9px 0 0;font-size:22px;letter-spacing:-.3px}}
  .spot-why{{margin:9px 0 0;font-size:14px;line-height:22px;color:{MUTED}}}
  .spot-btn{{display:block;margin-top:16px;background:{RED};color:{PILL_INK};
             text-align:center;font-size:13.5px;font-weight:700;
             text-decoration:none;padding:12px 18px;border-radius:11px}}
  .panel{{background:{CARD};border:1px solid {EDGE};border-radius:18px;
          padding:16px;margin-top:16px}}
  #q{{width:100%;font:14px/1.4 inherit;color:{TEXT};padding:11px 13px;
      border:1px solid {EDGE};border-radius:11px;background:{TRACK}}}
  #q:focus{{outline:2px solid {GREEN};outline-offset:1px}}
  .tab{{display:flex;justify-content:space-between;width:100%;margin-top:9px;
        font:600 14px/1.2 inherit;color:{TEXT};background:{TRACK};
        border:1px solid transparent;border-radius:11px;padding:12px 14px;
        cursor:pointer;text-align:left}}
  .tab:hover{{border-color:{EDGE}}}
  .tab.on{{background:{PILL};color:{PILL_INK}}}
  .tab b{{font-weight:700;color:{FAINT}}}
  .tab.on b{{color:var(--pill-accent)}}
  .ord{{margin-top:16px;font-size:10px;font-weight:700;letter-spacing:.12em;
        text-transform:uppercase;color:{FAINT}}}
  select{{width:100%;margin-top:7px;font:14px/1.2 inherit;color:{TEXT};
          padding:11px 12px;border:1px solid {EDGE};border-radius:11px;
          background:{TRACK}}}
  .shown{{margin-top:12px;font-size:11.5px;color:{FAINT}}}
  .card{{display:block;color:inherit;text-decoration:none;min-width:0;
        overflow-wrap:anywhere;
         background:{CARD};border:1px solid {EDGE};border-left:5px solid {GREEN};
         border-radius:16px;padding:18px 20px 19px;margin-bottom:14px}}
  .card.linked{{cursor:pointer;transition:transform .12s ease,
                box-shadow .12s ease}}
  .card.linked:hover{{transform:translateY(-2px);
                      box-shadow:0 6px 20px rgba(34,48,58,.10)}}
  .card.linked:focus-visible{{outline:2px solid {TITLE};outline-offset:2px}}
  .card.missing{{background:{RED_TINT};border-color:{RED_EDGE};
                 border-left-color:{RED}}}
  .card.flagged{{background:{GOLD_TINT};border-color:{GOLD_EDGE};
                 border-left-color:{GOLD}}}
  .card.broken{{background:{TRACK};border-left-color:{STONE}}}
  /* Leave is grey: not a warning, not a win — a day nobody expected. */
  .card.off{{background:{TRACK};border-left-color:{FAINT}}}
  .off .mono{{background:{EDGE};color:{MUTED}}}
  .off .status{{color:{MUTED}}}
  .head{{display:flex;gap:14px;align-items:flex-start}}
  .mono{{flex:0 0 44px;height:44px;border-radius:12px;background:{GREEN};
         color:{PILL_INK};font-size:17px;font-weight:700;display:flex;
         align-items:center;justify-content:center}}
  .missing .mono{{background:{RED}}} .flagged .mono{{background:{GOLD}}}
  .broken .mono{{background:{STONE}}}
  .who{{flex:1 1 auto;min-width:0}}
  .nameline{{display:flex;align-items:center;gap:9px;flex-wrap:wrap}}
  .name{{font-size:17px;font-weight:700}}
  .chip{{font-size:10px;font-weight:700;letter-spacing:.09em;
         text-transform:uppercase;color:{PILL_INK};background:{GREEN_SOFT};
         border-radius:6px;padding:3px 9px}}
  .missing .chip{{background:{RED_SOFT}}} .flagged .chip{{background:{GOLD_SOFT}}}
  .broken .chip{{background:{STONE_SOFT}}}
  .status{{margin-top:5px;font-size:13px;font-weight:700;color:{GREEN}}}
  .missing .status{{color:{RED}}} .flagged .status{{color:{GOLD}}}
  .broken .status{{color:{MUTED}}}
  .fig{{flex:0 0 auto;text-align:right}}
  .big{{font-size:27px;font-weight:700;line-height:28px;color:{GREEN}}}
  .missing .big,.broken .big{{color:{FAINT}}}
  .flagged .big{{color:{GOLD}}}
  .big.short{{color:{RED}}}
  .unit{{font-size:9px;font-weight:700;letter-spacing:.11em;
         text-transform:uppercase;color:{FAINT};padding-top:5px}}
  /* Worklog text comes from people and often carries a bare URL, which
     has nowhere to break and walks out of the side of the card. */
  .work{{margin:12px 0 0;font-size:14px;line-height:22px;color:{MUTED};
        overflow-wrap:anywhere;word-break:break-word}}
  .note{{margin-top:13px;background:{CARD};border:1px solid {EDGE};
         border-radius:12px;padding:12px 15px;font-size:12.5px;line-height:19px;
         color:{MUTED}}}
  .foot{{margin-top:14px;font-size:12.5px}}
  .doc{{color:{TITLE};font-weight:700;text-decoration:none}}
  .doc:hover{{text-decoration:underline}}
  .nodoc{{color:{FAINT}}}
  .count{{color:{FAINT};padding-left:12px}}
  #empty{{background:{CARD};border:1px dashed {EDGE};border-radius:16px;
          padding:28px;text-align:center;font-size:14px;color:{MUTED}}}
  footer{{margin-top:22px;font-size:11.5px;line-height:19px;color:{FAINT}}}
  @media (max-width:820px){{ .cols{{grid-template-columns:1fr}} }}
  .mast-tools{{display:flex;justify-content:space-between;
               align-items:flex-start;gap:16px}}
{insights.CSS}
</style></head>
<body>
<div class="wrap">

  <header class="mast">
    <div class="mast-tools">
      <div class="eyebrow"><i></i>{_text(company)} &middot; nightly digest</div>
      {tools}
    </div>
    <div class="mast-row">
      <div>
        <h1>{_text(title)}</h1>
        <p class="facts">{_text('  ·  '.join(facts))}</p>
      </div>
      <div class="figs">
        <div><div class="fig-big">{logged}<small>/{expected}</small></div>
             <div class="fig-lbl">logged today</div></div>
        <div><div class="fig-big" style="color:{TEXT}">{total_hours:g}<small>h</small></div>
             <div class="fig-lbl">recorded</div></div>
      </div>
    </div>
    {bar}
    <div class="keys">{legend_html}</div>
  </header>

  {frame}

  <div class="cols">
    <div>
      {spotlight}
      <div class="panel">
        <input id="q" type="search" placeholder="Search people or work"
               autocomplete="off">
        <button class="tab on" data-filter="attention">Needs a look
          <b>{attention}</b></button>
        <button class="tab" data-filter="all">Everyone
          <b>{len(people)}</b></button>
        <button class="tab" data-filter="clear">All clear
          <b>{counts['clean']}</b></button>
        <div class="ord">Sort the list by</div>
        <select id="order">
          <option value="attention">Status &mdash; worst first</option>
          <option value="hours">Hours &mdash; fewest first</option>
          <option value="name">Name &mdash; A to Z</option>
        </select>
        <div class="shown" id="shown"></div>
      </div>
      <footer>
        {_text((manager_name + ' manages this team. ') if manager_name else '')}
        Built from the docs on {_text(day.strftime('%d %B %Y'))}; works offline.
      </footer>
    </div>

    <main>
      <div id="list"></div>
      <div id="empty" hidden>Nobody matches that.</div>
    </main>
  </div>
</div>
<script type="application/json" id="insight">{insight_json}</script>
<script type="application/json" id="data">{payload}</script>
<script>{_SCRIPT}</script>
<script>{insights.SCRIPT}</script>
</body></html>"""


def _text(value) -> str:
    """Escape for text content. Server-rendered strings only — everything the
    employees wrote goes through the JSON payload instead."""
    return (str(value or "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;"))


def _attr(value) -> str:
    return _text(value).replace('"', "&quot;")