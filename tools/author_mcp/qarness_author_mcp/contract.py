import unicodedata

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
    name: {
        'input': _schema(_DOCUMENT['mcp_proposal'] if name == 'proposal_submit' else tool['input']),
        'output': _schema(tool['output']),
    }
    for name, tool in _DOCUMENT['tools'].items()
}

# JSON Schema accepts integral floats. The author wire contract requires JSON integer tokens.
_validator = validators.extend(
    Draft202012Validator,
    type_checker=Draft202012Validator.TYPE_CHECKER.redefine('integer', lambda _, value: type(value) is int),
)
_checks = FormatChecker()


def _clean_category(value: str) -> str:
    return ' '.join(unicodedata.normalize('NFC', value).split())


@_checks.checks('category-input')
def _category_input(value: object) -> bool:
    return value is None or (isinstance(value, str) and '\x00' not in value and len(_clean_category(value)) <= 50)


@_checks.checks('category-output')
def _category_output(value: object) -> bool:
    return value is None or (
        isinstance(value, str) and bool(value) and _category_input(value) and _clean_category(value) == value
    )


INPUTS = {name: _validator(tool['input'], format_checker=_checks) for name, tool in CONTRACT.items()}
OUTPUTS = {name: _validator(tool['output'], format_checker=_checks) for name, tool in CONTRACT.items()}


def _members(shape: dict, keyword: str) -> dict:
    members = {}
    if reference := shape.get('$ref'):
        members.update(_members(_DOCUMENT['definitions'][reference.removeprefix('#/$defs/')], keyword))
    for component in shape.get('allOf', ()):
        members.update(_members(component, keyword))
    members.update(shape.get(keyword, {}))
    return members


def _project(value: object, shape: dict) -> object:
    if isinstance(value, dict):
        properties = _members(shape, 'properties')
        return {key: _project(child, properties[key]) for key, child in value.items() if key in properties}
    if isinstance(value, list) and (items := _members(shape, 'items')):
        return [_project(child, items) for child in value]
    return value


def project_output(name: str, data: dict) -> dict | None:
    projected = _project(data, CONTRACT[name]['output'])
    if isinstance(projected, dict) and OUTPUTS[name].is_valid(projected):
        return projected
    return None
