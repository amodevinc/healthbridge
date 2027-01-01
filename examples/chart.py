"""Render the stored value after each request as a GitHub-safe SVG."""

from html import escape

INK = "#f3f7fc"
MUTED = "#b0c0d3"
MINT = "#65e5c2"
GOLD = "#ffc277"
BG = "#101a28"
RULE = "#2a3a4c"


def chart(runs: dict[str, list[dict]], *, mobile: bool) -> str:
    rows = runs["exact"]
    width, height = (400, 344) if mobile else (1000, 426)
    pad = 16 if mobile else 34
    step = width // len(rows)
    xs = list(range(step // 2, width, step))
    bottom = 211 if mobile else 241
    scale = 13 if mobile else 17
    base = min(r["stored"]["valueInteger"] for r in rows)
    ys = [bottom - scale * (r["stored"]["valueInteger"] - base) for r in rows]
    stored = [r["stored"]["valueInteger"] for r in rows]
    other = [r["stored"]["valueInteger"] for r in runs["noted"]]
    other_ys = [bottom - scale * (v - base) for v in other]
    split = next(i for i, v in enumerate(other) if v != stored[i])
    ident = rows[0]["stored"]["id"]
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}" role="img" aria-labelledby="title desc">',
        f'<title id="title">Stored value of synthetic Observation {escape(ident)}</title>',
        '<desc id="desc">Values after each delivery in order: '
        + ", ".join(map(str, stored))
        + " with an exact copy and "
        + ", ".join(map(str, other))
        + " with a note added to the late copy.</desc>",
        f'<rect width="{width}" height="{height}" rx="12" fill="{BG}"/>',
        '<g font-family="Arial, Helvetica, sans-serif" text-anchor="middle">',
    ]
    add = svg.append

    def label(x, y, text, size, color=INK, weight=400, anchor="middle"):
        add(
            f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" '
            f'font-weight="{weight}" text-anchor="{anchor}">{escape(str(text))}</text>'
        )

    def rule(y):
        add(f'<path d="M{pad} {y}H{width - pad}" stroke="{RULE}"/>')

    def diamond(x, y):
        d = 5 if mobile else 8
        add(
            f'<path d="M{x} {y - d}l{d} {d} -{d} {d} -{d} -{d}Z" '
            f'fill="{BG}" stroke="{GOLD}" stroke-width="2"/>'
        )

    label(
        pad,
        27 if mobile else 46,
        f"Stored value / {ident}",
        16 if mobile else 24,
        weight=700,
        anchor="start",
    )
    leg_x, leg_y = (pad + 8, 53) if mobile else (591, 38)
    add(f'<path d="M{leg_x - 9} {leg_y}h18" stroke="{MINT}" stroke-width="3"/>')
    add(f'<circle cx="{leg_x}" cy="{leg_y}" r="5" fill="{MINT}"/>')
    label(leg_x + 17, leg_y + 5, "Exact copy", 13 if mobile else 18, MUTED, anchor="start")
    leg_x += 130 if mobile else 168
    add(f'<path d="M{leg_x - 10} {leg_y}h20" stroke="{GOLD}" stroke-width="2"/>')
    diamond(leg_x, leg_y)
    label(
        leg_x + 15,
        leg_y + 5,
        "Copy with a note",
        13 if mobile else 18,
        MUTED,
        anchor="start",
    )
    rule(73)
    for x in xs:
        add(f'<path d="M{x} 89V{bottom + 22}" stroke="{RULE}" stroke-dasharray="3 6"/>')

    fork = xs[split] - step // 2

    def plot(start, indices, levels, color, *, dashed=False):
        path = f"M{start} {ys[0] if start == xs[0] else ys[split - 1]}"
        for i in indices:
            path += f"H{xs[i] - step // 2}V{levels[i]}H{xs[i]}"
        if start == xs[0]:
            path += f"H{fork}"
        dash = ' stroke-dasharray="7 5"' if dashed else ""
        add(
            f'<path d="{path}" fill="none" stroke="{color}" '
            f'stroke-width="{3 if mobile else 4}"{dash}/>'
        )

    plot(xs[0], range(1, split), ys, MUTED)
    plot(fork, range(split, len(xs)), ys, MINT)
    plot(fork, range(split, len(xs)), other_ys, GOLD, dashed=True)
    rule(260 if mobile else 307)
    for i, row in enumerate(rows):
        x, y = xs[i], ys[i]
        color = INK if i < split else MINT
        if other[i] != stored[i]:
            diamond(x, other_ys[i])
            label(
                x, other_ys[i] + (31 if mobile else 47), other[i], 21 if mobile else 33, GOLD, 700
            )
        add(
            f'<circle cx="{x}" cy="{y}" r="{6 if mobile else 9}" '
            f'stroke="{BG}" stroke-width="3" fill="{color}"/>'
        )
        label(x, y - (14 if mobile else 20), stored[i], 21 if mobile else 33, color, 700)
        label(x, 280 if mobile else 336, f"0{i + 1}", 12 if mobile else 16, MUTED)
        label(x, 301 if mobile else 368, row["name"], 13 if mobile else 22, weight=700)
        label(
            x,
            322 if mobile else 397,
            f"Input {row['incoming']['valueInteger']}",
            12 if mobile else 19,
            MUTED,
        )
    return "\n".join([*svg, "</g>", "</svg>", ""])
