"""Offline interpretation of decimal TN readings using the CGG-2 layout."""
import json
import sys


def decode(values):
    values = dict(values)
    for alias, tn in (("hg91", "tn550"), ("hg9x", "tn552")):
        if alias in values:
            if tn in values:
                raise ValueError(f"{alias}: podano również {tn}")
            values[tn] = values.pop(alias)
    for index, tn in enumerate([553, *range(555, 564)], start=80):
        key = f"hg{index}"
        if key in values:
            data = bytes.fromhex(values.pop(key))
            if len(data) != 2 or f"tn{tn}" in values:
                raise ValueError(f"{key}: wymagane dwa bajty i jeden wpis na rejestr")
            values[f"tn{tn}"] = int.from_bytes(data, "little")
    result = {}
    for key, value in values.items():
        if type(value) is not int or not 0 <= value <= 65535:
            raise ValueError(f"{key}: oczekiwano liczby całkowitej 0..65535")
    if "uflags4" in values:
        states = (
            "Wyłączony", "Styk spoczynkowy", "Przedmuch wstępny", "Zapłon",
            "Stabilizacja", "Włączony", "Kontrola zaworów", "Przedmuch końcowy",
            "Łagodny rozruch", "Blokada zapłonu", "Praca bez palnika",
            "Klapa spalin", "Awaria", "Kontrola gradientu", "Ciśnienie gazu",
            "Duża różnica temperatur", "Różnica temperatur KF",
        )
        code = values["uflags4"]
        result["stan_palnika"] = states[code] if code < len(states) else None
    if "tn370" in values and values["tn370"] != 0x8000:
        result["palnik"] = bool(values["tn370"] & 8)
    if "tn371" in values and values["tn371"] != 0x8000:
        mask = values["tn371"]
        for bit, field in [(0, "zaplon"), (1, "zawor1"), (2, "zawor2"), (4, "pompa")]:
            result[field] = bool(mask & (1 << bit))
        result["zawor3d"] = "CWU" if mask & 32 else "CO"
    for low, name in [(550, "starty"), (552, "godziny_zasilania")]:
        if f"tn{low}" in values and f"tn{low+1}" in values:
            result[name] = values[f"tn{low+1}"] * 65536 + values[f"tn{low}"]
    for n in range(555, 575, 2):
        if f"tn{n}" in values and f"tn{n+1}" in values:
            raw = values[f"tn{n}"]
            if 0x8000 in (raw, values[f"tn{n+1}"]):
                continue
            result[f"slot_{(n-555)//2+1}"] = {
                "kod": raw & 255, "bajt_dodatkowy": raw >> 8,
                "czas_lsw": values[f"tn{n+1}"],
            }
    return result


if __name__ == "__main__":
    print(json.dumps(decode(json.load(sys.stdin)), indent=2))
