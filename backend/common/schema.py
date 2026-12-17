from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class WireModel(BaseModel):
    model_config = ConfigDict(extra='forbid', alias_generator=to_camel)


class WireOutput(WireModel):
    model_config = ConfigDict(validate_by_name=True)
