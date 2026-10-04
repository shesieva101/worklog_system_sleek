"""The settings button, and everything it opens.

Both attachments got a fortnight strip bolted to the top of them, which was
the wrong place: it is the first thing you see every single morning, and most
mornings it is not what you came for. So it moves behind a button, along with
the other thing people always want from a page like this and never get from
an email: a dark version.

What the button opens:

  Appearance   light or dark, applied to the whole page at once
  Graphs       hidden (the default), the bar chart, or the map

There was a "Save as PDF" here and it has been taken out. A PDF of this page
is a picture of it: every One Stop Doc link stops working, which is the one
thing the attachment exists to give you. A dead board that looks like a live
one is worse than no board. The print stylesheet stays — somebody will hit
Ctrl+P eventually and it should not look broken — but nothing invites it.

The Graphs choice only appears where the graphs can actually be drawn. On the
HR board that is the front page: a team page is one team's people, and the
fortnight and the map are the whole company's. Rather than offer a control
that quietly does nothing, the group hides itself and comes back when you do.

The two graphs answer different questions and neither replaces the other:

  the BAR CHART is the company over time — is this getting better or worse.
    Hovering a bar gives the percentage and the counts; clicking one names
    the people behind it, which is the bit an email can never do.
  the MAP is the people at one moment. Across: how often they log. Up: how
    long their days are when they do. Those two being separate axes is the
    entire point — "skips days" and "logs three-hour days" look identical on
    a list and sit in opposite corners here.

Everything is drawn in the browser from one JSON payload, using textContent
rather than innerHTML, so nothing a person typed into a worklog can ever
become markup. There is no network call and no storage: the file behaves the
same on a plane as it does in the office.

Colours come from the page it is dropped into, through CSS variables that
both attachments declare. That is also what makes the dark switch a single
attribute rather than a second stylesheet.
"""

# The variables every page hosting this panel must declare, in both themes.
CONTRACT = ("page", "card", "edge", "ink", "muted", "faint", "link",
            "good", "ok", "bad", "track", "gap",
            "tint-good", "tint-ok", "tint-bad",
            "edge-good", "edge-ok", "edge-bad",
            "pill", "pill-ink", "pill-accent")


def root_block(light: dict, dark: dict) -> str:
    """The palette, twice: once as declared, once for the dark switch.

    CONTRACT is the floor, not the ceiling: every page must declare those
    names, and a page may add its own on top — the board has a colour for
    the manager's card that nothing else needs. An extra is only emitted
    when BOTH palettes carry it, because a token declared in one and not
    the other is a colour that quietly disappears in the other theme, and
    the theme it disappears from is the one nobody looks at.
    """
    missing = [n for n in CONTRACT if n not in light or n not in dark]
    if missing:
        raise KeyError("palette is missing " + ", ".join(missing))
    names = list(CONTRACT) + sorted((set(light) & set(dark)) - set(CONTRACT))

    def block(selector, colours):
        pairs = "".join(f"--{name}:{colours[name]};" for name in names)
        return f"{selector}{{{pairs}}}"
    return (block(":root", light) + "\n"
            + block('[data-theme="dark"]', dark))


