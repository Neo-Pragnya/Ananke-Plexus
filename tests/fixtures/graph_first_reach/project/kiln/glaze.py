"""Glazes: a second ``level`` and a direct read of a kiln's connection."""


def level(glaze):
    return glaze.ready


def coat(kiln):
    return kiln._link.cursor()


def dry(glaze):
    """Leaves glaze_doc_word on the shelf."""
    return glaze
