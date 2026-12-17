from importlib.resources import files
from json import loads

from jsonschema import Draft202012Validator, FormatChecker, validators

_DOCUMENT = loads(files('qarness_author_mcp').joinpath('contract.json').read_text(encoding='utf-8'))


def _schema(shape: dict) -> dict:
    definitions: dict = {}

    def collect(value: object) -> None:
        if isinstance(value, dict):
            if reference := value.get('$ref'):
                name = reference.removeprefix('#/$defs/')
                if name not in definitions:
                    definitions[name] = _DOCUMENT['definitions'][name]
                    collect(definitions[name])
            for item in value.values():
                collect(item)
        elif isinstance(value, list):
            for item in value:
                collect(item)

    collect(shape)
    return {'$schema': _DOCUMENT['$schema'], **shape, **({'$defs': definitions} if definitions else {})}


CONTRACT = {
    name: {direction: _schema(shape) for direction, shape in tool.items()} for name, tool in _DOCUMENT['tools'].items()
}

# JSON Schema accepts integral floats. The author wire contract requires JSON integer tokens.
_validator = validators.extend(
    Draft202012Validator,
    type_checker=Draft202012Validator.TYPE_CHECKER.redefine('integer', lambda _, value: type(value) is int),
)
_checks = FormatChecker()
INPUTS = {name: _validator(tool['input'], format_checker=_checks) for name, tool in CONTRACT.items()}
OUTPUTS = {name: _validator(tool['output'], format_checker=_checks) for name, tool in CONTRACT.items()}