CSS = """
  /* ---- the settings button and its menu ---- */
  /* This panel gets dropped into whatever corner of a page will have it, and
     the first place it landed was inside a masthead label styled
     `text-transform:uppercase; letter-spacing:.16em` — with a rule of its own
     turning every <i> into a 16px green dash. The menu came out SHOUTING,
     and the two emphasised words in the note became floating underlines.
     So the panel states its own typography rather than inheriting any. */
  .tools,.tools *{text-transform:none;letter-spacing:normal;font-style:normal;
                  text-align:left}
  .tools{position:relative;font-size:13px;line-height:1.45;font-weight:400}
  .tool-btn{display:inline-flex;align-items:center;gap:7px;font:inherit;
            font-size:12.5px;font-weight:600;color:var(--muted);cursor:pointer;
            background:var(--card);border:1px solid var(--edge);
            border-radius:9px;padding:7px 12px}
  .tool-btn:hover{color:var(--ink);border-color:var(--muted)}
  .tool-btn svg{width:14px;height:14px;fill:none;stroke:currentColor;
                stroke-width:1.7}
  .tool-menu{position:absolute;right:0;top:calc(100% + 8px);z-index:40;
             width:262px;background:var(--card);border:1px solid var(--edge);
             border-radius:13px;padding:15px 16px;
             box-shadow:0 14px 40px rgba(10,20,26,.16)}
  .tool-grp + .tool-grp{margin-top:15px;padding-top:14px;
                        border-top:1px solid var(--edge)}
  .tool-lbl{font-size:10px;font-weight:700;letter-spacing:.13em !important;
            text-transform:uppercase !important;color:var(--faint);
            margin-bottom:8px}
  .seg{display:flex;gap:3px;background:var(--track);border-radius:8px;
       padding:3px}
  .seg button{flex:1;font:inherit;font-size:12px;color:var(--muted);
              background:transparent;border:0;border-radius:6px;padding:6px 4px;
              cursor:pointer;white-space:nowrap}
  .seg button.on{background:var(--card);color:var(--ink);font-weight:600;
                 box-shadow:0 1px 2px rgba(0,0,0,.10)}
  .tool-note{margin:8px 0 0;font-size:11px;line-height:16px;color:var(--faint)}
  /* <em>, not <i>: an <i> is a hook every design uses for something else. */
  .tool-note em{font-style:italic !important;color:var(--muted)}

  /* ---- the graphs ---- */
  .graphs{background:var(--card);border:1px solid var(--edge);
          border-radius:14px;padding:18px 20px 20px;margin-bottom:20px}
  .g-head{display:flex;justify-content:space-between;align-items:baseline;
          gap:14px;margin-bottom:14px}
  .g-head h2{margin:0;font-size:14px;letter-spacing:-.1px;color:var(--ink)}
  .g-head p{margin:3px 0 0;font-size:12px;color:var(--muted)}
  .g-hint{font-size:11px;color:var(--faint);text-align:right;flex:0 0 auto}

  .bars{display:flex;align-items:flex-end;gap:5px;height:104px}
  .bcol{flex:1;height:100%;display:flex;align-items:flex-end;cursor:pointer;
        background:var(--track);border-radius:4px;position:relative;
        transition:opacity .12s ease}
  .bcol.void{background:transparent}
  .bcol:hover{opacity:.75}
  .bcol.picked{outline:2px solid var(--link);outline-offset:2px}
  .bfill{width:100%;border-radius:4px}
  .bfill.good{background:var(--good)}
  .bfill.ok{background:var(--ok)}
  .bfill.bad{background:var(--bad)}
  .bfill.nil{background:var(--gap)}
  .blbl{display:flex;gap:5px;margin-top:7px}
  .blbl span{flex:1;text-align:center;font-size:10px;line-height:13px;
             color:var(--muted)}
  .blbl span.wk{color:var(--faint)}
  .blbl b{display:block;font-size:9px;font-weight:400;color:var(--faint)}
  .bread{margin:12px 0 0;font-size:12.5px;color:var(--muted)}
  .bread b{color:var(--ink);font-weight:600}

  .detail{margin-top:14px;padding-top:14px;border-top:1px solid var(--edge)}
  .detail h3{margin:0 0 2px;font-size:13.5px;color:var(--ink)}
  .detail .sum{margin:0 0 12px;font-size:12px;color:var(--muted)}
  .dgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));
         gap:12px}
  .dbox{border:1px solid var(--edge);border-radius:10px;padding:11px 12px}
  .dbox.missed{border-color:var(--tint-bad);background:var(--tint-bad)}
  .dbox.away{background:var(--track)}
  .dbox h4{margin:0 0 7px;font-size:11px;font-weight:700;letter-spacing:.08em;
           text-transform:uppercase;color:var(--muted)}
  .dbox.missed h4{color:var(--bad)}
  .dbox ul{margin:0;padding:0;list-style:none}
  .dbox li{font-size:12.5px;line-height:19px;color:var(--ink)}
  .dbox p{margin:0;font-size:12px;color:var(--faint)}

  /* ---- the map ---- */
  .mapwrap{display:grid;grid-template-columns:1fr 250px;gap:16px;
           align-items:start}
  .plot{position:relative;height:330px;margin:8px 0 0 62px;
        border-left:1px solid var(--edge);border-bottom:1px solid var(--edge)}
  .zone{position:absolute;width:50%;height:50%}
  .zone span{position:absolute;font-size:10px;letter-spacing:.07em;
             text-transform:uppercase;color:var(--faint)}
  .z-tl{left:0;top:0}      .z-tl span{left:9px;top:8px}
  .z-tr{right:0;top:0}     .z-tr span{right:9px;top:8px}
  .z-bl{left:0;bottom:0}   .z-bl span{left:9px;bottom:8px}
  .z-br{right:0;bottom:0}  .z-br span{right:9px;bottom:8px}
  .z-bl{background:linear-gradient(45deg,var(--tint-bad),transparent 72%)}
  .z-br{background:linear-gradient(315deg,var(--tint-ok),transparent 72%)}
  .z-tl{background:linear-gradient(135deg,var(--tint-ok),transparent 78%)}
  .z-tr{background:linear-gradient(225deg,var(--tint-good),transparent 78%)}
  .mid{position:absolute;background:var(--edge)}
  .mid.v{left:50%;top:0;bottom:0;width:1px}
  .mid.h{top:50%;left:0;right:0;height:1px}
  .dot{position:absolute;width:30px;height:30px;margin:-15px 0 0 -15px;
       border-radius:50%;display:flex;align-items:center;justify-content:center;
       font-size:10.5px;font-weight:700;cursor:pointer;border:2px solid var(--card);
       box-shadow:0 1px 3px rgba(0,0,0,.16);transition:transform .12s ease}
  .dot:hover,.dot.picked{transform:scale(1.2);z-index:6}
  .dot.good{background:var(--tint-good);color:var(--good)}
  .dot.ok{background:var(--tint-ok);color:var(--ok)}
  .dot.bad{background:var(--tint-bad);color:var(--bad)}
  .axis-y{position:absolute;left:-104px;top:50%;width:190px;margin-left:-95px;
          transform:rotate(-90deg);text-align:center;font-size:10px;
          letter-spacing:.09em;text-transform:uppercase;color:var(--faint)}
  .axis-x{text-align:center;margin:22px 0 0 62px;font-size:10px;
          letter-spacing:.09em;text-transform:uppercase;color:var(--faint)}
  .tick{position:absolute;font-size:10px;color:var(--faint)}
  .mcard{border:1px solid var(--edge);border-radius:12px;padding:14px 15px;
         background:var(--card)}
  .mcard .mono{display:inline-flex;align-items:center;justify-content:center;
               width:32px;height:32px;border-radius:9px;background:var(--track);
               color:var(--ink);font-size:11.5px;font-weight:700}
  .mcard h3{margin:9px 0 0;font-size:14.5px;color:var(--ink)}
  .mcard .st{margin:3px 0 0;font-size:12px;color:var(--muted)}
  .mcard dl{margin:12px 0 0;display:grid;grid-template-columns:1fr auto;
            gap:5px 10px;font-size:12px}
  .mcard dt{color:var(--muted)}
  .mcard dd{margin:0;color:var(--ink);font-weight:600;text-align:right}
  .mcard a{display:inline-block;margin-top:12px;font-size:12px;
           color:var(--link);text-decoration:none}
  .mcard a:hover{text-decoration:underline}
  .mcard .hint{font-size:12.5px;color:var(--faint);margin:0}
  @media (max-width:820px){ .mapwrap{grid-template-columns:1fr} }

  /* ---- the hover bubble, shared by both graphs ---- */
  .tip{position:fixed;z-index:90;pointer-events:none;background:var(--ink);
       color:var(--card);font-size:11.5px;line-height:17px;padding:7px 10px;
       border-radius:8px;box-shadow:0 8px 22px rgba(10,20,26,.26);
       max-width:230px}
  .tip b{color:var(--card)}
  .tip i{font-style:normal;opacity:.72}

  /* ---- printing ---- */
  @media print{
    .tools,.tool-menu,.tip,.panel,.back,footer{display:none !important}
    body{background:#fff !important}
    .page{display:block !important}
    .graphs,.card,.dbox,.team{break-inside:avoid}
    .wrap{max-width:none;padding:0}
    a[href]:after{content:""}
  }
"""


