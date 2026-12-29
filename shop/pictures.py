"""Simple drawings for the sample products, so the shop needs no photo files."""

SKY, SAND, LEAF, NIGHT = "#dfe9e4", "#efe6d6", "#d5e3d3", "#cfdbe6"


def tent(main: str, dark: str, peaks: int = 1) -> str:
    ground = "<path d='M0 126h240v24H0z' fill='#b9c9b3'/>"
    snow = "<path d='M0 118q60-14 120 0t120 0v32H0z' fill='#fff'/>" if peaks > 1 else ground
    return f"{snow}<path d='M40 126 118 38l82 88z' fill='{main}'/><path d='M118 38l82 88h-46z' fill='{dark}'/><path d='M118 38 92 126h46z' fill='#22302a'/><path d='M118 38 104 126h-12z' fill='{dark}'/><path d='M40 126 24 134M200 126l16 8M118 38v-8' stroke='#5b6b62' stroke-width='3' stroke-linecap='round'/>"


def pack(main: str, dark: str, tall: int = 0) -> str:
    y = 40 - tall
    return f"<path d='M92 {y + 6}q28-26 56 0' fill='none' stroke='{dark}' stroke-width='7'/><rect x='72' y='{y}' width='96' height='{94 + tall}' rx='24' fill='{main}'/><path d='M72 {y + 30}V{y + 24}a24 24 0 0 1 24-24h48a24 24 0 0 1 24 24v6q-48 20-96 0z' fill='{dark}'/><rect x='88' y='88' width='64' height='34' rx='9' fill='{dark}'/><path d='M96 98h48' stroke='{main}' stroke-width='4'/><rect x='58' y='78' width='14' height='40' rx='7' fill='{dark}'/><rect x='168' y='78' width='14' height='40' rx='7' fill='{dark}'/><path d='M112 {y + 30}v22M128 {y + 30}v22' stroke='#f4efe6' stroke-width='4' stroke-linecap='round'/>"


def bag(main: str, dark: str) -> str:
    ribs = "".join(f"<path d='M{x} 52q-7 28 0 56' fill='none' stroke='{dark}' stroke-width='3'/>" for x in range(92, 208, 20))
    return f"<path d='M40 80q0-34 36-34 70 0 120 12 18 5 18 22t-18 22q-50 12-120 12-36 0-36-34z' fill='{main}'/>{ribs}<ellipse cx='66' cy='80' rx='17' ry='22' fill='{dark}'/><ellipse cx='68' cy='80' rx='10' ry='14' fill='#f4efe6'/>"


def mat(main: str, dark: str) -> str:
    lines = "".join(f"<path d='M{x} 104 {x + 22} 62' stroke='{dark}' stroke-width='4'/>" for x in range(74, 190, 18))
    return f"<path d='M42 106 66 60h146l-24 46z' fill='{main}'/>{lines}<path d='M42 106h146v9H42z' fill='{dark}'/><path d='M188 106l24-46v9l-24 46z' fill='{dark}'/>"


def stove(main: str, dark: str) -> str:
    return f"<path d='M120 26q22 20 12 38-3 8-12 8t-12-8q-8-16 12-38z' fill='#e58a2b'/><path d='M120 44q9 10 5 19-2 5-5 5t-5-5q-4-8 5-19z' fill='#ffd48a'/><path d='M82 78h76M96 78v-10M144 78v-10' stroke='{dark}' stroke-width='6' stroke-linecap='round'/><rect x='112' y='78' width='16' height='16' fill='{dark}'/><rect x='84' y='94' width='72' height='40' rx='12' fill='{main}'/><path d='M84 108h72' stroke='#f4efe6' stroke-width='4'/>"


def pots(main: str, dark: str) -> str:
    return f"<rect x='56' y='72' width='88' height='56' rx='10' fill='{main}'/><path d='M50 72h100' stroke='{dark}' stroke-width='7' stroke-linecap='round'/><path d='M144 88h44' stroke='{dark}' stroke-width='8' stroke-linecap='round'/><rect x='96' y='36' width='62' height='32' rx='8' fill='{dark}'/><path d='M90 36h74' stroke='{main}' stroke-width='6' stroke-linecap='round'/><path d='M158 48h32' stroke='{main}' stroke-width='7' stroke-linecap='round'/>"


def water(main: str, dark: str) -> str:
    return f"<rect x='96' y='24' width='48' height='16' rx='6' fill='{dark}'/><rect x='88' y='40' width='64' height='62' rx='14' fill='{main}'/><path d='M100 56v30M112 56v30M124 56v30M136 56v30' stroke='#f4efe6' stroke-width='4' stroke-linecap='round'/><path d='M112 102h16v10h-16z' fill='{dark}'/><path d='M120 116q10 12 0 20-10-8 0-20z' fill='#4b93b8'/>"


def boots(main: str, dark: str) -> str:
    one = f"<path d='M88 34h38v44q26 4 44 20 6 6 4 18H88z' fill='{main}'/><path d='M84 116h92v12H84z' fill='{dark}'/><path d='M88 34h38v12H88z' fill='{dark}'/><path d='M112 58h18M112 70h20M118 82h22' stroke='#f4efe6' stroke-width='4' stroke-linecap='round'/>"
    return f"<g transform='translate(-34 -6)' opacity='.75'>{one}</g><g transform='translate(8 4)'>{one}</g>"


def lamp(main: str, dark: str) -> str:
    return f"<path d='M146 82 226 46v76z' fill='#ffe9a8'/><path d='M40 84q36-48 92-22' fill='none' stroke='{dark}' stroke-width='13'/><rect x='104' y='56' width='46' height='50' rx='12' fill='{main}'/><circle cx='142' cy='82' r='14' fill='#fff6d6' stroke='{dark}' stroke-width='5'/><circle cx='118' cy='70' r='4' fill='#f4efe6'/>"


DRAWN = {
    "cairn-2": (SKY, tent("#c96f3b", "#9c4f25")), "cairn-3": (LEAF, tent("#4f8a6a", "#2f6b4f")), "blizzard-2": (NIGHT, tent("#d9a62e", "#ad7f16", 2)),
    "sentier-45": (SAND, pack("#3f7d8c", "#285764")), "sentier-75": (SKY, pack("#7a5a8c", "#573d67", 16)), "ruisseau-20": (LEAF, pack("#c96f3b", "#9c4f25", -14)),
    "duvet-0": (NIGHT, bag("#3d5f94", "#29426b")), "synth-5": (SAND, bag("#b8562f", "#8a3c1d")), "mat-r4": (SKY, mat("#d9a62e", "#ad7f16")),
    "stove-one": (SAND, stove("#4f8a6a", "#2b3a33")), "pot-set": (LEAF, pots("#9aa7a3", "#57645f")), "filter-1": (NIGHT, water("#4b93b8", "#28566e")),
    "boots-gr": (SAND, boots("#8a5a35", "#4b311d")), "lamp-300": (SKY, lamp("#c4452f", "#2b3a33")),
}  # fmt: skip


def picture(product: str) -> str:
    if product not in DRAWN:
        return ""
    back, drawing = DRAWN[product]
    return f"<svg viewBox='0 0 240 150' role=img aria-hidden=true style='background:{back}'>{drawing}</svg>"
