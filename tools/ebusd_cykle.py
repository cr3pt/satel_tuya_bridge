"""Analiza offline mqtt.log z tools/ebusd_collect.sh w Satuy."""
import argparse
import csv
from datetime import datetime
import json
import re
import sys
from zoneinfo import ZoneInfo


def messages(lines):
    block = []
    for line in lines:
        if re.match(r'^\d{4}-\d\d-\d\dT', line):
            if block:
                yield ''.join(block)
            block = []
        block.append(line)
    if block:
        yield ''.join(block)


def intervals(lines):
    previous = None
    pause = None
    flame = start = demand = last = None
    modes = set()
    for block in messages(lines):
        try:
            stamp, topic, text = block.split(None, 2)
            if topic not in ('ebusd/fha/FHA_status_a', 'ebusd/kaskada/Demand_f1_10'):
                continue
            t = datetime.strptime(stamp, '%Y-%m-%dT%H:%M:%S%z')
            data = json.loads(text)
            if topic.endswith('Demand_f1_10'):
                demand = (t, data['status']['value'])
                continue
            value = data['flame']['value']
        except (ValueError, KeyError, TypeError):
            continue
        if value not in (0, 1):
            continue
        if last and not 0 <= (t - last).total_seconds() <= 90:
            flame = start = previous = None
        last = t
        if value and flame == 0:
            pause = int((t - previous).total_seconds()) if previous else None
            start = t
            modes.clear()
        if value and start and demand and 0 <= (t - demand[0]).total_seconds() <= 100:
            if demand[1] in ('heating', 'hotwater'):
                modes.add(demand[1])
        if not value and start:
            mode = 'CO' if modes == {'heating'} else 'CWU' if modes == {'hotwater'} else 'Niepewny'
            yield start, t, mode, pause
            previous = t
            start = None
        flame = value


def cycles(lines):
    for start, end, mode, _ in intervals(lines):
        yield start, end, mode


def report(lines, limit_seconds):
    zone = ZoneInfo("Europe/Warsaw")
    previous_mode = None
    for start, end, mode, pause in intervals(lines):
        delta = None
        if mode == previous_mode == "CO" and pause is not None:
            delta = pause - limit_seconds
        yield [start.astimezone(zone), end.astimezone(zone),
               int((end-start).total_seconds()), mode, pause, delta]
        previous_mode = mode


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log")
    parser.add_argument("--blokada-min", type=int, default=20,
                        help="Czas odniesienia CO w minutach, tylko do analizy")
    args = parser.parse_args()
    if args.blokada_min < 0:
        parser.error("Czas blokady nie może być ujemny")
    out = csv.writer(sys.stdout, delimiter=";")
    out.writerow(["Start PL", "Koniec PL", "Czas płomienia (s)", "Tryb",
                  "Postój przed startem (s)", f"Postój CO minus {args.blokada_min} min (s)"])
    with open(args.log, encoding="utf-8", errors="replace") as source:
        out.writerows(report(source, args.blokada_min * 60))