def html(scope: str = "the company", graphs: bool = True) -> str:
    """The button and its menu.

    `graphs` is False where there is nothing to draw — a control that does
    nothing when pressed is worse than a control that is not there.
    """
    graph_group = f"""
      <div class="tool-grp" id="grp-graph">
        <div class="tool-lbl">Graphs</div>
        <div class="seg" id="seg-graph">
          <button data-val="off" class="on">Hidden</button>
          <button data-val="bar">Bar chart</button>
          <button data-val="map">Map</button>
        </div>
        <p class="tool-note">The bar chart is how much of {scope} logged, day
          by day. The map plots how <em>often</em> each person logs against how
          <em>long</em> their days are.</p>
      </div>""" if graphs else ""

    return f"""
  <div class="tools">
    <button class="tool-btn" id="tool-open" aria-expanded="false"
            aria-controls="tool-menu">
      <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12"
        r="3"></circle><path d="M19.4 15a1.6 1.6 0 0 0 .3 1.8l.1.1a2 2 0 1 1
        -2.8 2.8l-.1-.1a1.6 1.6 0 0 0-1.8-.3 1.6 1.6 0 0 0-1 1.5V21a2 2 0 1 1
        -4 0v-.1A1.6 1.6 0 0 0 9 19.4a1.6 1.6 0 0 0-1.8.3l-.1.1a2 2 0 1 1
        -2.8-2.8l.1-.1a1.6 1.6 0 0 0 .3-1.8 1.6 1.6 0 0 0-1.5-1H3a2 2 0 1 1
        0-4h.1A1.6 1.6 0 0 0 4.6 9a1.6 1.6 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1
        2.8-2.8l.1.1a1.6 1.6 0 0 0 1.8.3H9a1.6 1.6 0 0 0 1-1.5V3a2 2 0 1 1
        4 0v.1a1.6 1.6 0 0 0 1 1.5 1.6 1.6 0 0 0 1.8-.3l.1-.1a2 2 0 1 1
        2.8 2.8l-.1.1a1.6 1.6 0 0 0-.3 1.8V9a1.6 1.6 0 0 0 1.5 1H21a2 2 0 1 1
        0 4h-.1a1.6 1.6 0 0 0-1.5 1z"></path></svg>
      Settings
    </button>
    <div class="tool-menu" id="tool-menu" hidden>
      <div class="tool-grp">
        <div class="tool-lbl">Appearance</div>
        <div class="seg" id="seg-theme">
          <button data-val="light" class="on">Light</button>
          <button data-val="dark">Dark</button>
        </div>
      </div>{graph_group}
    </div>
  </div>"""


