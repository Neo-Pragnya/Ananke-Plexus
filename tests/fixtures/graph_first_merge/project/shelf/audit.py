def memo_of(thing):
    return getattr(thing, "_memo", None)
