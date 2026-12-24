"""One string per role a literal can have when it is used as code."""

SHADES = {"matte_finish", "gloss_finish"}


def pick(kind, table, mode="slow_cool"):
    label = "raku_fire" if kind else "pit_fire"
    shade = table["bisque_temp"]
    options = {"glaze_key": kind, "name": "stoneware_body"}
    if kind < "cone_six":
        return "reduction_air"
    match kind:
        case "oxidation_air":
            pass
    note = "plain_note_text"
    return label, shade, options, note, mode