FRAME = """
  <section class="graphs" id="graphs" hidden>
    <div id="g-bar" hidden></div>
    <div id="g-map" hidden></div>
  </section>"""


SCRIPT = r"""
(function () {
  var node = document.getElementById('insight');
  if (!node) return;
  var DATA = JSON.parse(node.textContent);
  var root = document.documentElement;

  // Everything on this page is built with textContent, never innerHTML:
  // names and worklog text are written by people and must stay text.
  function make(tag, cls, text) {
    var el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text !== undefined && text !== null) el.textContent = text;
    return el;
  }
  function pct(n) { return Math.round(n * 100) + '%'; }

  /* ------------------------------------------------ the hovering bubble */
  var tip = make('div', 'tip');
  tip.style.display = 'none';
  document.body.appendChild(tip);

  function showTip(html_free_lines, event) {
    tip.textContent = '';
    html_free_lines.forEach(function (line, i) {
      if (i) tip.appendChild(document.createElement('br'));
      var span = make('span', i ? 'i' : '', line);
      if (!i) { var b = make('b', '', line); tip.appendChild(b); return; }
      tip.appendChild(span);
    });
    tip.style.display = 'block';
    moveTip(event);
  }
  function moveTip(event) {
    var pad = 14, w = tip.offsetWidth, h = tip.offsetHeight;
    var x = event.clientX + pad, y = event.clientY - h - pad;
    if (x + w > window.innerWidth - 8) x = event.clientX - w - pad;
    if (y < 8) y = event.clientY + pad;
    tip.style.left = x + 'px';
    tip.style.top = y + 'px';
  }
  function hideTip() { tip.style.display = 'none'; }

  /* ---------------------------------------------------- the bar chart */
  var BAR_H = 104;

  function drawBars() {
    var host = document.getElementById('g-bar');
    host.textContent = '';
    var days = DATA.days || [];
    var real = days.filter(function (d) { return d.share !== null; });
    if (!real.length) {
      host.appendChild(make('p', 'bread',
        'Nothing has been recorded yet, so there is no trend to draw.'));
      return;
    }

    var head = make('div', 'g-head');
    var left = make('div', '');
    left.appendChild(make('h2', '', 'Logging, last ' + days.length + ' days'));
    left.appendChild(make('p', '',
      'How much of the roster wrote a worklog, day by day.'));
    head.appendChild(left);
    head.appendChild(make('div', 'g-hint',
      'Hover for the numbers · click a day for the names'));
    host.appendChild(head);

    var row = make('div', 'bars');
    var labels = make('div', 'blbl');
    var picked = null;

    days.forEach(function (d) {
      var col = make('div', 'bcol' + (d.share === null ? ' void' : ''));
      var tone = d.share === null ? 'nil'
               : d.share >= 0.999 ? 'good'
               : d.share >= 0.6 ? 'ok' : 'bad';
      var fill = make('div', 'bfill ' + tone);
      fill.style.height = (d.share === null ? 3
                           : Math.max(5, Math.round(d.share * BAR_H))) + 'px';
      col.appendChild(fill);

      col.addEventListener('mouseenter', function (e) {
        showTip(d.share === null
          ? [d.label, 'The job did not run — no reading for this day']
          : [d.label + ' · ' + pct(d.share),
             d.logged + ' of ' + d.expected + ' logged'
             + (d.away ? ' · ' + d.away + ' away' : '')], e);
      });
      col.addEventListener('mousemove', moveTip);
      col.addEventListener('mouseleave', hideTip);
      col.addEventListener('click', function () {
        if (picked) picked.classList.remove('picked');
        if (picked === col) { picked = null; drawDetail(host, null); return; }
        picked = col;
        col.classList.add('picked');
        drawDetail(host, d);
      });
      row.appendChild(col);

      var when = new Date(d.date + 'T00:00:00');
      var label = make('span', d.weekend ? 'wk' : '',
                       d.label.slice(0, 1));
      if (when.getDay() === 1) label.appendChild(make('b', '', when.getDate()));
      labels.appendChild(label);
    });

    host.appendChild(row);
    host.appendChild(labels);

    var logged = 0, expected = 0, worst = null;
    real.forEach(function (d) {
      logged += d.logged; expected += d.expected;
      if (!worst || d.share < worst.share) worst = d;
    });
    var read = make('p', 'bread');
    read.appendChild(make('b', '', pct(expected ? logged / expected : 0)));
    read.appendChild(document.createTextNode(
      ' logged across these ' + days.length + ' days'
      + (worst && worst.share < 0.999
         ? ' · weakest day ' + worst.label + ' at ' + pct(worst.share)
         : ' · every recorded day complete')));
    host.appendChild(read);
    host.appendChild(make('div', 'detail-slot'));
  }

  function drawDetail(host, day) {
    var slot = host.querySelector('.detail-slot');
    slot.textContent = '';
    if (!day) return;

    var box = make('div', 'detail');
    box.appendChild(make('h3', '', day.label));
    box.appendChild(make('p', 'sum', day.share === null
      ? 'The job did not run on this day, so nobody was recorded either way.'
      : day.logged + ' of ' + day.expected + ' logged (' + pct(day.share) + ')'
        + (day.away ? ' · ' + day.away + ' not working' : '')));

    var grid = make('div', 'dgrid');
    [['missed', 'Nothing logged', day.who.missed],
     ['away', 'Not working', day.who.away],
     ['broken', 'Could not be read', day.who.broken],
     ['logged', 'Logged', day.who.logged]].forEach(function (part) {
      var names = part[2] || [];
      if (!names.length) return;
      var cell = make('div', 'dbox ' + part[0]);
      cell.appendChild(make('h4', '', part[1] + ' · ' + names.length));
      var list = make('ul', '');
      names.forEach(function (n) { list.appendChild(make('li', '', n)); });
      cell.appendChild(list);
      grid.appendChild(cell);
    });
    if (!grid.children.length) {
      grid.appendChild(make('p', 'hint', 'No names were recorded.'));
    }
    box.appendChild(grid);
    slot.appendChild(box);
  }

  /* --------------------------------------------------------- the map */
  function drawMap() {
    var host = document.getElementById('g-map');
    host.textContent = '';
    var people = (DATA.people || []).filter(function (p) {
      return p.rate !== null;
    });
    if (people.length < 2) {
      host.appendChild(make('p', 'bread',
        'The map needs a few days of history behind it. Come back once the '
        + 'Archive has more than a day or two in it.'));
      return;
    }

    var head = make('div', 'g-head');
    var left = make('div', '');
    left.appendChild(make('h2', '', 'Who needs a word, and why'));
    left.appendChild(make('p', '',
      'Across: how many of the last ' + DATA.window
      + ' working days they logged. Up: hours on the days they did.'));
    head.appendChild(left);
    head.appendChild(make('div', 'g-hint', 'Click a dot for the person'));
    host.appendChild(head);

    var top = Math.max(9, Math.ceil(Math.max.apply(null,
      people.map(function (p) { return p.avgHours || 0; }))));

    var wrap = make('div', 'mapwrap');
    var leftCol = make('div', '');
    var plot = make('div', 'plot');

    [['z-tl', 'Working, not logging'], ['z-tr', 'Steady'],
     ['z-bl', 'Needs a word'], ['z-br', 'Logging thin days']]
      .forEach(function (z) {
        var zone = make('div', 'zone ' + z[0]);
        zone.appendChild(make('span', '', z[1]));
        plot.appendChild(zone);
      });
    plot.appendChild(make('div', 'mid v'));
    plot.appendChild(make('div', 'mid h'));
    plot.appendChild(make('div', 'axis-y', 'Hours per logged day →'));

    [[top + 'h', 'top:-7px'], [Math.round(top / 2) + 'h', 'top:50%;margin-top:-7px'],
     ['0h', 'bottom:-7px']].forEach(function (t) {
      var mark = make('div', 'tick', t[0]);
      mark.style.cssText = 'left:-30px;' + t[1];
      plot.appendChild(mark);
    });
    [['0', 'left:0'], [DATA.window + '/' + DATA.window, 'right:0']]
      .forEach(function (t) {
        var mark = make('div', 'tick', t[0]);
        mark.style.cssText = 'bottom:-20px;' + t[1];
        plot.appendChild(mark);
      });

    var card = make('div', 'mcard');
    card.appendChild(make('p', 'hint', 'Click a dot to see the person.'));
    leftCol.appendChild(plot);
    leftCol.appendChild(make('p', 'axis-x',
      'Days logged, last ' + DATA.window + ' working days →'));
    wrap.appendChild(leftCol);
    wrap.appendChild(card);
    host.appendChild(wrap);

    // Keep dots off the axes, then push apart anything that would overlap —
    // five people all doing fine must still read as five people. The plot is
    // measured rather than assumed: it is a different width on a laptop, a
    // phone and a printed page, and guessing puts everyone in a heap.
    var W = plot.clientWidth || 620, H = plot.clientHeight || 330, R = 18;
    var spots = people.map(function (p, i) {
      // Five people with identical numbers land on identical pixels, and the
      // push-apart below cannot separate points that are already the same
      // point — there is no direction to push in. A hair of deterministic
      // offset, spread round a circle, gives it one.
      var angle = i * 2.399963;
      return { x: 8 + p.rate * 84 + Math.cos(angle) * 0.7,
               y: 90 - ((p.avgHours || 0) / top) * 78 + Math.sin(angle) * 0.7 };
    });
    for (var pass = 0; pass < 60; pass++) {
      for (var a = 0; a < spots.length; a++) {
        for (var b = a + 1; b < spots.length; b++) {
          var dx = (spots[b].x - spots[a].x) * W / 100;
          var dy = (spots[b].y - spots[a].y) * H / 100;
          var dist = Math.sqrt(dx * dx + dy * dy) || 0.01;
          if (dist < R * 2) {
            var push = (R * 2 - dist) / 2 + 0.4;
            var ux = (dx / dist) * push / W * 100;
            var uy = (dy / dist) * push / H * 100;
            spots[a].x -= ux; spots[a].y -= uy;
            spots[b].x += ux; spots[b].y += uy;
          }
        }
      }
    }

    var dots = [];

    people.forEach(function (p, i) {
      var tone = p.rate >= 0.8 && (p.avgHours || 0) >= 5 ? 'good'
               : p.rate < 0.5 && (p.avgHours || 0) < 5 ? 'bad' : 'ok';
      var dot = make('div', 'dot ' + tone, p.initials);
      dot.style.left = Math.max(4, Math.min(96, spots[i].x)) + '%';
      dot.style.top = Math.max(13, Math.min(94, spots[i].y)) + '%';
      dot.addEventListener('mouseenter', function (e) {
        showTip([p.name, p.logged + ' of ' + p.possible + ' days logged'
                 + (p.avgHours ? ' · ' + p.avgHours + 'h a day'
                              : ' · no hours recorded')], e);
      });
      dot.addEventListener('mousemove', moveTip);
      dot.addEventListener('mouseleave', hideTip);
      dot.addEventListener('click', function () {
        dots.forEach(function (d) { d.classList.remove('picked'); });
        dot.classList.add('picked');
        showPerson(card, p);
      });
      dots.push(dot);
      plot.appendChild(dot);
    });
  }

  var SAID = { logged: 'Logged today', not_logged: 'Nothing logged today',
               unreadable: 'Doc could not be read today',
               on_leave: 'Not working today' };

  function showPerson(card, p) {
    card.textContent = '';
    card.appendChild(make('span', 'mono', p.initials));
    card.appendChild(make('h3', '', p.name));
    card.appendChild(make('p', 'st', SAID[p.today] || 'No record for today'));
    var dl = make('dl', '');
    function pair(term, value) {
      dl.appendChild(make('dt', '', term));
      dl.appendChild(make('dd', '', value));
    }
    pair('Days logged', p.logged + ' of ' + p.possible);
    pair('Hours a day', p.avgHours ? p.avgHours + 'h' : '—');
    if (p.team) pair('Team', p.team);
    card.appendChild(dl);
    if (/^https?:\/\//i.test(p.doc || '')) {
      var link = make('a', '', 'Open One Stop Doc →');
      link.href = p.doc;
      link.target = '_blank';
      link.rel = 'noopener';
      card.appendChild(link);
    }
  }

  /* ------------------------------------------------------- the controls */
  var menu = document.getElementById('tool-menu');
  var open = document.getElementById('tool-open');
  var graphs = document.getElementById('graphs');
  var drawn = { bar: false, map: false };

  // The HR board is several pages in one file, and the graphs belong to the
  // front one: a team page is that team's people, while the fortnight and
  // the map are the whole company's. Offering the choice there would be
  // offering a button that does nothing, so it hides until you go back.
  var group = document.getElementById('grp-graph');
  var boardPage = document.getElementById('page-board');

  function scopeMenu() {
    if (!group || !boardPage) return;
    var onBoard = boardPage.classList.contains('on')
                  || !location.hash || location.hash === '#board';
    group.hidden = !onBoard;
  }
  window.addEventListener('hashchange', function () {
    scopeMenu();
    hideTip();
  });
  scopeMenu();

  function setMenu(show) {
    menu.hidden = !show;
    open.setAttribute('aria-expanded', show ? 'true' : 'false');
  }
  open.addEventListener('click', function (e) {
    e.stopPropagation();
    setMenu(menu.hidden);
  });
  document.addEventListener('click', function (e) {
    if (!menu.hidden && !menu.contains(e.target)) setMenu(false);
  });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && !menu.hidden) setMenu(false);
  });

  function segment(id, onPick) {
    var seg = document.getElementById(id);
    if (!seg) return;                  // this page does not offer that choice
    seg.addEventListener('click', function (e) {
      var button = e.target.closest('button');
      if (!button) return;
      Array.prototype.forEach.call(seg.children, function (b) {
        b.classList.toggle('on', b === button);
      });
      onPick(button.getAttribute('data-val'));
    });
  }

  segment('seg-theme', function (value) {
    root.setAttribute('data-theme', value);
  });

  segment('seg-graph', function (value) {
    var bar = document.getElementById('g-bar');
    var map = document.getElementById('g-map');
    graphs.hidden = value === 'off';
    bar.hidden = value !== 'bar';
    map.hidden = value !== 'map';
    if (value === 'bar' && !drawn.bar) { drawBars(); drawn.bar = true; }
    if (value === 'map' && !drawn.map) { drawMap(); drawn.map = true; }
    if (value !== 'off') {
      graphs.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
    hideTip();
  });

})();
"""
