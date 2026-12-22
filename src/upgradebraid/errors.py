"""Input errors shared by manifest parsing and migration-layout discovery."""


class ConfigError(ValueError):
    """The manifest, SQL input layout or migration graph could not be used."""
