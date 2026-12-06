"""Small text helpers for the desk's reports."""


def title_case(name):
    """'leeds north' -> 'Leeds North'"""
    return " ".join(w.capitalize() for w in name.split())
