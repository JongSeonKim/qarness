def bearer_token(value: str | None) -> str | None:
    """Read the device credential of an Authorization header, or None when it does not carry one."""
    if not value:
        return None
    scheme, separator, token = value.partition(' ')
    token = token.strip()
    if not separator or scheme.lower() != 'bearer' or not token or any(char.isspace() for char in token):
        return None
    return token
