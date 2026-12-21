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


def _named_once(name: str, data: dict) -> bool:
    """Each category ID has one name, and a TC body names exactly the IDs it selects."""
    if name == 'tc_category_list':
        return len({item['id'].lower() for item in data['items']}) == len(data['items'])
    if name not in ('tc_get', 'tc_list'):
        return True
    for case in data.get('items', [data]):
        body = case['body']
        named = [item['id'].lower() for item in body['categories']]
        selected = {item.lower() for item in body['categoryIds']}
        if len(set(named)) != len(named) or set(named) != selected or len(selected) != len(body['categoryIds']):
            return False
    return True


def project_output(name: str, data: dict) -> dict | None:
    projected = _project(data, CONTRACT[name]['output'])
    if isinstance(projected, dict) and OUTPUTS[name].is_valid(projected) and _named_once(name, projected):
        return projected
    return None
