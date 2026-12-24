"""Stock levels with a small memo, and the addresses a shelf opens."""

LIMIT = 3


def total(items):
    return sum(items)


class Larder:
    def __init__(self):
        self._memo = {}
        self.name = "main"

    def level(self, item):
        if item in self._memo:
            return self._memo[item]
        value = len(item)
        self._memo[item] = value
        return value

    def forget(self):
        self._memo.clear()

    def reset(self):
        self._memo = None

    def count(self):
        return len(self.name)


def opener(path):
    return f"file:{path}?mode=ro&nolock=1"


def joined(path):
    return "file:" + path + "?cache=shared"


def formatted(path):
    return "file:{}?vfs=unix-none".format(path)  # noqa: UP032 - the form under test


def is_rooted(path):
    return path.startswith("/")
