"""Reject ambiguous workbook JSON before interpreting any scope settings."""
import json


def load_json(text):
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError(f"Duplicate JSON key: {key}")
            value[key] = item
        return value
    return json.loads(text, object_pairs_hook=unique)
