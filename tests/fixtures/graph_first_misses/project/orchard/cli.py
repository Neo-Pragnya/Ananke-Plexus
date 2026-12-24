"""A command registered by a call, not a decorator."""


class App:
    def __init__(self) -> None:
        self.commands: dict[str, object] = {}

    def command(self, name: str):
        def register(fn):
            self.commands[name] = fn
            return fn

        return register


app = App()


def plant() -> str:
    return "planted"


app.command("plant")(plant)
