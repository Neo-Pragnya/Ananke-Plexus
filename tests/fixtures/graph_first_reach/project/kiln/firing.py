"""Firing a kiln: reads a log, reports a level."""

import json
import json as js
from json import loads
from os import path as osp


class Kiln:
    def __init__(self, link):
        self._link = link

    def temp(self):
        return self._link.execute("select temp from readings")

    def _read_link(self):
        return self._link


def level(batch):
    return "cool_down" if batch.temp() < 50 else "hold_heat"


def read_log(text):
    data = json.loads(text)
    inner = loads(data["inner"])
    return js.loads(inner), int(data["count"])


def log_dir(base):
    return osp.join(base, "logs")


def open_kiln(link):
    return Kiln(link)
