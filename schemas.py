"""JSON schemas for test cases and QA verdicts, checked with jsonschema.

Test cases use a small step vocabulary. Each step that touches the page
names an element by its key in the page model, so the generator can turn
every valid case into TypeScript that uses the page object's locators.
"""
from jsonschema import Draft202012Validator

ELEMENT_ACTIONS = ("click", "fill", "select", "check", "expectVisible", "expectText",
                   "expectValue", "expectAttribute", "expectCount", "expectEnabled")
PAGE_ACTIONS = ("goto", "expectUrl", "expectTitle")
ACTIONS = PAGE_ACTIONS + ELEMENT_ACTIONS
ASSERTIONS = tuple(a for a in ACTIONS if a.startswith("expect"))

STEP_SCHEMA = {
    "type": "object",
    "required": ["action"],
    "additionalProperties": False,
    "properties": {
        "action": {"enum": list(ACTIONS)},
        "element": {"type": "string", "pattern": "^[A-Za-z_][A-Za-z0-9_]*$"},
        "value": {"type": "string", "maxLength": 500},
        "name": {"type": "string", "maxLength": 100},
        "count": {"type": "integer", "minimum": 0},
    },
    "allOf": [
        {"if": {"properties": {"action": {"enum": list(ELEMENT_ACTIONS)}}},
         "then": {"required": ["element"]}},
        {"if": {"properties": {"action": {"enum": ["fill", "select", "expectText", "expectValue",
                                                   "expectUrl", "expectTitle"]}}},
         "then": {"required": ["value"]}},
        {"if": {"properties": {"action": {"const": "expectAttribute"}}},
         "then": {"required": ["name"]}},
        {"if": {"properties": {"action": {"const": "expectCount"}}},
         "then": {"required": ["count"]}},
    ],
}

TEST_CASE_SCHEMA = {
    "type": "object",
    "required": ["title", "steps"],
    "additionalProperties": False,
    "properties": {
        "title": {"type": "string", "minLength": 3, "maxLength": 120},
        "purpose": {"type": "string", "maxLength": 300},
        "steps": {"type": "array", "minItems": 1, "maxItems": 20, "items": STEP_SCHEMA},
    },
}

TEST_CASES_REPLY_SCHEMA = {
    "type": "object",
    "required": ["testCases"],
    "properties": {
        "testCases": {"type": "array", "maxItems": 30, "items": TEST_CASE_SCHEMA},
    },
}

VERDICTS_REPLY_SCHEMA = {
    "type": "object",
    "required": ["verdicts"],
    "properties": {
        "verdicts": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["id", "verdict", "reasons"],
                "additionalProperties": False,
                "properties": {
                    "id": {"type": "string"},
                    "verdict": {"enum": ["accept", "reject"]},
                    "reasons": {"type": "array", "items": {"type": "string", "maxLength": 500},
                                "maxItems": 10},
                },
            },
        },
    },
}


def schema_errors(instance, schema):
    """Return a list of readable error strings, empty when the instance is valid."""
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(instance), key=lambda e: list(e.absolute_path))
    return [f"{'/'.join(str(p) for p in e.absolute_path) or '(root)'}: {e.message}"
            for e in errors]
