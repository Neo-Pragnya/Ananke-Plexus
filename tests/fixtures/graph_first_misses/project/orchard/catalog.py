"""The catalog module: a short name (fetch) that another class shares."""


def fetch(name: str) -> str:
    return name


def put(name: str, value: str) -> None:
    print(name, value)
