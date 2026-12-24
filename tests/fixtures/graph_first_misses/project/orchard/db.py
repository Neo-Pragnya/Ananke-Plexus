"""SQL on a table; and an attribute set in several places."""

SCHEMA = "CREATE TABLE harvests (fruit TEXT, weight INTEGER)"


class Cellar:
    def __init__(self, conn) -> None:
        self.conn = conn
        self.ripeness = 0

    def record(self, fruit: str, weight: int) -> None:
        self.conn.execute("INSERT INTO harvests (fruit, weight) VALUES (?, ?)", (fruit, weight))
        self.ripeness = weight

    def heaviest(self) -> int:
        return self.conn.execute("SELECT max(weight) FROM harvests").fetchone()[0]
