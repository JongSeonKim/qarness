import json
import tomllib

from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from jsonschema import Draft202012Validator, FormatChecker
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from pydantic import ValidationError

from backend.app.author.schema import tools as schema
from backend.app.author.service import tools
from backend.app.proposal.schema.submission import Submission

if TYPE_CHECKING:
    from pydantic import BaseModel

pytestmark = pytest.mark.unit
_ROOT = Path(__file__).resolve().parents[3] / 'tools' / 'author_mcp'
_CONTRACT = json.loads((_ROOT / 'qarness_author_mcp' / 'contract.json').read_bytes())
_DEFINITIONS = _CONTRACT['definitions']
_TOOLS = _CONTRACT['tools']
_ID = '00000000-0000-4000-8000-00000000000a'
_PROJECT = {'project_id': _ID}
_TOOL = {'name': 'Inspect', 'purpose': 'Check layout', 'requiresBrowserSession': False, 'bodyMarkdown': 'Open it.'}
_CASE = {
    'categoryIds': [],
    'categories': [],
    'name': 'Read homepage',
    'outlineMarkdown': '',
    'exclusiveRun': False,
    'steps': [{'title': 'Open app', 'bodyMarkdown': ''}],
    'toolIds': [],
}
_PROJECT_RESULT = schema.ProjectResult(id=_ID, name='Example', project_key='QA')
_TOOL_RESULT = schema.Definition(entity='tool', id=_ID, project_id=_ID, key='Inspect', revision=1, body=_TOOL)
_CASE_RESULT = schema.Definition(entity='tc', id=_ID, project_id=_ID, key='QA-001', revision=1, body=_CASE)


def test_wheel_tool_names_match_server_dispatch() -> None:
    """Expose exactly the read tools and proposal submission accepted by the server."""
    assert set(_TOOLS) == tools._READ_TOOLS | {'proposal_submit'}


@pytest.mark.parametrize(
    ('name', 'input_type', 'payload', 'result'),
    [
        ('guide_get', schema.GuideArgs, {}, schema.Guide(revision=1, body='Write a proposal')),
        (
            'project_list',
            schema.Page,
            {},
            schema.Results[schema.ProjectResult](items=[_PROJECT_RESULT], next_cursor=_ID),
        ),
        ('project_get', schema.Project, _PROJECT, _PROJECT_RESULT),
        (
            'tool_list',
            schema.ProjectPage,
            _PROJECT,
            schema.Results[schema.Definition](items=[_TOOL_RESULT], next_cursor=None),
        ),
        ('tool_get', schema.Asset, _PROJECT | {'id': _ID}, _TOOL_RESULT),
        (
            'tc_list',
            schema.ProjectPage,
            _PROJECT,
            schema.Results[schema.Definition](items=[_CASE_RESULT], next_cursor=None),
        ),
        ('tc_get', schema.Asset, _PROJECT | {'id': _ID}, _CASE_RESULT),
        (
            'tc_category_list',
            schema.ProjectPage,
            _PROJECT,
            schema.Results[schema.CategoryResult](items=[schema.CategoryResult(id=_ID, name='주문')], next_cursor=None),
        ),
        (
            'proposal_submit',
            Submission,
            _PROJECT | {'entity': 'tool', 'operation': 'create', 'replacement': _TOOL, 'reason': 'Improve coverage'},
            schema.Pending(proposal_id=_ID),
        ),
    ],
    ids=list(_TOOLS),
)
def test_wheel_contract_matches_server_models(
    name: str, input_type: type[BaseModel], payload: dict[str, object], result: BaseModel
) -> None:
    """Compare request fields and validate serialized server results with the bundled schemas."""
    request = _TOOLS[name]['input']
    server_input = input_type.model_json_schema()
    request_fields = request
    if name == 'proposal_submit':
        (proposal_fields,) = request['allOf']
        request_fields = _DEFINITIONS[proposal_fields['$ref'].removeprefix('#/$defs/')]
    assert request_fields.get('properties', {}).keys() == server_input.get('properties', {}).keys()
    assert set(request_fields.get('required', [])) == set(server_input.get('required', []))
    request_validator = Draft202012Validator({'$defs': _DEFINITIONS, **request}, format_checker=FormatChecker())
    input_type.model_validate(payload)
    request_validator.validate(payload)
    if issubclass(input_type, schema.Page):
        server_size = server_input['properties']['size']
        assert request['properties']['size'] == {
            key: server_size[key] for key in ('type', 'default', 'minimum', 'maximum')
        }
        for cursor in ('', _ID):
            args = payload | {'cursor': cursor}
            assert input_type.model_validate(args).cursor == cursor
            request_validator.validate(args)
        invalid = payload | {'cursor': _ID.replace('-', '')}
        with pytest.raises(ValidationError):
            input_type.model_validate(invalid)
        assert not request_validator.is_valid(invalid)
    output = _TOOLS[name]['output']
    output_validator = Draft202012Validator({'$defs': _DEFINITIONS, **output}, format_checker=FormatChecker())
    output_validator.validate(result.model_dump(mode='json'))


def test_wheel_dependency_declarations_exclude_controller_and_docker() -> None:
    """Keep the package and its locked dependencies independent of Docker and the controller."""
    manifest: dict[str, Any] = tomllib.loads((_ROOT / 'pyproject.toml').read_text(encoding='utf-8'))
    declared = manifest['project']['dependencies'] + manifest['build-system']['requires']
    for group in (
        *manifest.get('dependency-groups', {}).values(),
        *manifest['project'].get('optional-dependencies', {}).values(),
    ):
        declared.extend(group)
    locked = [
        line.removesuffix('\\').strip()
        for path in (_ROOT / 'requirements.lock', _ROOT / 'build-requirements.lock')
        for line in path.read_text(encoding='utf-8').splitlines()
        if line and line[0].isalnum()
    ]
    names = {canonicalize_name(Requirement(item).name) for item in declared + locked}
    assert names.isdisjoint({'docker', 'docker-compose', 'docker-py', 'qarness-web', 'qarness-controller', 'backend'})
